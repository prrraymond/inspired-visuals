#!/usr/bin/env python3
"""
The search document: one normalised record per template, and where each fact in
it came from.

Every tag a template carries is one of four things, and the record says which:

    verified   proven by the template itself -- read from its demo contract (the
               columns the render is checked against) or MEASURED on the figure it
               draws: a horizontal bar trace, two or more subplots, a choropleth.
    authored   written by a person: the catalog's name, job and traits.
    inferred   derived by a rule from verified or authored evidence ("four or more
               distinct colours" -> colourful), or drafted for review. Carries its
               evidence and a confidence, and is never promoted on its own.
    unknown    nobody knows. Absent from the record rather than guessed.

Human review lives in search_review.json. A reviewed entry can add or remove a
tag; an inferred tag can never overwrite a verified one, and nothing here decides
that a template can draw someone's data -- only a render does that (recommend.py).

What is NOT used: the Notion `Asset note` and `Asset name` of the chart a template
was adapted from. Those describe that chart's SUBJECT -- COVID cases, SAT scores --
and a search for "covid" must not return a stock-ownership template because its
design was borrowed from a COVID chart. The flags (Standard, Subplot, Time Series,
Multi-color series) are unset on every row, so they are defaults, not data.

    python3 Scripts/build_search_index.py      # freeze gallery/bundle/search_index.json
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
import subprocess

import catalog
import taxonomy

HERE = pathlib.Path(__file__).parent
FROZEN = HERE / "bundle" / "search_index.json"
REVIEW = HERE / "search_review.json"
SCHEMA_VERSION = 1

VERIFIED, AUTHORED, INFERRED = "verified", "authored", "inferred"

# Design guidance: how much data a form was designed to carry. Authored, and
# labelled as guidance -- a 40-bar ranked chart still draws; it just stops being
# readable. Keyed by story template name, or chartid for the basic shapes.
GUIDANCE: dict[str, dict] = {
    "line_headline":   {"series": [1, 1]},
    "split_axis":      {"series": [2, 6]},
    "small_multiples": {"panels": [2, 12]},
    "stacked_area":    {"series": [2, 8]},
    "stacked_bar":     {"categories": [2, 20], "parts": [2, 7]},
    "bar_values":      {"categories": [2, 12]},
    "choropleth_scale": {},
    "CHT-77B304":      {"categories": [3, 25]},
    "CHT-BC77C6":      {"categories": [3, 25]},
    "CHT-26F750":      {"categories": [2, 15], "parts": [2, 2]},
    "CHT-3389CA":      {"positions": [3, 500]},
    "CHT-ABA629":      {"categories": [2, 15]},
    "CHT-2AAEE9":      {"groups": [2, 2]},
}


def guidance_key(chartid: str) -> str:
    spec = catalog.entry(chartid) or {}
    return spec.get("template") or chartid


# --------------------------------------------------------------------------- #
# measuring the figure
# --------------------------------------------------------------------------- #
_GREYS = re.compile(r"^#?([0-9a-f])\1([0-9a-f])\2([0-9a-f])\3$|^#?(..)\4\4$", re.I)


def _colours(figure: dict) -> set[str]:
    """Distinct non-grey colours the data is drawn in."""
    out = set()

    def add(c):
        if isinstance(c, str) and c.startswith("#") and len(c) in (4, 7):
            c = c.lower()
            r, g, b = (int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)) if len(c) == 7 else \
                      (int(c[1] * 2, 16), int(c[2] * 2, 16), int(c[3] * 2, 16))
            if max(r, g, b) - min(r, g, b) > 24:         # not a grey
                out.add(c)
        elif isinstance(c, str) and c.startswith("rgb"):
            nums = [float(x) for x in re.findall(r"[\d.]+", c)[:3]]
            if len(nums) == 3 and max(nums) - min(nums) > 24:
                out.add(c)
        elif isinstance(c, list):
            for x in c:
                add(x)

    for t in figure.get("data") or []:
        add((t.get("marker") or {}).get("color"))
        add((t.get("line") or {}).get("color"))
        add(t.get("fillcolor"))
        cs = t.get("colorscale")
        if isinstance(cs, list):
            for stop in cs:
                if isinstance(stop, list) and len(stop) == 2:
                    add(stop[1])
    return out


def measure(figure: dict, demo) -> dict:
    """
    What the rendered demo figure proves about the form.

    Everything here is a measurement, not an interpretation: a trace type, an
    orientation, a count. Interpretation ("minimal", "colourful") happens in
    `_styles`, which cites these numbers as its evidence.
    """
    data = figure.get("data") or []
    layout = figure.get("layout") or {}
    types = [t.get("type") or "scatter" for t in data]
    bars = [t for t in data if t.get("type") == "bar"]
    panels = {t.get("xaxis") or "x" for t in data if (t.get("type") or "scatter") in
              ("scatter", "bar")}
    anns = layout.get("annotations") or []
    on_data = [a for a in anns if not (str(a.get("xref", "x")).startswith("paper")
                                       and str(a.get("yref", "y")).startswith("paper"))]
    shapes = [s for s in layout.get("shapes") or [] if s.get("type") == "line"]
    texts = any(t.get("text") is not None or t.get("texttemplate") for t in bars) or \
        any("text" in str(t.get("mode") or "") for t in data if t.get("type") != "scattergeo")
    nums = demo.select_dtypes("number") if demo is not None else None
    return {
        "trace_types": sorted(set(types)),
        "traces": len(data),
        "bar_orientation": ("h" if any(t.get("orientation") == "h" for t in bars) else "v")
                           if bars else None,
        "stacked": layout.get("barmode") in ("stack", "relative") or
                   any(t.get("stackgroup") for t in data),
        "filled": any(t.get("fill") for t in data),
        "panels": len(panels),
        "geo": any(t in ("choropleth", "scattergeo") for t in types),
        "legend": bool(layout.get("showlegend")) and len(data) > 1,
        "data_annotations": len(on_data),
        "values_on_marks": bool(texts),
        "reference_lines": len(shapes),
        "colours": len(_colours(figure)),
        "negatives_in_demo": bool(nums is not None and len(nums.columns)
                                  and (nums < 0).any().any()),
    }


# A headline that prints the last date and the change since a window before it:
#   ...>Oct. 23, 2026</span>   <span ...>+12.3% ↑</span>
_HEAD_CHANGE = re.compile(
    r">\s*([A-Z][a-z]{2,3}\.? \d{1,2}, \d{4})\s*</span>\s*<span[^>]*>\s*"
    r"([+\-−]\d[\d,]*(?:\.\d+)?%)\s*([↑↓])")
_SINCE = {"1m": "over a month", "3m": "over three months", "6m": "over six months",
          "1y": "over a year", "5y": "over five years", "ytd": "this year",
          None: "since the first date"}


def _printed_number(s) -> float | None:
    t = str(s).strip().replace(",", "").replace("−", "-").rstrip("%")
    return float(t) if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", t) else None


def headline(figure: dict, spec: dict, template_src: str | None = None) -> dict | None:
    """
    The number a story's chart leads with, read off its rendered figure.

    A card shows it so the story's hook is legible at thumbnail size; because it
    is read from the same render as the preview, the two cannot disagree. Only
    two figures print a number that stands on its own -- a change in the
    headline, and labelled bars -- so everything else gets none rather than a
    number out of context (a split axis's end values mean nothing without
    "indexed to 100"). Sample data has no story to lead with, so only stories.
    """
    if not spec.get("story"):
        return None
    title = str(((figure.get("layout") or {}).get("title") or {}).get("text") or "")
    m = _HEAD_CHANGE.search(title)
    if m:
        date, value, arrow = m.groups()
        # The window the change is measured over, as the story runs the template.
        consts = spec.get("constants") or {}
        if "CHANGE_SINCE" in consts:
            since = consts["CHANGE_SINCE"]
        else:
            from template_iface import read_interface
            since = read_interface(template_src or "")["constants"].get("CHANGE_SINCE", "?")
        period = _SINCE.get(since)
        # The template measures from the first point when the data starts after
        # the window does. A few days late is a non-trading anniversary; any later
        # and "over a year" would be false, so say where it really starts.
        window = {"1m": {"months": 1}, "3m": {"months": 3}, "6m": {"months": 6},
                  "1y": {"years": 1}, "5y": {"years": 5}}
        xs = [x for t in figure.get("data") or [] for x in (t.get("x") or [])]
        if xs and (since in window or since == "ytd"):
            import pandas as pd
            try:
                first, last = pd.to_datetime(min(xs)), pd.to_datetime(max(xs))
            except (TypeError, ValueError):
                first = last = None
            if first is not None:
                start = (pd.Timestamp(last.year, 1, 1) if since == "ytd"
                         else last - pd.DateOffset(**window[since]))
                if first > start + pd.Timedelta(days=7):
                    period = f"since {first:%b. %-d, %Y}"
        return {"value": value.replace("−", "-"),
                "label": f"{period}, to {date}" if period else f"to {date}",
                "direction": "up" if arrow == "↑" else "down",
                "provenance": VERIFIED, "evidence": "the change printed in the chart's headline"}
    bars = [t for t in figure.get("data") or [] if t.get("type") == "bar"]
    if len(bars) == 1 and bars[0].get("orientation") != "h":
        text, x = bars[0].get("text"), bars[0].get("x")
        if isinstance(text, list) and isinstance(x, list) and len(text) == len(x) > 1:
            nums = [_printed_number(s) for s in text]
            if all(n is not None for n in nums):
                i = max(range(len(nums)), key=nums.__getitem__)
                return {"value": str(text[i]), "label": f"{x[i]}, the largest of {len(x)}",
                        "direction": None, "provenance": VERIFIED,
                        "evidence": "the largest value printed on the bars"}
    return None


# --------------------------------------------------------------------------- #
# deriving tags
# --------------------------------------------------------------------------- #
def _tag(key, provenance, evidence, confidence=1.0, review=None):
    t = {"key": key, "provenance": provenance, "evidence": evidence,
         "confidence": round(confidence, 2)}
    if review:
        t["review"] = review
    return t


def _family(m: dict, spec: dict) -> dict:
    """The normalised form, read off the figure."""
    if m["geo"]:
        return _tag("choropleth", VERIFIED, "draws a choropleth trace")
    # Two panels is a split axis -- one chart broken in two -- not small multiples.
    if m["panels"] > 2:
        return _tag("small_multiples", VERIFIED, f"draws {m['panels']} panels")
    if "bar" in m["trace_types"]:
        if m["stacked"]:
            return _tag("stacked_bar", VERIFIED, "bar traces in stacked mode")
        if m["negatives_in_demo"] and m["reference_lines"]:
            return _tag("diverging_bar", VERIFIED,
                        "bars with negative values either side of a zero line")
        # Vertical bars are what people call a column chart; its parent is bar,
        # so a search for "bar chart" still finds them.
        if m["bar_orientation"] == "v":
            return _tag("column", VERIFIED, "vertical bar trace")
        return _tag("bar", VERIFIED, f"{'horizontal' if m['bar_orientation'] == 'h' else 'vertical'}"
                                     " bar trace")
    if m["stacked"]:
        return _tag("stacked_area", VERIFIED, "line traces stacked into areas")
    if m["filled"]:
        return _tag("area", VERIFIED, "filled line trace")
    return _tag("line", VERIFIED, "line traces")


_STATE_ROLE = re.compile(r"(^|_)state(_code|_name)?$")


def _roles_shape(roles: list[dict], chartid: str) -> tuple[str, list[str]]:
    """The data shape, in the user's terms, from the verified role list."""
    req = [r for r in roles if not r["optional"]]
    kinds = [r["kind"] for r in req]
    names = " ".join(r["role"] for r in req).lower()
    is_state = [bool(_STATE_ROLE.search(r["role"].lower())) for r in req]
    needs = []
    if any(is_state):
        needs.append("state")
    if "date" in kinds or re.search(r"\b(date|month|year)\b", names.replace("_", " ")):
        needs.append("date")
    if any(k == "text" and not st for k, st in zip(kinds, is_state)):
        needs.append("category")
    if "number" in kinds:
        needs.append("number")

    temporal = "date" in needs
    texts = sum(1 for k, st in zip(kinds, is_state) if k == "text" and not st)
    numbers = kinds.count("number") - (1 if temporal and kinds[0] == "number" else 0)
    if "state" in needs:
        return ("state_value" if numbers else "state_category"), needs
    if temporal:
        return ("time_series_value" if texts else "time_value"), needs
    if texts >= 2:
        return "two_categories_value", needs
    if texts == 1 and numbers >= 2:
        return "category_two_values", needs
    if texts == 1:
        return "category_value", needs
    return "position_value", needs


