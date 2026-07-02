#!/usr/bin/env python3
"""
youtube-to-note.py — Pipeline YouTube → note résumée (yt-dlp + LLM local via LM Studio)

Extrait le transcript d'une vidéo YouTube via yt-dlp, le résume via un modèle
tournant en local dans LM Studio, et dépose une note markdown dans un vault.

Usage:
    python3 youtube-to-note.py <URL>

Pré-requis :
    - yt-dlp installé (brew install yt-dlp)
    - LM Studio lancé avec un modèle chat chargé (voir README pour la config)

Variables d'environnement :
    VAULT_PATH     (requis) Dossier racine où déposer les notes
    OUTPUT_SUBDIR  (optionnel, défaut "00-Inbox/Video_ingestion") Sous-dossier de VAULT_PATH
    LM_STUDIO_URL  (optionnel, défaut "http://localhost:1234")
    LM_MODEL       (optionnel, défaut "mistralai/magistral-small-2509")
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

_vault_env = os.environ.get("VAULT_PATH")
if not _vault_env:
    sys.exit(
        "❌ VAULT_PATH non défini. Exporte le chemin de ton vault, ex :\n"
        "   export VAULT_PATH=\"$HOME/mon-vault\""
    )
VAULT = Path(_vault_env)
OUTPUT_DIR = VAULT / os.environ.get("OUTPUT_SUBDIR", "00-Inbox/Video_ingestion")

LM_STUDIO_URL = os.environ.get("LM_STUDIO_URL", "http://localhost:1234")
LM_MODEL = os.environ.get("LM_MODEL", "mistralai/magistral-small-2509")

SYSTEM_PROMPT = (
    "Tu es un assistant qui résume des transcripts de vidéos YouTube. "
    "Le transcript peut être en français ou en anglais. "
    "Produis TOUJOURS un résumé structuré en markdown FRANÇAIS avec ces sections :\n"
    "## Contexte (3-5 phrases : sujet, intervenants, enjeu)\n"
    "## Points clés (liste EXHAUSTIVE et détaillée des idées, arguments, chiffres et exemples "
    "abordés — ne te limite pas à quelques puces génériques, développe chaque point avec le "
    "détail nécessaire pour comprendre sans revoir la vidéo)\n"
    "## Citations notables (2-4 verbatims marquants, entre guillemets, traduits si anglais)\n"
    "## À retenir (2-3 phrases d'application concrète)\n\n"
    "Sois exhaustif et précis : préserve les chiffres, noms, exemples concrets et nuances "
    "mentionnés dans le transcript. N'invente rien qui n'est pas dans le transcript."
)

EXTRACT_SYSTEM_PROMPT = (
    "Tu es un assistant qui extrait de façon EXHAUSTIVE et PRÉCISE les informations d'un EXTRAIT "
    "de transcript vidéo (français ou anglais). Liste en français, sous forme de puces détaillées, "
    "tous les faits, chiffres, exemples, arguments et citations marquantes de cet extrait. Ne "
    "simplifie pas à l'excès : préserve les nuances et le contexte de chaque point. Ne résume pas "
    "l'ensemble de la vidéo, seulement ce passage. N'invente rien."
)


# ---------------------------------------------------------------------------
# Étapes
# ---------------------------------------------------------------------------

def extract_video_id(url: str) -> str:
    """Extrait l'ID vidéo depuis une URL YouTube."""
    m = re.search(r"(?:v=|youtu\.be/|/shorts/|/embed/)([A-Za-z0-9_-]{11})", url)
    if not m:
        sys.exit(f"❌ Impossible d'extraire l'ID vidéo depuis : {url}")
    return m.group(1)


