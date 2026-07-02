---
name: yt-ingest
description: Ingère une vidéo YouTube dans un vault — extrait le transcript (yt-dlp), le résume via un LLM local (LM Studio), et dépose une note formatée. Triggers FR : "ingère cette vidéo", "résume cette vidéo youtube", "yt ingest", "ajoute cette vidéo".
context: fork
---

## Comportement

Skill autonome : enveloppe le moteur CLI `youtube-to-note.py`. Tout tourne en local, rien n'est envoyé hors de la machine (sauf l'appel à YouTube pour récupérer la vidéo).

**Pré-requis d'installation** (voir README du repo pour le détail) :
- `yt-dlp` installé
- LM Studio lancé avec un modèle chat chargé
- Variables d'environnement `YT_INGEST_SCRIPT` (chemin vers `youtube-to-note.py`) et `VAULT_PATH` (dossier de destination des notes) exportées dans le shell

---

## Step 1 — Récupérer l'URL

Extraire l'URL YouTube du message de l'utilisateur. Si aucune URL n'est présente, la demander et s'arrêter.

---

## Step 2 — Préparer LM Studio (autonome via `lms`)

Le skill démarre le serveur et charge le modèle lui-même, sans intervention de l'utilisateur.

```bash
# 1. Démarrer le serveur (idempotent — sans effet s'il tourne déjà)
lms server start

# 2. Charger le modèle configuré (LM_MODEL, ou le défaut du script) seulement s'il
#    n'est pas déjà chargé, avec auto-déchargement après 5 min d'inactivité (--ttl 300).
lms ps | grep -q "magistral-small-2509" || lms load mistralai/magistral-small-2509 --ttl 300
```

- Si `lms` est introuvable, utiliser le chemin complet `~/.lmstudio/bin/lms`.
- Si le modèle est **déjà chargé** (par l'utilisateur via l'app, possiblement sans TTL), ne pas le recharger.
- Le TTL de 300s décharge le modèle 5 min après la dernière ingestion.

---

## Step 3 — Lancer le moteur

```bash
python3 "${YT_INGEST_SCRIPT:?Exporte YT_INGEST_SCRIPT vers le chemin de youtube-to-note.py}" "<URL>"
```

Le script gère seul : métadonnées, extraction sous-titres (manuels FR → fallback EN, manuels puis auto-générés), parsing, résumé (avec découpage automatique si le transcript dépasse la fenêtre de contexte du modèle), écriture de la note.

---

## Step 4 — Confirmer

Lire la note produite (chemin affiché par le script) et confirmer à l'utilisateur :
- Titre + chaîne
- Lien cliquable vers la note
- **Si transcript auto-généré** : le signaler (qualité variable, citations à vérifier)
- **Si transcript découpé en blocs** : le signaler simplement (le résumé couvre bien toute la vidéo, mais l'info est utile à savoir)

Ne pas reformuler le résumé — il est déjà dans la note. Juste pointer vers elle.
