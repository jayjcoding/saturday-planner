"""Shareable plan links: the plan is compressed into the URL, so no database is needed."""
from __future__ import annotations

import base64
import json
import zlib

DROP_KEYS = ("route_geometry",)  # the map falls back to straight lines between stops
MAX_LEN = 7000  # stay well under common URL limits


def encode(plan: dict) -> str | None:
    slim = {k: v for k, v in plan.items() if k not in DROP_KEYS}
    raw = json.dumps(slim, ensure_ascii=False, separators=(",", ":")).encode()
    token = base64.urlsafe_b64encode(zlib.compress(raw, 9)).decode().rstrip("=")
    if len(token) > MAX_LEN:
        for it in slim.get("items", []):  # drop wiki blurbs if too long
            if it.get("place"):
                it["place"].pop("wiki", None)
        raw = json.dumps(slim, ensure_ascii=False, separators=(",", ":")).encode()
        token = base64.urlsafe_b64encode(zlib.compress(raw, 9)).decode().rstrip("=")
    return token if len(token) <= MAX_LEN else None


def decode(token: str) -> dict | None:
    try:
        pad = "=" * (-len(token) % 4)
        d = zlib.decompressobj()
        raw = d.decompress(base64.urlsafe_b64decode(token + pad), 200_000)  # hard cap against zip bombs
        if d.unconsumed_tail:
            return None
        plan = json.loads(raw)
        return plan if isinstance(plan, dict) and isinstance(plan.get("items"), list) and plan.get("totals") else None
    except Exception:
        return None