def _features(m: dict, shape: str, spec: dict) -> list[dict]:
    out = []
    if shape.startswith("time"):
        out.append(_tag("time_series", VERIFIED, "its first column is a date"))
    if shape in ("time_series_value", "two_categories_value", "category_two_values") or \
            m["traces"] > 1 and not m["geo"]:
        out.append(_tag("multi_series", VERIFIED, f"draws {m['traces']} series"
                        if m["traces"] > 1 else "takes a series column"))
    if m["panels"] > 2:
        out.append(_tag("small_multiples", VERIFIED, f"{m['panels']} panels"))
    if m["bar_orientation"] == "h":
        out.append(_tag("horizontal", VERIFIED, "horizontal bars"))
    elif m["bar_orientation"] == "v":
        out.append(_tag("vertical", VERIFIED, "vertical bars"))
    if m["stacked"]:
        out.append(_tag("stacked", VERIFIED, "stacked"))
    if m["data_annotations"] or m["values_on_marks"]:
        out.append(_tag("labels_on_data", VERIFIED,
                        f"{m['data_annotations']} labels placed on the data"
                        if m["data_annotations"] else "values printed on the marks"))
    if m["reference_lines"]:
        out.append(_tag("reference_lines", VERIFIED, f"{m['reference_lines']} reference line(s)"))
    if m["geo"]:
        out.append(_tag("geographic", VERIFIED, "U.S. state map"))
    traits = " ".join(spec.get("traits") or []).lower()
    consts = spec.get("constants") or {}
    if "shares of 100" in traits or consts.get("NORMALIZE") or "add up to 100" in (spec.get("needs") or ""):
        out.append(_tag("shares", AUTHORED, "the catalog describes it as shares of 100"))
    return out


