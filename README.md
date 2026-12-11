# Diario Digital 24 — automatisation éditoriale

Pipeline Python 3.11+ qui sélectionne l'angle éditorial du jour, collecte et
déduplique des flux RSS, extrait les articles, fait rédiger un article SEO en
espagnol avec Google Gen AI, le valide, puis l'exporte **uniquement en brouillon**
Markdown et JSON dans `outputs/drafts/`. Aucune publication CMS n'est activée.

## Architecture

- `config/angles.json` et `config/feeds.yaml` sont les paramètres éditoriaux et RSS.
- `src/fetcher.py` télécharge les flux avec délais configurables, extrait les pages
  via Trafilatura, filtre les contenus anciens et dédoublonne URL et titre avec SQLite.
- `src/model_rotator.py` utilise exclusivement le SDK officiel `google-genai`.
  Le mode `fallback_chain` part du premier modèle; `round_robin` persiste dans SQLite
  l'index de départ entre exécutions. Les erreurs 429 et 500/502/503/504 déclenchent
  un repli avec courte attente exponentielle. Le modèle utilisé est consigné au log
  et dans le JSON du brouillon.
- `src/synthesizer.py` impose un modèle Pydantic strict et des consignes anti-hallucination.
  La validation vérifie notamment que chaque URL citée appartient aux sources collectées.
- `src/validator.py` contrôle les champs SEO, les doublons, le nombre de mots et la structure.
- `src/publisher.py` écrit un Markdown lisible et un JSON machine; l'état est toujours `draft`.
- `src/main.py` orchestre la collecte, la génération, la validation et l'export.

Le contenu `--dry-run` est une fixture explicitement synthétique : il valide le
parcours hors ligne mais **ne constitue pas un article d'actualité et ne doit pas
être publié**. En exécution normale, l'absence de sources arrête le pipeline sans
générer de contenu de remplacement.

## Installation

Dans PowerShell, depuis le dossier parent du projet :

```powershell
cd .\diario24_automation
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

Modifier `.env` et renseigner `GEMINI_API_KEY`. Les identifiants de modèles
dépendent de ceux activés pour votre compte/projet Google; adaptez
`GEMINI_FREE_MODELS` aux noms effectivement disponibles. Les valeurs d'exemple
ne sont pas des clés API. `GEMINI_ROTATION_STRATEGY` accepte `fallback_chain`
ou `round_robin`.

## Lancement

Parcours de bout en bout hors ligne (ne nécessite ni API ni RSS) :

```powershell
python -m src.main --dry-run --day monday
```

Tests unitaires (depuis la racine du projet) :

```powershell
python -m unittest discover -s tests -v
```

Exécution réelle avec le jour courant :

```powershell
python -m src.main
```

Forcer un jour et proposer un thème (qui sera retenu seulement si les sources le
justifient) :

```powershell
python -m src.main --day thursday --topic "Uso de IA en los servicios públicos"
```

Les résultats sont écrits dans `outputs/drafts/`, les logs dans `logs/` et
l'historique SQLite dans `data/`. Tous ces répertoires ainsi que `.env` sont exclus
du contrôle de version. Les flux distants peuvent modifier leurs URL ou leur
politique d'accès; en cas d'indisponibilité, vérifier `config/feeds.yaml` et le log.
Les variables `FEED_TIMEOUT_SECONDS`, `FEED_MAX_ITEMS_PER_FEED`,
`MAX_TOTAL_SOURCES` et `USER_AGENT` règlent la collecte; les réglages par flux
restent définis dans `config/feeds.yaml`.

## Limites éditoriales et intégration CMS

La génération assistée n'est pas une validation journalistique. Un éditeur doit
contrôler l'exactitude des faits, citations, attribution, équilibre et droits avant
publication. L'intégration CMS est volontairement un stub : aucun secret ni
identifiant WordPress/CMS n'est requis ou utilisé et aucune publication publique
n'est faite par ce projet.
