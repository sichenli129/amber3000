"""
routes/qq.py — QQ access-list editor (blueprint "qq").

  GET  /api/qq/access   authenticated normal/super lists; no account metadata
  POST /api/qq/access   authenticated save (one QQ id per line in the UI)
"""

from __future__ import annotations

import re

from flask import Blueprint, jsonify, request, session

from core.im import qq_config

bp = Blueprint("qq", __name__)

_ID_RE = re.compile(r"^\d{5,12}$")


def _auth_error():
    if session.get("authenticated"):
        return None
    return jsonify({"ok": False, "error": "authentication required"}), 401


def _parse_ids(raw) -> list[str]:
    """Accept list or newline text; keep digit-only QQ ids."""
    if isinstance(raw, str):
        lines = raw.splitlines()
    elif isinstance(raw, list):
        lines = [str(x) for x in raw]
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for line in lines:
        s = str(line).strip()
        if not s or s.startswith("#"):
            continue
        digits = re.sub(r"\D", "", s)
        if digits and _ID_RE.match(digits) and digits not in seen:
            seen.add(digits)
            out.append(digits)
    return out


@bp.route("/api/qq/access", methods=["GET"])
def qq_access_get():
    auth = _auth_error()
    if auth:
        return auth
    cfg = qq_config.load_qq_config()
    access = qq_config.load_access_lists()
    return jsonify({
        "enabled": cfg is not None,
        "whitelist": access["whitelist"],
        "blacklist": access["blacklist"],
        "super_users": access["super_users"],
        "super_groups": access["super_groups"],
    })


@bp.route("/api/qq/access", methods=["POST"])
def qq_access_post():
    auth = _auth_error()
    if auth:
        return auth
    body = request.get_json(silent=True) or {}
    wl = _parse_ids(body.get("whitelist"))
    bl = _parse_ids(body.get("blacklist"))
    su = _parse_ids(body.get("super_users"))
    sg = _parse_ids(body.get("super_groups"))
    owner = qq_config.load_owner_qq()

    owner_lists = [
        name for name, values in (
            ("白名单", wl), ("黑名单", bl), ("超级用户", su),
        )
        if owner and owner in values
    ]
    if owner_lists:
        return jsonify({
            "ok": False,
            "error": f"主人身份不可加入或修改访问列表：{'、'.join(owner_lists)}",
        }), 400

    overlap = sorted(set(wl) & set(bl))
    if overlap:
        return jsonify({
            "ok": False,
            "error": f"同一 QQ 不能同时在白名单与黑名单：{', '.join(overlap)}",
        }), 400
    privileged_overlap = sorted(set(su) & (set(wl) | set(bl)))
    if privileged_overlap:
        return jsonify({
            "ok": False,
            "error": (
                "超级用户不能同时出现在普通白名单或黑名单："
                + ", ".join(privileged_overlap)
            ),
        }), 400
    try:
        qq_config.save_access_lists(
            wl, bl, su, sg,
            owner_qq=owner,
        )
    except ValueError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({
        "ok": True,
        "whitelist": wl,
        "blacklist": bl,
        "super_users": su,
        "super_groups": sg,
    })
