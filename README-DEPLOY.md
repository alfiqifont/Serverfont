# Railway deployment — release 2026.11.15-v6

- Start command: `gunicorn app:app --config gunicorn.conf.py` (already in railway.json / Procfile)
- Health check: `/health`  (returns the release string)
- Env vars (optional): `ALLOWED_ORIGINS` (comma separated), `WEB_CONCURRENCY` (default 1)
- Settings -> Networking -> Generate Domain to get the public URL.
