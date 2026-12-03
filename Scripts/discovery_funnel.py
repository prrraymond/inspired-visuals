#!/usr/bin/env python3
"""
The discovery funnel, from the events gallery/events.py writes.

    python3 Scripts/discovery_funnel.py                       # gallery/cache/events.jsonl
    python3 Scripts/discovery_funnel.py vercel-logs.txt       # or any log with [discovery] lines
    vercel logs <url> | python3 Scripts/discovery_funnel.py -

Reads JSON lines, or log lines carrying "[discovery] {...}" anywhere in them (the
form stdout reaches Vercel's logs in). Sessions are the per-tab random ids the
browser sends; there is nothing else to join on, by design.

Every rate prints with its numerator and denominator. A rate over a handful of
sessions is an anecdote, and should read like one.
"""
from __future__ import annotations

import collections
import json
import pathlib
import statistics
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT = ROOT / "gallery" / "cache" / "events.jsonl"
_DEC = json.JSONDecoder()


def read(lines) -> list[dict]:
    out = []
    for line in lines:
        at = line.find("[discovery] ")
        start = at + len("[discovery] ") if at >= 0 else line.find("{")
        if start < 0:
            continue
        try:
            row, _ = _DEC.raw_decode(line[start:].strip())
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and row.get("event"):
            out.append(row)
    out.sort(key=lambda r: r.get("t") or "")
    return out


def rate(n: int, d: int) -> str:
    return f"{n / d:6.1%}  ({n}/{d})" if d else "     —  (0/0)"


def funnel(rows: list[dict]) -> dict:
    by_sid = collections.defaultdict(list)
    for r in rows:
        by_sid[r.get("sid") or "-"].append(r)

    searched = picked_after_search = 0
    selections = rendered_after_select = 0
    shown = accepted = 0
    first_ms = []
    for events in by_sid.values():
        names = [e["event"] for e in events]
        if "search_submitted" in names:
            searched += 1
            i = names.index("search_submitted")
            if any(n in ("template_selected", "recommended_selected") for n in names[i:]):
                picked_after_search += 1
        for k, e in enumerate(events):
            if e["event"] in ("template_selected", "recommended_selected"):
                selections += 1
                t = e["props"].get("template")
                if any(x["event"] == "render_succeeded" and x["props"].get("template") == t
                       for x in events[k:]):
                    rendered_after_select += 1
        if "recommendations_shown" in names:
            shown += 1
            if "recommended_selected" in names:
                accepted += 1
        first_ms += [e["props"]["since_start_ms"] for e in events
                     if e["event"] == "render_succeeded" and e["props"].get("first")
                     and isinstance(e["props"].get("since_start_ms"), int)]

    submits = [r for r in rows if r["event"] == "search_submitted"]
    zero = [r for r in rows if r["event"] == "zero_results" and r["props"].get("q_len")]
    reform = [r for r in submits if r["props"].get("reformulation")]
    attempts = sum(1 for r in rows if r["event"] == "render_attempted")
    ok = sum(1 for r in rows if r["event"] == "render_succeeded")
    return {
        "sessions": len(by_sid),
        "events": collections.Counter(r["event"] for r in rows),
        "search_to_selection": (picked_after_search, searched),
        "selection_to_render": (rendered_after_select, selections),
        "render_success": (ok, attempts),
        "zero_result_rate": (len(zero), len(submits)),
        "reformulation_rate": (len(reform), len(submits)),
        "data_first_acceptance": (accepted, shown),
        "first_chart_ms": first_ms,
        "zero_result_understood": collections.Counter(_understood(r["props"]) for r in zero),
    }


def _understood(props: dict) -> str:
    parts = [f"{k}={'+'.join(props[k])}" for k in ("families", "intents", "styles", "features",
                                                   "filters") if props.get(k)]
    return ", ".join(parts) or "(nothing recognised)"


def main() -> int:
    src = sys.argv[1] if len(sys.argv) > 1 else str(DEFAULT)
    if src == "-":
        rows = read(sys.stdin)
    else:
        path = pathlib.Path(src)
        if not path.exists():
            print(f"no events at {path}")
            return 1
        rows = read(path.read_text().splitlines())
    if not rows:
        print("no discovery events found")
        return 1
    f = funnel(rows)
    print(f"{len(rows)} events, {f['sessions']} sessions, "
          f"{rows[0]['t']} → {rows[-1]['t']}\n")
    print(f"  search → template selected        {rate(*f['search_to_selection'])}   sessions")
    print(f"  selected → rendered with own data {rate(*f['selection_to_render'])}   selections")
    print(f"  render attempts that drew         {rate(*f['render_success'])}")
    print(f"  zero-result searches              {rate(*f['zero_result_rate'])}   searches")
    print(f"  reformulated searches             {rate(*f['reformulation_rate'])}   searches")
    print(f"  data-first recommendation taken   {rate(*f['data_first_acceptance'])}   sessions")
    ms = f["first_chart_ms"]
    if ms:
        print(f"  time to first chart with own data median {statistics.median(ms) / 1000:.1f}s "
              f"(n={len(ms)})")
    else:
        print("  time to first chart with own data —  (no first renders recorded)")
    if f["zero_result_understood"]:
        print("\n  zero-result searches, by what search understood (never the words typed):")
        for k, n in f["zero_result_understood"].most_common(10):
            print(f"    {n:4d}  {k}")
    print("\n  events:", ", ".join(f"{k} {v}" for k, v in sorted(f["events"].items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
