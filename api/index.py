"""
Vercel Serverless Entrypoint for FastAPI
Handles Vercel path rewriting and ensures correct ASGI route matching.
"""

import os
import sys
from urllib.parse import parse_qsl, urlencode

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.main import app as fastapi_app


async def app(scope, receive, send):
    """
    ASGI middleware ensuring Vercel rewrites preserve the original client path
    and query string for every FastAPI route.
    """
    if scope["type"] == "http":
        qs_bytes = scope.get("query_string", b"") or b""
        qs_str = qs_bytes.decode("utf-8", errors="ignore")
        pairs = parse_qsl(qs_str, keep_blank_values=True)
        vpath = None
        kept = []
        for k, v in pairs:
            if k == "__vpath" and vpath is None:
                vpath = v
            else:
                kept.append((k, v))
        if vpath is not None:
            scope["query_string"] = urlencode(kept).encode("utf-8")

        headers = dict(scope.get("headers", []))
        raw_path = (
            vpath.encode("utf-8")
            if vpath is not None
            else (
                headers.get(b"x-pathname")
                or headers.get(b"x-forwarded-uri")
                or headers.get(b"x-vercel-original-url")
            )
        )
        if not raw_path:
            mp = headers.get(b"x-matched-path")
            if mp and mp not in (b"/api/index.py", b"/api", b"/api/"):
                raw_path = mp

        if raw_path:
            clean_path = raw_path.decode("utf-8", errors="ignore")
            if "?" in clean_path:
                clean_path = clean_path.split("?", 1)[0]
            while "//" in clean_path:
                clean_path = clean_path.replace("//", "/")
            if not clean_path.startswith("/"):
                clean_path = "/" + clean_path
            if clean_path in ("/api/index.py", "/api", "/api/"):
                clean_path = "/api/predict" if scope.get("method") == "POST" else "/"
            scope["path"] = clean_path
        elif scope.get("path") in ("/api/index.py", "/api", "/api/"):
            scope["path"] = "/api/predict" if scope.get("method") == "POST" else "/"

    await fastapi_app(scope, receive, send)