def fetch_metadata(url: str) -> dict:
    """Récupère titre, chaîne, durée via yt-dlp."""
    try:
        out = subprocess.run(
            ["yt-dlp", "--dump-json", "--skip-download", "--no-warnings", url],
            capture_output=True, text=True, check=True,
        )
    except subprocess.CalledProcessError as e:
        sys.exit(f"❌ yt-dlp a échoué sur les métadonnées :\n{e.stderr.strip()}")

    # Extraire le JSON valide (yt-dlp peut ajouter du texte avant/après)
    stdout = out.stdout.strip()
    start_idx = stdout.find('{')
    if start_idx == -1:
        sys.exit(f"❌ Aucun JSON trouvé dans la réponse yt-dlp")

    try:
        data, _ = json.JSONDecoder().raw_decode(stdout[start_idx:])
    except json.JSONDecodeError as e:
        sys.exit(f"❌ Impossible de parser le JSON de yt-dlp: {e}")

    return {
        "title": data.get("title", "Sans titre"),
        "channel": data.get("channel") or data.get("uploader", "Inconnu"),
        "duration": data.get("duration_string", ""),
    }


def fetch_subtitles(url: str, video_id: str, tmpdir: Path) -> tuple[str, bool, str]:
    """
    Récupère les sous-titres (FR → EN, manuels puis auto-générés).
    Retourne (chemin_fichier_vtt, auto_generated, langue_utilisée).
    """
    base = tmpdir / video_id

    for lang, lang_name in [("fr", "français"), ("en", "anglais")]:
        # 1. Sous-titres manuels
        subprocess.run(
            ["yt-dlp", "--write-subs", "--skip-download",
             "--sub-lang", lang, "--sub-format", "vtt",
             "-o", str(base), url],
            capture_output=True, text=True,
        )
        manual = list(tmpdir.glob(f"{video_id}*.{lang}.vtt"))
        if manual:
            return str(manual[0]), False, lang_name

        # 2. Fallback auto-générés
        subprocess.run(
            ["yt-dlp", "--write-auto-subs", "--skip-download",
             "--sub-lang", lang, "--sub-format", "vtt",
             "-o", str(base), url],
            capture_output=True, text=True,
        )
        auto = list(tmpdir.glob(f"{video_id}*.{lang}.vtt"))
        if auto:
            return str(auto[0]), True, lang_name

    sys.exit(f"❌ Aucun sous-titre (FR/EN, manuel ou auto-généré) trouvé pour {url}")


def parse_vtt(path: str) -> str:
    """Parse un .vtt → texte brut nettoyé (timestamps, balises, doublons retirés)."""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    text_lines = []
    prev = None
    for line in lines:
        line = line.strip()
        if (not line or line.startswith("WEBVTT")
                or "-->" in line or line.startswith(("Kind:", "Language:"))
                or re.match(r"^\d+$", line)):
            continue
        # Retirer les balises de timing inline (<00:00:00.000>) et <c> tags
        clean = re.sub(r"<[^>]+>", "", line).strip()
        if clean and clean != prev:
            text_lines.append(clean)
            prev = clean
    return "\n".join(text_lines)


# Fenêtre de contexte de magistral-small-2509 : 8192 tokens.
# Taille de bloc conservatrice (~4 chars/token) pour laisser de la marge au system
# prompt et aux tokens de sortie (dont le raisonnement interne du modèle).
# Si tu utilises un modèle à plus grande fenêtre, augmente cette valeur.
CHUNK_CHARS = 16000


