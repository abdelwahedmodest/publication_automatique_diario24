# Diario Digital 24 — automatisation éditoriale

Pipeline Python 3.11+ qui sélectionne l'angle éditorial du jour, collecte et
déduplique des flux RSS, extrait les articles, fait rédiger un article SEO en
espagnol avec Google Gen AI, le valide, l'exporte en Markdown/JSON puis peut
l'illustrer, le publier via Blogger/WordPress et consigner son URL dans Google Sheets.

## Architecture

- `config/angles.json` et `config/feeds.yaml` sont les paramètres éditoriaux et RSS.
- `src/fetcher.py` télécharge les flux avec délais configurables, extrait les pages
  via Trafilatura, filtre les contenus anciens et dédoublonne URL et titre avec SQLite.
- `src/model_rotator.py` utilise exclusivement le SDK officiel `google-genai`.
  Le mode `fallback_chain` part du premier modèle; `round_robin` persiste dans SQLite
  l'index de départ entre exécutions. Un quota journalier `429 RESOURCE_EXHAUSTED`
  (`GenerateRequestsPerDayPerProjectPerModel-FreeTier`, `PerDay` ou long `retryDelay`)
  fait basculer immédiatement vers le modèle suivant sans nouvelle tentative ni attente;
  les rate-limits courts et erreurs 500/502/503/504 utilisent une courte attente
  exponentielle. Une réponse qui ne respecte pas le schéma JSON est retentée
  `GEMINI_SCHEMA_RETRIES` fois sur le même modèle avec rappel strict du schéma, puis
  le repli continue sur le modèle suivant. `GEMINI_TOTAL_TIMEOUT_SECONDS`,
  `GEMINI_REQUEST_TIMEOUT_SECONDS` et `GEMINI_MAX_ATTEMPTS` plafonnent chaque
  exécution. Le modèle utilisé est consigné au log et dans le JSON du brouillon.
- `src/synthesizer.py` impose un modèle Pydantic strict et des consignes anti-hallucination.
  La validation vérifie notamment que chaque URL citée appartient aux sources collectées.
- `src/validator.py` contrôle les champs SEO, les doublons, le nombre de mots et la structure.
- `src/publisher.py` écrit un Markdown lisible et un JSON machine; l'état est toujours `draft`.
- `src/unsplash_client.py` recherche et télécharge une image avec les crédits Unsplash.
- `src/blog_publisher.py` publie sur Blogger/WordPress ou utilise `local_stub`.
- `src/url_fetcher.py` vérifie l'URL de l'article publié.
- `src/sheets_tracker.py` ajoute la ligne de suivi dans Google Sheets.
- `src/main.py` orchestre ces étapes; `--dry-run` n'appelle aucun service externe
  de publication ou de suivi.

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

Modifier `.env` et renseigner `GEMINI_API_KEY`. Pour une publication réelle,
configurer `BLOG_PLATFORM` et ses identifiants, ainsi que l'accès Google Sheets.
Blogger rafraîchit automatiquement son jeton OAuth avant chaque requête API avec
`BLOGGER_CLIENT_ID`, `BLOGGER_CLIENT_SECRET` et `BLOGGER_REFRESH_TOKEN`.
`BLOGGER_ACCESS_TOKEN` n'est accepté qu'en repli si aucun refresh token n'est fourni.
WordPress utilise un mot de passe d'application. L'image Unsplash est facultative.
Les fichiers de compte de service et les identifiants ne doivent pas être commités.
Les identifiants de modèles
dépendent de ceux activés pour votre compte/projet Google; adaptez
`GEMINI_FREE_MODELS` aux noms effectivement disponibles. Les valeurs d'exemple
ne sont pas des clés API. `GEMINI_ROTATION_STRATEGY` accepte `fallback_chain`
ou `round_robin`. `GEMINI_MAX_ATTEMPTS` borne le nombre de modèles essayés,
`GEMINI_SCHEMA_RETRIES` (défaut 1) le nombre de réessais ciblés par modèle sur
erreur de schéma, et `GEMINI_TOTAL_TIMEOUT_SECONDS` (défaut 600) /
`GEMINI_REQUEST_TIMEOUT_SECONDS` (défaut 240) les budgets de temps globaux et
par requête.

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

