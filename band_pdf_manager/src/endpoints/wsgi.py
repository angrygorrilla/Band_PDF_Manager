"""Entry point for gunicorn, as the container runs the app:

    gunicorn --workers 1 --threads 8 --timeout 0 --bind :$PORT wsgi:app

One process only: the job queue and its worker thread live in memory (until plan step G4 moves them to
Cloud Tasks). Settings come from the environment; config/development.env is never read here, so Vision
is live unless BPM_VISION_MODE says otherwise.
"""
from pdf_endpoint import app, start_background

start_background()

__all__ = ["app"]