def _styles(m: dict, spec: dict, credit: dict) -> list[dict]:
    """Interpretations of how it looks, each citing the measurement behind it."""
    out = []
    if m["colours"] >= 4:
        out.append(_tag("colorful", INFERRED, f"{m['colours']} distinct colours", 0.8))
    if m["colours"] <= 2 and not m["legend"] and m["traces"] <= 2 and not m["geo"]:
        out.append(_tag("minimal", INFERRED,
                        f"{m['colours']} colour(s), no legend, {m['traces']} series", 0.7))
    if credit.get("designer"):
        confirmed = (spec.get("attribution") or {}).get("confirmed")
        out.append(_tag("editorial", INFERRED,
                        f"design adapted from {credit['designer']}"
                        f"{'' if confirmed else ' (match not yet confirmed)'}",
                        0.9 if confirmed else 0.6))
    elif spec.get("story"):
        out.append(_tag("editorial", INFERRED, "opens with a real headline and real data", 0.5))
    if m["data_annotations"] >= 2 or m["values_on_marks"]:
        out.append(_tag("annotated", INFERRED,
                        "labels on the data" if m["data_annotations"] else "values on the marks",
                        0.8))
    traits = " ".join(spec.get("traits") or []).lower()
    if re.search(r"called out|highlight|headline|latest", traits + " " + spec.get("name", "").lower()):
        out.append(_tag("highlight", INFERRED, "the catalog says it calls out a point", 0.7))
    return out


