"""Run from the repository root via python -m tests.browser_server."""
from pathlib import Path
from tempfile import TemporaryDirectory
from app import create_app

with TemporaryDirectory() as folder:
    root = Path(folder)
    create_app(dict(DATABASE=root/'test.db', UPLOADS=root/'files')).run(host='0.0.0.0', port=5019)
