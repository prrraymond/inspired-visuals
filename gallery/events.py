#!/usr/bin/env python3
"""
Discovery funnel events: what people searched FOR, never what they typed.

There is no analytics service in this app, and adding one is not justified by a
funnel this size. Events are structured JSON lines on stdout -- which Vercel's
log drain already collects -- and, locally, appended to gallery/cache/events.jsonl
for Scripts/discovery_funnel.py to read.

Privacy is enforced HERE, not trusted to the browser:

  * Only events in EVENTS are accepted, and only the properties listed for each.
    Anything else is dropped before it is written.
  * A query arrives as what search UNDERSTOOD -- taxonomy keys like "line" or
    "change", which are this app's vocabulary, not the person's words -- plus its
    length. The raw text is never sent, so it cannot be logged.
  * A dataset arrives as its shape: row and column counts, and how many columns of
    each kind. No column names, no values.
  * The session id is random, per tab, and lives in sessionStorage. No cookie, no
    user id, no IP address in the record. The browser sends nothing when Do Not
    Track or Global Privacy Control is on.
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import re

LOCAL_LOG = pathlib.Path(__file__).parent / "cache" / "events.jsonl"

_KEY = re.compile(r"^[a-z0-9_\-]{1,40}$")
_ID = re.compile(r"^[A-Za-z0-9_\-]{1,40}$")

# event -> allowed properties and their types.
_Q = {"mode": str, "q_len": int, "q_words": int, "families": list, "intents": list,
      "styles": list, "features": list, "filters": list, "results": int, "complete": int,
      "corrected": bool, "reformulation": bool, "sort": str}
EVENTS: dict[str, dict] = {
    "search_submitted": _Q,
    "zero_results": _Q,
    "results_viewed": {**_Q, "page": int},
    "suggestion_selected": {"kind": str, "key": str, "position": int},
    "filter_applied": {"group": str, "key": str, "on": bool, "results": int},
    "template_previewed": {"template": str, "position": int, "from": str},
    "template_selected": {"template": str, "position": int, "from": str},
    "similar_selected": {"template": str, "from_template": str, "position": int},
    "data_provided": {"rows": int, "columns": int, "kinds": dict, "source": str},
    "recommendations_shown": {"count": int, "ready": int, "changed": int, "failed": int,
                              "unfit": int, "goals": list},
    "recommended_selected": {"template": str, "position": int, "status": str},
    "recommendation_changed": {"template": str, "from_template": str},
    "mapping_changed": {"template": str, "role_type": str},
    "render_attempted": {"template": str, "with_user_data": bool},
    "render_succeeded": {"template": str, "with_user_data": bool, "since_start_ms": int,
                         "first": bool},
    "render_failed": {"template": str, "with_user_data": bool, "stage": str},
}


def _clean(value, typ):
    if typ is bool:
        return bool(value)
    if typ is int:
        if isinstance(value, bool):
            return int(value)
        try:
            return max(0, min(int(value), 10**9))
        except (TypeError, ValueError, OverflowError):     # Infinity, NaN, "abc"
            return None
    if typ is str:
        s = str(value)
        return s if _ID.match(s) else None
    if typ is list:
        if not isinstance(value, list):
            return None
        # Lists hold vocabulary keys only ("family:line"), never free text.
        return [str(v)[:60] for v in value[:12]
                if isinstance(v, str) and all(_KEY.match(p) for p in v.split(":"))]
    if typ is dict:
        if not isinstance(value, dict):
            return None
        out = {k: _clean(v, int) for k, v in list(value.items())[:8] if _KEY.match(str(k))}
        return {k: v for k, v in out.items() if v is not None}
    return None


def record(payload: dict, *, local: bool) -> dict | None:
    """Validate one event and write it. Returns what was written, or None."""
    if not isinstance(payload, dict):
        return None
    name = payload.get("event")
    allowed = EVENTS.get(name) if isinstance(name, str) else None
    if allowed is None:
        return None
    props = payload.get("props")
    if not isinstance(props, dict):
        props = {}
    clean = {}
    for k, typ in allowed.items():
        if k in props:
            v = _clean(props[k], typ)
            if v is not None:
                clean[k] = v
    sid = payload.get("sid")
    row = {"t": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "event": name, "sid": sid if isinstance(sid, str) and _ID.match(sid) else None,
           "props": clean}
    line = json.dumps(row, separators=(",", ":"))
    print(f"[discovery] {line}", flush=True)
    if local:
        try:
            LOCAL_LOG.parent.mkdir(parents=True, exist_ok=True)
            with LOCAL_LOG.open("a") as f:
                f.write(line + "\n")
        except OSError:
            pass
    return row
