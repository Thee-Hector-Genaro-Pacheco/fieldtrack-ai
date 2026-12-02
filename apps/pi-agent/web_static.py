"""Serve the built web dashboard (apps/web production build) from the agent.

deploy/build-web.sh builds apps/web and copies dist/ to WEB_DIST_DIR (default
apps/pi-agent/web_dist, gitignored). The directory is read per request, so a
new build shows up without restarting the agent.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, JSONResponse

AGENT_DIR = Path(__file__).resolve().parent
DEFAULT_WEB_DIST = AGENT_DIR / "web_dist"

# Vite puts content-hashed bundles in /assets, so they can be cached forever
IMMUTABLE = "public, max-age=31536000, immutable"
REVALIDATE = "no-cache"

ROOT_FILES = {
    "manifest.webmanifest": "application/manifest+json",
    "favicon.svg": "image/svg+xml",
    "apple-touch-icon.png": "image/png",
}

router = APIRouter()


def web_dist_dir() -> Path:
    return Path(os.getenv("WEB_DIST_DIR", str(DEFAULT_WEB_DIST))).resolve()


def _safe_file(base: Path, relative: str) -> Optional[Path]:
    """Resolve relative under base, refusing anything that escapes it."""
    try:
        candidate = (base / relative).resolve()
        candidate.relative_to(base)
    except (ValueError, OSError):
        return None
    return candidate if candidate.is_file() else None


@router.get("/", include_in_schema=False)
@router.get("/index.html", include_in_schema=False)
def index():
    index_file = web_dist_dir() / "index.html"
    if index_file.is_file():
        return FileResponse(index_file, media_type="text/html", headers={"Cache-Control": REVALIDATE})
    # No build deployed (e.g. Mac dev with Vite on :5173)
    return JSONResponse(
        {
            "service": "FieldTrack AI Pi Agent",
            "status": "online",
            "dashboard": "not built: run deploy/build-web.sh",
        }
    )


def _serve(subdir: str, path: str, cache: str):
    base = web_dist_dir()
    found = _safe_file(base / subdir, path) if (base / subdir).is_dir() else None
    if found is None:
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(found, headers={"Cache-Control": cache})


@router.get("/assets/{path:path}", include_in_schema=False)
def assets(path: str):
    return _serve("assets", path, IMMUTABLE)


@router.get("/icons/{path:path}", include_in_schema=False)
def icons(path: str):
    return _serve("icons", path, REVALIDATE)


def _root_file_route(name: str, media_type: str):
    def handler():
        found = _safe_file(web_dist_dir(), name)
        if found is None:
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(found, media_type=media_type, headers={"Cache-Control": REVALIDATE})

    router.add_api_route(f"/{name}", handler, methods=["GET"], include_in_schema=False)


for _name, _type in ROOT_FILES.items():
    _root_file_route(_name, _type)
