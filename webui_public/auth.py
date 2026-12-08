"""
auth.py — the session gate for protected pages.

Extracted from app.py (2026-07, refactor step 4e). _require_auth() returns a
redirect to /login (preserving ?next=) when the session isn't authenticated,
else None. Shared by the page routes (/, /call, /pet, /plaza) — living in a
neutral module lets the page blueprints import it without touching app.py.

url_for("pages.login") resolves at request time; the login endpoint lives in
the "pages" blueprint (routes/pages.py) since step 4h.
"""

from flask import session, redirect, url_for, request


def _require_auth():
    """Return a redirect to /login if the session is not authenticated.
    Preserves the originally requested URL via ?next= so login returns there."""
    if not session.get("authenticated"):
        return redirect(url_for("pages.login", next=request.path))
    return None
