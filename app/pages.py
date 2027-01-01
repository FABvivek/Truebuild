"""The HTML templates, shared by every module that shows a page."""

import hashlib
from pathlib import Path

from fastapi.templating import Jinja2Templates

APP_DIR = Path(__file__).parent


def static_url(name):
    """Add a code that changes with the file, so browsers never use an old saved copy."""
    content = (APP_DIR / "static" / name).read_bytes()
    return f"/static/{name}?v={hashlib.sha256(content).hexdigest()[:8]}"


templates = Jinja2Templates(directory=APP_DIR / "templates")
templates.env.globals["static_url"] = static_url
