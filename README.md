# ANIMATRIX 2.0

**Every Frame Has a Story.**

ANIMATRIX 2.0 is a full-stack anime discovery, scene identification, personal tracking, conversational AI, and community web platform built with Python Flask, SQLite, and vanilla HTML5/CSS3/JavaScript.

---

## Overview

ANIMATRIX brings anime exploration, frame-level scene search, character lookup, personal watchlists, community discussions, and AI-assisted Q&A into one eight-page Neo Pop web application. All third-party API integrations and user data stay behind the Flask backend so secrets are never exposed to the browser.

https://animatrix-z7b8.onrender.com
---

## Implemented Features

- **Landing Experience (`/`):** Editorial showcase highlighting featured anime, spotlight previews, discovery carousels, and entry points to the platform modules.
- **Anime Discovery & Explore (`/home`):** Browse trending, popular, and seasonal anime, filter by genre, search titles via the AniList GraphQL API, inspect rich detail modals, and add entries directly to your library.
- **Screenshot Identification (`/identify.html`):** Upload, drag and drop, or paste an anime frame to match the anime title, episode, and timestamp using the trace.moe API enriched with AniList metadata (with border-cut, similarity threshold, adult-content filter, file-size validation, and rate limiting).
- **Character Database (`/characters.html`):** Browse popular anime characters, search by name, and view character biographies, anime appearances, and voice actors via AniList.
- **ANIMAI Assistant (`/animai.html`):** Conversational anime assistant backed server-side by the Google Gemini Developer API and grounded with AniList metadata.
- **Personalized Recommendations (`/api/recommendations`):** Library- and review-driven personalized anime recommendations (including cold-start discovery mixes for new accounts and guest fallback picks on the Explore page).
- **User Authentication & Profiles (`/profile.html`):** Local account registration and sign-in with Werkzeug password hashing, signed `HttpOnly` Flask session cookies, session-bound `X-CSRF-Token` protection, and user profile management.
- **Personal Anime Library (`/library.html`):** Track watchlists, watch status, episode progress, personal scores, and notes persisted in SQLite.
- **Community Hub (`/community.html`):** Create, edit, and delete discussion posts and anime reviews, post comments, toggle reactions, and browse user activity.

> **Note on planned work:** `backend/services/ollama_client.py` exists as a standalone helper for future local Ollama visual character recognition and is not wired into the running application.

---

## Technology Stack