# Text cues for intents, over the authored job and traits. Kept narrow: these add
# to what the data shape already proves, they do not stand alone.
_INTENT_TEXT = {
    "ranking": r"\b(rank|largest first|climbs or falls|ordered groups)\b",
    "deviation": r"\b(gain|lost|loss|zero|below|above|neutral|one side or the other|reference level|diverges)\b",
    "part_to_whole": r"\b(divided|two-way split|shares? of 100|parts|whole)\b",
    "comparison": r"\b(compare|groups?|each group|statements)\b",
    "change": r"\b(over time|moved|past year|shape over time|starting point)\b",
    "target": r"\b(reference level|baseline|reference lines|threshold)\b",
    "before_after": r"\b(past year|from the same starting point|change over a year)\b",
}


def _intents(shape: str, family: str, m: dict, spec: dict) -> list[dict]:
    out: dict[str, dict] = {}

    def add(key, prov, ev, conf):
        if key not in out or out[key]["confidence"] < conf:
            out[key] = _tag(key, prov, ev, conf)

    # From the verified data shape: strongest, because the template cannot be
    # used for this purpose without the column that proves it.
    if shape.startswith("time"):
        add("change", INFERRED, "takes dates, so it shows change over time", 0.95)
    if shape.startswith("state"):
        add("geographic", INFERRED, "takes U.S. states", 0.95)
    if m["stacked"] and ("shares" in " ".join(spec.get("traits") or []).lower()
                         or (spec.get("constants") or {}).get("NORMALIZE")):
        add("part_to_whole", INFERRED, "stacks parts into a whole", 0.9)
    if family == "diverging_bar" or (m["negatives_in_demo"] and m["reference_lines"]):
        add("deviation", INFERRED, "values either side of a reference", 0.85)
    if shape in ("category_value", "category_two_values", "two_categories_value") or \
            family == "small_multiples":
        add("comparison", INFERRED, "one mark per group", 0.8)
    # From the family's usual purposes -- but only those the template's verified
    # columns can serve. Column charts often show change over time; one that
    # takes groups and no dates cannot.
    needs_dim = {"change": ("time", "position"), "geographic": ("state",),
                 "before_after": ("time", "position")}
    for key in (taxonomy.FAMILIES.get(family) or {}).get("intents", []):
        if key in needs_dim and not shape.startswith(needs_dim[key]):
            continue
        add(key, INFERRED, f"{taxonomy.label('family', family).lower()}s usually serve this", 0.6)
    # From the authored words.
    text = " ".join([spec.get("job") or "", " ".join(spec.get("traits") or [])]).lower()
    for key, pattern in _INTENT_TEXT.items():
        if re.search(pattern, text):
            add(key, INFERRED, "its description says so", 0.65)
    return sorted(out.values(), key=lambda t: -t["confidence"])


