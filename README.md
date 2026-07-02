# yt-ingest

Pipeline YouTube → note markdown résumée, 100% local.

Extrait le transcript d'une vidéo YouTube (`yt-dlp`), le résume via un LLM
tournant en local dans [LM Studio](https://lmstudio.ai/), et dépose une note
markdown dans un vault (Obsidian ou autre). Rien n'est envoyé à un service
tiers autre que YouTube — le résumé est généré en local.

Gère les transcripts longs par découpage (map-reduce) pour ne jamais dépasser
la fenêtre de contexte du modèle, sans perdre d'information sur la fin de la
vidéo.

## Pré-requis

- Python 3.10+
- [`yt-dlp`](https://github.com/yt-dlp/yt-dlp) : `brew install yt-dlp`
- [LM Studio](https://lmstudio.ai/) avec un modèle chat chargé (testé avec
  `mistralai/magistral-small-2509`, fenêtre de contexte 8192 tokens)

## Installation

```bash
git clone https://github.com/<ton-compte>/yt-ingest.git ~/tools/yt-ingest
```

Configure les variables d'environnement (dans `.zshrc` / `.bashrc`) :

```bash
export VAULT_PATH="$HOME/mon-vault"           # requis — racine où déposer les notes
export YT_INGEST_SCRIPT="$HOME/tools/yt-ingest/youtube-to-note.py"  # requis pour le skill Claude Code

# Optionnels
export OUTPUT_SUBDIR="00-Inbox/Video_ingestion"   # défaut
export LM_STUDIO_URL="http://localhost:1234"      # défaut
export LM_MODEL="mistralai/magistral-small-2509"  # défaut
```

## Usage en ligne de commande

```bash
python3 youtube-to-note.py "https://www.youtube.com/watch?v=XXXXXXXXXXX"
```

## Usage comme skill Claude Code

Copie `.claude/skills/yt-ingest/` dans le dossier `.claude/skills/` de ton
projet, puis assure-toi que `YT_INGEST_SCRIPT` et `VAULT_PATH` sont exportés
dans ton shell. Le skill se déclenche sur des phrases comme "ingère cette
vidéo" ou "résume cette vidéo youtube".

## Fonctionnement

1. **Métadonnées** — titre, chaîne, durée via `yt-dlp --dump-json`
2. **Sous-titres** — FR en priorité (manuel puis auto-généré), fallback EN si FR indisponible
3. **Résumé** — si le transcript tient dans le contexte du modèle, résumé en un appel ;
   sinon, découpage en blocs, extraction des points clés par bloc, puis fusion en un
   résumé final structuré (Contexte / Points clés / Citations / À retenir)
4. **Note** — écrite dans `$VAULT_PATH/$OUTPUT_SUBDIR/YYYY-MM-DD titre.md`

## Limitations connues

- Résumés toujours générés en français (adapter `SYSTEM_PROMPT` dans le script si besoin)
- Sans sous-titres FR ni EN disponibles, le script échoue (pas d'autres langues gérées)
- `CHUNK_CHARS` / `MAX_NOTES_CHARS` sont calibrés pour un modèle à fenêtre 8192 tokens —
  augmente ces valeurs si tu utilises un modèle à plus grand contexte

## Licence

MIT — voir [LICENSE](LICENSE).