- **Backend:** Python 3, Flask (`>=3.0,<4.0`), `python-dotenv`, `requests`
- **Frontend:** Vanilla HTML5, CSS3, and JavaScript (no Node.js build step required)
- **Database:** SQLite (`instance/animatrix.db`, initialized automatically from `backend/database/schema.sql`)
- **Security:** Flask signed sessions, Werkzeug password hashing, session-bound CSRF validation, and sliding-window per-IP rate limiting
- **External APIs:**
  - [AniList GraphQL API](https://anilist.gitbook.io/anilist-apiv2-docs/) (anime and character metadata)
  - [trace.moe API](https://soruly.github.io/trace.moe-api/) (screenshot identification)
  - [Google Gemini Developer API](https://ai.google.dev/) (server-side ANIMAI chat)

---

## Project Directory Structure

```text
ANIMATRIX/
├── .env.example              # Environment configuration template (safe to commit)
├── .gitignore                # Excludes .env, .venv/, __pycache__/, instance/, DB files, and local AGENTS.md instructions
├── README.md
├── backend/
│   ├── app.py                # Flask application factory & entry point
│   ├── config.py             # Environment-based configuration loader
│   ├── requirements.txt      # Python dependencies
│   ├── database/
│   │   ├── connection.py     # SQLite connection manager & schema bootstrap
│   │   └── schema.sql        # Relational SQLite schema
│   ├── routes/               # Flask blueprints (/api/anime, /api/auth, /api/identify, etc.)
│   ├── services/             # Business logic & API clients (AniList, trace.moe, Gemini)
│   └── tests/                # Python unittest suite
└── frontend/
    ├── index.html            # Landing page
    ├── home.html             # Explore & Recommendations
    ├── identify.html         # Screenshot Identification
    ├── characters.html       # Character Database
    ├── animai.html           # ANIMAI Assistant
    ├── library.html          # Personal Anime Library
    ├── community.html        # Community Hub
    ├── profile.html          # User Profile & Activity
    ├── css/                  # Design tokens, base, layout, components, landing & page styles
    └── js/                   # Vanilla JS API client, auth, shell, UI & page modules
```

---

## Prerequisites

- **Python 3.10+** (developed and tested on Python 3.13) with `pip` and `venv`
- **Internet access** for AniList GraphQL, trace.moe, Google Gemini API requests, and Google Fonts

---

## Local Installation (Windows CMD)

1. Clone the repository and open the project directory:

   ```cmd
   git clone <your-repository-url>
   cd ANIMATRIX
   ```

2. Create and activate a Python virtual environment:

   ```cmd
   python -m venv .venv
   .venv\Scripts\activate.bat
   ```

3. Install Python dependencies:

   ```cmd
   pip install -r backend\requirements.txt
   ```

---

## Environment Setup & API Key Configuration

1. Create a local `.env` file from the template:

   ```cmd
   copy .env.example .env
   ```

2. Open `.env` in an editor and configure the required values:

   - **`FLASK_SECRET_KEY` (required for accounts, library, and community writes):**
     Generate a strong random secret key in CMD and paste it into `.env`:

     ```cmd
     python -c "import secrets; print(secrets.token_urlsafe(32))"
     ```

     If `FLASK_SECRET_KEY` is left blank, registration, login, library writes, and community writes return HTTP `503 AUTH_NOT_CONFIGURED`.

   - **`GEMINI_API_KEY` (required for ANIMAI chat):**
     Create a Google Gemini Developer API key in Google AI Studio and set `GEMINI_API_KEY=<your-key>` in `.env`. You can also adjust `GEMINI_MODEL` (defaults to `gemini-3.8-flash`). Without a key, `/api/animai/status` reports ANIMAI as unconfigured while the rest of the site continues working.

   - **`TRACE_MOE_API_KEY` (optional):**
     Screenshot identification uses trace.moe's free anonymous tier by default; leave this blank unless you have a supporter key.

   - **AniList GraphQL:** Requires no API key.

> [!CAUTION]
> **Security Warning:** Never commit `.env`, API keys (`GEMINI_API_KEY`, `TRACE_MOE_API_KEY`), session secrets (`FLASK_SECRET_KEY`), or local SQLite database files (`instance/animatrix.db`, `*.db`, `*.sqlite*`) to Git or any public repository.

---

## Running the Application

From the project root with your virtual environment activated:

```cmd
python -m backend.app
```

By default (from `.env.example`), Flask starts locally on:

- `http://127.0.0.1:5000` (Landing page)
- `http://127.0.0.1:5000/home` (Explore page)
- `http://127.0.0.1:5000/api/health` (Backend health check)

The SQLite database at `DATABASE_PATH` (default: `instance/animatrix.db`) is created and initialized automatically on first database access.

---

## Running Backend Tests

Run the full backend `unittest` suite from the project root:

```cmd
python -m unittest discover -s backend/tests -v
```

---

## Deployment Architecture & Notes

ANIMATRIX 2.0 supports both **local development** and **production deployment** (including Render Web Service + managed PostgreSQL such as Neon, configured in `render.yaml`):

- **WSGI server & runtime:** Production dependencies in `backend/requirements.txt` include `gunicorn`, `psycopg[binary]`, and `psycopg-pool`, with Python `3.13.6` pinned in `.python-version`. In `render.yaml`, Render serves the Flask application through Gunicorn using a single-worker threaded process (`gunicorn -w 1 --threads 4 --timeout 120 --bind 0.0.0.0:$PORT backend.app:app`), which keeps in-memory `TTLCache` and sliding-window rate limiters coherent per instance.
- **Dual-backend database (PostgreSQL & SQLite):** Setting `DATABASE_URL` configures PostgreSQL with pooled connections (intended for production hosts such as Neon). Leaving `DATABASE_URL` empty keeps local development on SQLite via `DATABASE_PATH` (`instance/animatrix.db`).
- **Required Render environment configuration:**
  - Configure `FLASK_SECRET_KEY`, `DATABASE_URL`, and `GEMINI_API_KEY` privately in the Render Dashboard (`sync: false` in `render.yaml`, alongside optional `TRACE_MOE_API_KEY`), and never commit real credentials.
  - Set `GEMINI_MODEL` to `gemini-3.5-flash-lite` (explicitly set in `render.yaml`).
  - Configure `FLASK_ENV=production`, `FLASK_DEBUG=false`, `SESSION_COOKIE_SECURE=true`, and `TRUST_PROXY_HEADERS=true` in production so `ProxyFix` trusts the Render reverse proxy (`X-Forwarded-For` / `X-Forwarded-Proto`) and session cookies require HTTPS.
- **Rate-limit config note:** As documented in `.env.example`, `LIBRARY_WRITE_RATE_LIMIT_PER_MINUTE` is not loaded from `.env` by `backend/config.py`; library write endpoints fall back to `COMMUNITY_WRITE_RATE_LIMIT_PER_MINUTE`.