def _apply_review(doc: dict, review: dict) -> None:
    """
    Apply human review. `add` and `remove` per group; a reviewed tag is VERIFIED.

    Removal is honoured for inferred and authored tags only -- a reviewer cannot
    delete a fact the figure proves, because the figure would still prove it.
    """
    for group in ("intents", "styles", "features"):
        r = (review or {}).get(group) or {}
        keep = []
        for t in doc[group]:
            if t["key"] in (r.get("remove") or []) and t["provenance"] != VERIFIED:
                continue
            keep.append(t)
        have = {t["key"] for t in keep}
        for key in r.get("add") or []:
            if key in have:
                for t in keep:
                    if t["key"] == key and t["provenance"] != VERIFIED:
                        t.update(provenance=VERIFIED, review="reviewed",
                                 evidence=t["evidence"] + "; confirmed by review", confidence=1.0)
            else:
                keep.append(_tag(key, VERIFIED, "added by review", 1.0, "reviewed"))
        doc[group] = keep


def _completeness(spec: dict, credit: dict, preview_ok: bool, review: dict | None) -> dict:
    checks = {
        "name": bool(spec.get("name")),
        "description": bool(spec.get("job")),
        "data requirements": bool(spec.get("needs")),
        "preview": preview_ok,
        "designer credit": not credit.get("placeholder"),
        "human review of tags": bool(review),
    }
    missing = [k for k, v in checks.items() if not v]
    return {"score": round(1 - len(missing) / len(checks), 2), "missing": missing}


def _added_dates() -> dict[str, str]:
    """When each template entered the bundle, from git history. Real dates or none."""
    try:
        out = subprocess.run(
            ["git", "log", "--diff-filter=A", "--format=__%cI", "--name-only", "--",
             str(HERE / "bundle" / "templates")],
            capture_output=True, text=True, timeout=20, cwd=HERE).stdout
    except Exception:
        return {}
    dates, current = {}, None
    for line in out.splitlines():
        if line.startswith("__"):
            current = line[2:]
        elif line.strip().endswith(".py") and current:
            cid = pathlib.Path(line.strip()).stem
            dates[cid] = current                  # newest first, so the last seen is the add
    return dates


# --------------------------------------------------------------------------- #
# building
# --------------------------------------------------------------------------- #
def source_hash(chartids: list[str], template_of) -> str:
    """Changes whenever anything a document is derived from changes."""
    h = hashlib.sha256()
    for cid in sorted(chartids):
        h.update(cid.encode())
        h.update(json.dumps(catalog.entry(cid), sort_keys=True, default=str).encode())
        h.update((template_of(cid) or "").encode())
    h.update(pathlib.Path(taxonomy.__file__).read_bytes())
    h.update(pathlib.Path(__file__).read_bytes())
    if REVIEW.exists():
        h.update(REVIEW.read_bytes())
    return h.hexdigest()[:16]


