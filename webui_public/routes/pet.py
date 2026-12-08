"""
routes/pet.py — the AMBER PET pendant page + device status (blueprint "pet").

Extracted from app.py (2026-07, refactor step 4f):
  GET /pet          the pixel-face pendant voice device (auth-gated).
  GET /api/device   the pendant's bound shard (persists across restarts).

/pet binds to _DEVICE_SHARD (core/device.py), NOT the sidebar's active shard —
that's why it reads _device.get_shard() rather than state._ACTIVE_SHARD. The live
voice loop reuses /api/stt + /api/chat (source:"pet") + /api/tts, which live in
their own blueprints; this file is just the page + the bind read.
"""

from flask import Blueprint, render_template, jsonify

from core import device as _device
from auth import _require_auth
from shard_web import _read_shard_theme

bp = Blueprint("pet", __name__)


@bp.route("/pet")
def pet_page():
    """Phase 1a/1b — pixel-face pendant voice device (bound shard via device.json)."""
    auth = _require_auth()
    if auth:
        return auth
    device_shard  = _device.get_shard()
    initial_theme = _read_shard_theme(device_shard) or {}
    return render_template(
        "pet.html",
        device_shard  = device_shard,
        initial_theme = initial_theme,
    )


@bp.route("/api/device", methods=["GET"])
def device_status():
    """Return the pendant's bound shard (persists across restarts)."""
    st = _device.get_state()
    return jsonify({"shard": st["shard"], "updated_at": st.get("updated_at"), "updated_by": st.get("updated_by")})
