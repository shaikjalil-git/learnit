<div align="center">

# ⚡ LearnIt

**Turn any YouTube video into a structured, interactive course — 100% free forever, zero paywalls.**

[![CI](https://img.shields.io/github/actions/workflow/status/shaikjalil-git/learnit/ci.yml?label=CI&style=flat-square)](.github/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg?style=flat-square)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg?style=flat-square)](https://fastapi.tiangolo.com/)
[![License: MIT](https://img.shields.io/badge/License-MIT-ffe17c.svg?style=flat-square)](LICENSE)

</div>

---

## ✨ Features

- **Whole-Video Topic Naming** — Reads YouTube chapters and the full video transcript to name modules and parts by actual topic (never raw filler lines). Optionally integrates with `GEMINI_API_KEY` or `OPENAI_API_KEY`, or runs 100% free with zero API keys.
- **Custom Partitioning & Manual Editor** — Choose your module count, part count, and break intervals before generating, or reorder/rename/insert study breaks anytime inside the Course Player.
- **Interactive Skill Quest Path** — Horizontal chapter journey map (`🚀 START → Chapters → 🏆 GOAL`), vertical connected milestone spine, XP counter, and animated Mastery Ring.
- **Adaptive 2-Min Placement Test** — Skip lessons you already know to cut hours off long tutorials.
- **Recharge & Focus Lounge** — Dedicated study break stage with breathing animation and live countdown timer.
- **Timestamped Notes, Scratchpad & Quizzes** — Clickable `▶ MM:SS` timestamps jump straight to the exact moment in the embedded YouTube player, paired with an auto-saved personal scratchpad and instant quizzes.
- **Neo-Brutalist UI + Color Customizer + Black Dark Mode** — Switch dominant accent colors live or toggle true-black Dark Mode.

---

## 🗂️ Project Structure

```text
learnit/
├── .github/
│   └── workflows/
│       └── ci.yml              # GitHub Actions: pytest + Docker build
├── src/
│   └── learnit/
│       ├── __init__.py
│       ├── auth.py             # scrypt password hashing & HMAC-SHA256 session cookies
│       ├── main.py             # FastAPI app, auth routes, security headers, CORS & API
│       ├── course_engine.py    # YouTube chapter/transcript parser & topic-naming engine
│       └── database.py         # SQLite WAL persistence, users & user-scoped courses
├── static/
│   └── index.html              # Responsive Neo-Brutalist frontend (Light/Dark + Color Picker)
├── tests/
│   └── test_app.py             # Automated API & course-engine tests
├── .dockerignore
├── .env.example
├── .gitignore
├── CONTRIBUTING.md
├── Dockerfile                  # Non-root production container with HEALTHCHECK
├── LICENSE
├── Procfile                    # Railway / Fly.io / Heroku entrypoint
├── pyproject.toml              # Package metadata & pytest config
├── render.yaml                 # 1-Click Render Blueprint with persistent /data disk
└── requirements.txt
```

---

## 🚀 Quick Start (Local)

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Run with auto-reload (Windows PowerShell: $env:PYTHONPATH="src"; uvicorn learnit.main:app --reload)
PYTHONPATH=src uvicorn learnit.main:app --host 127.0.0.1 --port 8000 --reload
```

Open **http://127.0.0.1:8000** in your browser.

---

## ☁️ Production Deployment

### Option 1: Docker
```bash
docker build -t learnit .
docker run -d -p 8000:8000 -v learnit_data:/data --name learnit learnit
```

### Option 2: Render (1-Click Blueprint)
1. Push this repository to GitHub.
2. In Render, click **New → Blueprint** and select your repo.
3. `render.yaml` automatically provisions the web service, `/health` probe, and a 1 GB persistent disk mounted at `/data`.

### Option 3: Railway / Fly.io / Heroku
Uses `Procfile`:
```text
web: PYTHONPATH=src uvicorn learnit.main:app --host 0.0.0.0 --port ${PORT:-8000}
```

---

## 🔌 API Reference

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Health check & stored course count |
| `POST` | `/api/auth/register` | Create a free user account & set session cookie |
| `POST` | `/api/auth/login` | Sign in with email & password |
| `POST` | `/api/auth/logout` | Clear session cookie |
| `GET` | `/api/auth/me` | Get current authenticated user (or `null` for guests) |
| `GET` | `/api/courses` | List all courses |
| `GET` | `/api/courses/{id}` | Get full course curriculum, notes, quizzes & progress |
| `POST` | `/api/courses/generate` | Generate a structured course from a YouTube URL |
| `PUT` | `/api/courses/{id}/structure` | Save custom modules, parts, timestamps & breaks |
| `POST` | `/api/courses/{id}/progress` | Persist completed/skipped lessons & daily pace |
| `DELETE` | `/api/courses/{id}` | Delete a course |

---

## 🧪 Testing

```bash
pytest -v
```

## ⚙️ Environment Variables

Copy `.env.example` to `.env` if you want to customize:
- `DB_PATH` — SQLite file location (default `./learnit.db`; `/data/learnit.db` in Docker/Render)
- `ALLOWED_ORIGINS` — Comma-separated CORS origins (default `*`)
- `GEMINI_API_KEY` / `OPENAI_API_KEY` — Optional LLM keys for enhanced topic naming

---

## 📄 License

Released under the [MIT License](LICENSE).
