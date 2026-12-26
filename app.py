# Alias module so start commands like `gunicorn app:app` or `uvicorn app:app` work.
from server import app  # noqa: F401