Les résultats sont écrits dans `outputs/drafts/`, les images dans `outputs/images/`, les logs dans `logs/` et
l'historique SQLite dans `data/`. Tous ces répertoires ainsi que `.env` sont exclus
du contrôle de version. Les flux distants peuvent modifier leurs URL ou leur
politique d'accès; en cas d'indisponibilité, vérifier `config/feeds.yaml` et le log.
Les variables `FEED_TIMEOUT_SECONDS`, `FEED_MAX_ITEMS_PER_FEED`,
`MAX_TOTAL_SOURCES` et `USER_AGENT` règlent la collecte; les réglages par flux
restent définis dans `config/feeds.yaml`.

## Publication automatique avec GitHub Actions

Le workflow `.github/workflows/daily_publication.yml` s'exécute chaque jour à
08:00 UTC et peut aussi être lancé depuis l'onglet **Actions**. Le lancement
manuel accepte `day` (`auto` ou un jour de la semaine) et `dry_run`. L'historique
anti-doublon et la rotation des modèles sont conservés dans le cache
`data/diario24.sqlite`.

Dans **Settings → Secrets and variables → Actions**, créer les **Secrets** suivants:

- `GEMINI_API_KEY` — requis pour la génération.
- `BLOGGER_BLOG_ID` — identifiant numérique du blog Blogger cible.
- `GOOGLE_SHEET_ID` — identifiant de la Google Sheet de suivi.
- `BLOGGER_CLIENT_ID`, `BLOGGER_CLIENT_SECRET`, `BLOGGER_REFRESH_TOKEN` — requis
  si `BLOG_PLATFORM=blogger`.
- `GOOGLE_SERVICE_ACCOUNT_JSON` — contenu JSON du compte de service, requis si
  le suivi Google Sheets est activé.
- `UNSPLASH_ACCESS_KEY` — facultatif, pour illustrer les articles.
- `BLOGGER_ACCESS_TOKEN` — facultatif, jeton d'accès de repli quand aucun
  `BLOGGER_REFRESH_TOKEN` n'est configuré.

`BLOGGER_BLOG_ID` et `GOOGLE_SHEET_ID` doivent être créés dans **Secrets**, pas
seulement dans **Variables** : le workflow les lit via `secrets.*` et une valeur
absente produit une chaîne vide dans le runner (d'où l'erreur
`BLOGGER_BLOG_ID est requis pour Blogger`). Une étape de validation échoue
maintenant immédiatement si un secret requis manque.

Créer ces GitHub **Variables** pour les réglages non sensibles:
`GEMINI_FREE_MODELS`, `GEMINI_ROTATION_STRATEGY`, `GEMINI_MAX_ATTEMPTS`,
`GEMINI_SCHEMA_RETRIES`, `GEMINI_TOTAL_TIMEOUT_SECONDS`,
`GEMINI_REQUEST_TIMEOUT_SECONDS`, `BLOG_PLATFORM`, `BLOG_POST_STATUS` et
`GOOGLE_SHEET_WORKSHEET`. `BLOG_POST_STATUS` vaut `publish` par défaut (URL
publique); le définir sur `draft` uniquement pour tester. Le job est aussi
plafonné par `timeout-minutes: 15` dans GitHub Actions. Le compte de service
temporaire est supprimé même si le job échoue; les brouillons et journaux sont
conservés comme artefact Actions.

## Limites éditoriales et intégration CMS

La génération assistée n'est pas une validation journalistique. Un éditeur doit
contrôler l'exactitude des faits, citations, attribution, équilibre et droits avant
publication. `BLOG_POST_STATUS` accepte `draft` ou `publish`; commencer par les
brouillons et valider les identifiants et autorisations CMS/Google avant activation.