def call_llm(system_prompt: str, user_content: str, max_tokens: int) -> str:
    """Appelle LM Studio (API OpenAI-compatible) et retourne le contenu généré."""
    payload = {
        "model": LM_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.3,
        "max_tokens": max_tokens,
    }
    req = urllib.request.Request(
        f"{LM_STUDIO_URL}/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        sys.exit(f"❌ LM Studio a rejeté la requête ({e.code}) :\n{body}")
    except urllib.error.URLError as e:
        sys.exit(
            f"❌ LM Studio injoignable sur {LM_STUDIO_URL} ({e}).\n"
            f"   Lance LM Studio et charge le modèle '{LM_MODEL}'."
        )
    return data["choices"][0]["message"]["content"].strip()


def chunk_text(text: str, size: int) -> list[str]:
    """Découpe un texte en blocs de taille max `size`, sur des frontières de ligne."""
    chunks = []
    current = []
    current_len = 0
    for line in text.split("\n"):
        if current_len + len(line) + 1 > size and current:
            chunks.append("\n".join(current))
            current, current_len = [], 0
        current.append(line)
        current_len += len(line) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks


# Notes combinées : garde-fou pour rester sous le contexte du modèle même sur
# une vidéo très longue (beaucoup de blocs → beaucoup de notes extraites), tout en
# laissant un budget de sortie généreux (3500 tokens) pour un résumé final exhaustif.
MAX_NOTES_CHARS = 16000


def summarize(transcript: str) -> str:
    """Résume le transcript via LM Studio, avec map-reduce si le transcript dépasse le contexte."""
    if len(transcript) <= CHUNK_CHARS:
        return call_llm(SYSTEM_PROMPT, f"Voici le transcript :\n\n{transcript}", max_tokens=3000)

    chunks = chunk_text(transcript, CHUNK_CHARS)
    print(f"  Transcript long ({len(transcript)} caractères) → découpé en {len(chunks)} blocs")
    notes = []
    for i, chunk in enumerate(chunks, 1):
        print(f"    Extraction bloc {i}/{len(chunks)}…")
        notes.append(call_llm(EXTRACT_SYSTEM_PROMPT, chunk, max_tokens=1000))

    combined = "\n\n".join(notes)
    if len(combined) > MAX_NOTES_CHARS:
        print(f"  ⚠️  Notes combinées tronquées : {len(combined)} → {MAX_NOTES_CHARS} caractères (limite de contexte du modèle)")
        combined = combined[:MAX_NOTES_CHARS]

    print("  Fusion des notes en résumé final…")
    return call_llm(SYSTEM_PROMPT, f"Voici les notes extraites de la vidéo :\n\n{combined}", max_tokens=3500)


def slugify(title: str) -> str:
    """Transforme un titre en slug de fichier sûr."""
    slug = re.sub(r"[^\w\s-]", "", title, flags=re.UNICODE).strip()
    slug = re.sub(r"[\s]+", "-", slug)
    return slug[:80]


def build_note(meta: dict, url: str, video_id: str, summary: str,
               auto_generated: bool, lang: str) -> str:
    """Construit la note markdown."""
    today = date.today().isoformat()
    thumb = f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg"
    warning = ""
    lang_tag = f"lang/{lang}"
    if auto_generated:
        warning = (
            f"> [!warning] Transcript auto-généré en {lang}\n"
            "> Sous-titres manuels indisponibles — transcription automatique YouTube "
            "(qualité variable, vérifier les citations).\n\n"
        )
    return f"""---
title: "{meta['title']}"
url: "{url}"
channel: "{meta['channel']}"
date: {today}
tags: [youtube, transcript, model/{LM_MODEL.split('/')[-1]}, {lang_tag}]
type: video-note
---

# {meta['title']}

> [!info] Source
> [![Thumbnail|320x180]({thumb})]({url})
> Chaîne : {meta['channel']} · Durée : {meta['duration']}
> Modèle : `lm-studio/{LM_MODEL}` · Transcript : {lang}

{warning}{summary}

---

## Mes notes

"""


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 youtube-to-note.py <URL>")
    url = sys.argv[1]
    video_id = extract_video_id(url)

    print(f"→ Métadonnées…")
    meta = fetch_metadata(url)
    print(f"  {meta['title']} ({meta['channel']})")

    with tempfile.TemporaryDirectory() as tmp:
        print(f"→ Sous-titres…")
        vtt_path, auto, lang = fetch_subtitles(url, video_id, Path(tmp))
        transcript = parse_vtt(vtt_path)
        if auto:
            print(f"  ⚠️  Auto-générés en {lang} (pas de sous-titres manuels)")
        else:
            print(f"  Sous-titres manuels en {lang}")
        print(f"  {len(transcript)} caractères extraits")

        print(f"→ Résumé via {LM_MODEL}…")
        summary = summarize(transcript)

    note = build_note(meta, url, video_id, summary, auto, lang)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUTPUT_DIR / f"{date.today().isoformat()} {slugify(meta['title'])}.md"
    out_path.write_text(note, encoding="utf-8")

    print(f"✅ Note créée : {out_path}")
    if auto:
        print("   (transcript auto-généré — signalé dans la note)")


if __name__ == "__main__":
    main()