def build_doc(chartid: str, template_src: str | None, *, preview_ok: bool,
              notion: dict | None = None, review: dict | None = None,
              added: str | None = None) -> dict:
    """One search document. Renders the template's demo once to measure it."""
    import chartgen
    from demo_data import demo_frame

    spec = catalog.entry(chartid) or {}
    credit = catalog.attribution(chartid)
    demo = demo_frame(chartid)
    readiness = {"key": "ready", "reason": None}
    measured, roles, head = None, [], None
    if template_src is None or demo is None:
        readiness = {"key": "unavailable",
                     "reason": "No template code is available." if template_src is None
                               else "No sample data, so it cannot be previewed."}
    else:
        roles = chartgen.roles(chartid, template_src)
        st = chartgen.state(chartid, template_src, demo)
        if st["ok"]:
            measured = measure(st["figure"], demo)
            head = headline(st["figure"], spec, template_src)
        else:
            readiness = {"key": "unavailable",
                         "reason": "It does not draw with its own sample data: " +
                                   "; ".join(st["problems"][:2])}

    m = measured or {"trace_types": [], "traces": 0, "bar_orientation": None, "stacked": False,
                     "filled": False, "panels": 0, "geo": False, "legend": False,
                     "data_annotations": 0, "values_on_marks": False, "reference_lines": 0,
                     "colours": 0, "negatives_in_demo": False}
    shape, needs = _roles_shape(roles, chartid) if roles else (None, [])
    family = _family(m, spec) if measured else None
    if family is None and notion and notion.get("viz_types"):
        family = _tag(_family_from_text(" ".join(notion["viz_types"])), INFERRED,
                      "from the catalog's viz type", 0.5)
    fam_key = family["key"] if family else None

    doc = {
        "id": chartid,
        "title": spec.get("name") or (notion or {}).get("title") or chartid,
        "form": spec.get("form"),
        "description": spec.get("job"),
        "traits": spec.get("traits") or [],
        "needs_text": spec.get("needs"),
        "story": bool(spec.get("story")),
        "preview": f"/preview/{chartid}.png" if preview_ok else None,
        "readiness": readiness,
        "family": family,
        "families": _families(fam_key, spec),
        "intents": _intents(shape or "", fam_key or "", m, spec) if measured else [],
        "styles": _styles(m, spec, credit) if measured else [],
        "features": _features(m, shape or "", spec) if measured else [],
        "roles": [{**r, "provenance": VERIFIED} for r in roles],
        "shape": {"key": shape, "provenance": VERIFIED} if shape else None,
        "needs": needs,
        "guidance": {**GUIDANCE.get(guidance_key(chartid), {}), "provenance": AUTHORED},
        "measured": measured,
        "headline": head,
        "designer": credit.get("designer"),
        "designer_confirmed": bool((spec.get("attribution") or {}).get("confirmed")),
        "added": added,
        "source": {
            "catalog": bool(spec),
            "template": spec.get("template"),
            "adapted_from": (spec.get("attribution") or {}).get("source_chart"),
            "notion_status": (notion or {}).get("status"),
            "notion_viz_types": (notion or {}).get("viz_types") or [],
        },
    }
    _apply_review(doc, review or {})
    doc["completeness"] = _completeness(spec, credit, preview_ok, review)
    return doc


def _families(primary: str | None, spec: dict) -> list[str]:
    """
    The measured family and its parents, then any family the authored form names.

    "Line with a headline change" draws a filled line -- measured as an area --
    and someone searching for a line chart should still find it.
    """
    out = taxonomy.family_ancestors(primary) if primary else []
    form = f" {(spec.get('form') or '').lower()} "
    for key, fam in taxonomy.FAMILIES.items():
        if key in out:
            continue
        if any(re.search(rf"\b{re.escape(a)}\b", form) for a in fam["aliases"]
               if len(a) > 3 and a not in ("map",)):
            out.extend(k for k in taxonomy.family_ancestors(key) if k not in out)
    return out


def _family_from_text(text: str) -> str:
    t = text.lower()
    for key in ("choropleth", "stacked_area", "stacked_bar", "diverging_bar", "small_multiples",
                "line", "area", "bar"):
        if key.replace("_", " ") in t or any(a in t for a in taxonomy.FAMILIES[key]["aliases"]):
            return key
    return "bar"


def build(*, chartids: list[str], template_of, preview_ok, notion_of=lambda cid: None,
          added: dict | None = None) -> dict:
    review = json.loads(REVIEW.read_text()) if REVIEW.exists() else {}
    review = {k: v for k, v in review.items() if not k.startswith("_")}
    added = added if added is not None else _added_dates()
    docs = [build_doc(cid, template_of(cid), preview_ok=preview_ok(cid),
                      notion=notion_of(cid), review=review.get(cid), added=added.get(cid))
            for cid in chartids]
    return {"schema": SCHEMA_VERSION, "source_hash": source_hash(chartids, template_of),
            "docs": docs}


def load_frozen() -> dict | None:
    if not FROZEN.exists():
        return None
    data = json.loads(FROZEN.read_text())
    return data if data.get("schema") == SCHEMA_VERSION else None
