#!/usr/bin/env python3
"""
Start with data: which templates can draw this table, how, and why they suit it.

Three steps, and the order matters:

1. FIT (static). Each template's columns are its verified roles -- the demo
   dataset the render is checked against. Each of the person's columns is scored
   for each role by what it MEANS (profiling.py): a date for a date role, a
   handful of groups for a series role, a measure for a number. A template with a
   role nothing can fill is not a fit, and says which role.

2. PREPARE. The chosen columns are put in the order the template reads them
   (binding is by position), and any change the data needs is made and NAMED:
   years read as dates, a column per series turned into a series column, rows
   that share a key added up. Nothing is changed silently.

3. VERIFY. The prepared table is drawn with the template, exactly as the
   workspace would draw it. Only a template that drew, with no blocking finding,
   is called ready. A static fit that fails to draw is shown as an alternative
   with the reason -- never as a recommendation.

Ranking then goes through search.search(mode="data"), the same service as every
other way into the library: suitability is how well the table's likely goals
(profiling) match what the template is for (its intents), plus how well it fits.
"""
from __future__ import annotations

import itertools
import json
import re

import pandas as pd

import catalog
import chartgen
import profiling
import search
import search_index
import tabular
import taxonomy

MAX_VERIFY = 17
FIGURE_ROWS = 2000          # above this, a recommendation shows the preview, not the person's chart

READY, CHANGED, CHECK, FAILED, UNFIT = "ready", "changed", "check", "failed", "unfit"
STATUS = {
    READY: "Ready with your data",
    CHANGED: "Ready after a small change",
    CHECK: "Check which columns it uses",
    FAILED: "Didn’t draw with your data",
    UNFIT: "Not a fit for this data",
}

# What the person would see, in their own column names. Keyed like the guidance:
# story template name, or chartid for a basic shape.
SEE = {
    "line_headline":   "A line of {measure} over {time}, with where it stands now and its change "
                       "over the past year in the headline.",
    "split_axis":      "One line per {series} ({series_n}), each indexed to 100 at the first "
                       "shared {time}, so their growth compares directly.",
    "small_multiples": "{series_n} small charts, one per {series}, each showing {measure} over "
                       "{time}.",
    "stacked_area":    "{measure} over {time}, stacked by {series} as shares of 100.",
    "stacked_bar":     "One bar per {category} ({category_n}), divided into {part} ({part_n} "
                       "parts) by {measure}.",
    "bar_values":      "One bar per {category} ({category_n}), largest first, with {measure} "
                       "printed on each.",
    "choropleth_scale": "U.S. states shaded from low to high {measure}.",
    "CHT-77B304":      "One bar per {category} ({category_n}) in your order, sized by {measure}, "
                       "with the ends called out.",
    "CHT-BC77C6":      "One bar per {category} ({category_n}) rising above or falling below "
                       "zero by {measure}.",
    "CHT-26F750":      "One bar per {category}, split between {measure} and {measure2}.",
    "CHT-3389CA":      "{measure} along {position}, against reference lines above and below.",
    "CHT-ABA629":      "One bar per {category} reaching left or right of neutral by {measure}.",
    "CHT-2AAEE9":      "U.S. states coloured by {category}.",
}


# --------------------------------------------------------------------------- #
# slots: the template's roles, typed for matching
# --------------------------------------------------------------------------- #
_STATE_ROLE = re.compile(r"(^|_)state(_code)?$")


def slots(doc: dict) -> list[dict]:
    """
    Required roles first, in order; optional trailing roles are left empty.

    Optional roles are always trailing (the demo puts them last), so leaving
    them out never shifts a required column into the wrong position.
    """
    shape = (doc.get("shape") or {}).get("key") or ""
    g = doc.get("guidance") or {}
    out, text_seen = [], 0
    for r in doc["roles"]:
        if r["optional"]:
            continue
        name, kind, pos = r["role"].lower(), r["kind"], r["position"]
        if kind == "date" or (kind == "number" and pos == 1 and shape.startswith("time")):
            t = "time"
        elif kind == "number" and pos == 1 and shape == "position_value":
            t = "position"
        elif kind == "number":
            t = "measure"
        elif _STATE_ROLE.search(name):
            t = "state"
        else:
            t = "category"
        slot = {"role": r["role"], "label": r["label"], "kind": kind, "type": t,
                "position": pos, "range": None, "range_of": None}
        if t == "category":
            text_seen += 1
            for key in (["parts"] if text_seen == 2 else []) + \
                       (["series", "panels"] if shape.startswith("time") else []) + \
                       ["groups" if shape.startswith("state") else "categories"]:
                if g.get(key):
                    slot["range"], slot["range_of"] = g[key], key
                    break
        out.append(slot)
    return out


def _range_fit(n: int, rng) -> tuple[float, str | None]:
    if not rng:
        return 1.0, None
    lo, hi = rng
    if lo <= n <= hi:
        return 1.0, None
    if n < lo:
        return 0.3, f"has {n} value{'s' if n != 1 else ''}; this chart needs at least {lo}"
    r = n / hi
    note = f"has {n} values; this chart was designed for up to {hi}"
    return (0.7 if r <= 1.5 else 0.4 if r <= 3 else 0.15), note


def _fit(col: dict, slot: dict) -> tuple[float, str | None, str | None]:
    """(fit, change needed or None, guidance note or None) for one column in one slot."""
    sem, t = col["semantic"], slot["type"]
    if col["missing"] == col.get("_n", 0) and col.get("_n"):
        return 0.0, None, None
    if t == "time":
        if sem == "date":
            return 1.0, None, None
        if sem == "year":
            return (1.0, None, None) if slot["kind"] == "number" else \
                   (0.95, "years", None)
        return 0.0, None, None
    if t == "position":
        return {"year": 0.9, "measure": 0.6}.get(sem, 0.0), None, None
    if t == "measure":
        return {"measure": 1.0}.get(sem, 0.0), None, None
    if t == "state":
        if sem == "state":
            return (1.0, None, None) if col.get("state_format") == "code" else \
                   (0.95, "state_names", None)
        return 0.0, None, None
    # category
    base = {"category": 1.0, "boolean": 0.7, "state": 0.6, "period": 0.6, "year": 0.45}.get(sem, 0.0)
    if not base:
        return 0.0, None, None
    rf, note = _range_fit(col["unique"], slot["range"])
    change = "year_as_text" if sem == "year" else None
    return base * rf, change, note


# --------------------------------------------------------------------------- #
# assignment
# --------------------------------------------------------------------------- #
def assign(p: dict, doc: dict, mapping: dict | None = None) -> dict:
    """
    The best way to fill this template's roles from these columns.

    Returns {ok, slots:[...], fit, reshape, ambiguous, reason}. `mapping`
    ({role: column name}) is the person overriding a choice; it is honoured even
    when it fits badly, and the fit says so.
    """
    sl = slots(doc)
    cols = [{**c, "_n": p["rows"]} for c in p["columns"]]
    by_name = {c["name"]: c for c in cols}
    roles = {s["role"]: s for s in sl}
    # From the page: role -> column name, strings only, for roles that exist.
    mapping = {k: v for k, v in (mapping or {}).items()
               if isinstance(k, str) and isinstance(v, str) and k in roles}

    # A column per series, where the template wants a series column: reshape.
    # A choice the person made in the column pickers keeps it, unless they put
    # one of their own number columns in the measure role -- that is them
    # saying "draw this one", not "draw them all as series".
    reshape = None
    needs_series = [s for s in sl if s["type"] == "category"]
    has_cat = any(_fit(c, s)[0] >= 0.5 for s in needs_series for c in cols
                  if c["semantic"] in ("category", "boolean", "period"))
    measures = [c for c in cols if c["semantic"] == "measure"]
    picked_measure = any(roles[k]["type"] == "measure" and v in by_name
                         and by_name[v]["semantic"] == "measure" for k, v in mapping.items())
    if (needs_series and not has_cat and len(measures) >= 2 and not picked_measure
            and sum(1 for s in sl if s["type"] == "measure") == 1):
        series, value = _fresh_name("Series", by_name), _fresh_name("Value", by_name)
        reshape = {"series": series, "value": value, "from": [m["name"] for m in measures]}
        keep = [c for c in cols if c["semantic"] != "measure"]
        cols = keep + [
            {"name": series, "semantic": "category", "unique": len(measures),
             "cardinality": profiling.cardinality(len(measures)), "missing": 0,
             "_n": p["rows"] * len(measures), "synthetic": True},
            {"name": value, "semantic": "measure", "unique": 0, "missing": 0,
             "_n": p["rows"] * len(measures), "synthetic": True}]
        by_name = {c["name"]: c for c in cols}
    mapping = {k: v for k, v in mapping.items() if v in by_name}

    options = []
    for s in sl:
        if s["role"] in mapping:
            c = by_name[mapping[s["role"]]]
            f, ch, note = _fit(c, s)
            options.append([(max(f, 0.05), c["name"], ch, note)])
            continue
        cands = sorted(((f, c["name"], ch, note) for c in cols
                        for f, ch, note in [_fit(c, s)] if f > 0),
                       key=lambda x: (-x[0], by_name[x[1]].get("position", 99)))
        if not cands:
            return {"ok": False, "slots": sl, "fit": 0.0, "reshape": None,
                    "reason": _missing_reason(s)}
        options.append(cands[:4])

    best, second = None, None
    for combo in itertools.product(*options):
        names = [c[1] for c in combo]
        if len(set(names)) != len(names):
            continue
        score = sum(c[0] for c in combo) / len(combo)
        # Prefer the person's own column order when two assignments fit equally:
        # they probably put the date first because it is the date.
        order_bonus = 0.001 * sum(1 for a, b in zip(names, names[1:])
                                  if by_name[a].get("position", 0) < by_name[b].get("position", 0))
        if best is None or score + order_bonus > best[0]:
            second, best = best, (score + order_bonus, combo)
        elif second is None or score + order_bonus > second[0]:
            second = (score + order_bonus, combo)
    if best is None:
        return {"ok": False, "slots": sl, "fit": 0.0, "reshape": None,
                "reason": "There aren’t enough different columns to fill every role."}

    filled = []
    for s, (f, name, ch, note) in zip(sl, best[1]):
        alts = [c[1] for c in options[sl.index(s)] if c[1] != name] if s["role"] not in mapping else []
        filled.append({**s, "column": name, "fit": round(f, 3), "change": ch, "note": note,
                       "alternatives": [a for a in _all_alternatives(cols, s) +
                                        # Reshaped, the measure role can still be
                                        # one of their own columns instead.
                                        ([c["name"] for c in measures]
                                         if reshape and s["type"] == "measure" else [])
                                        if a != name],
                       "chosen_by": "you" if s["role"] in mapping else "auto"})
    ambiguous = []
    if second and abs(best[0] - second[0]) < 0.02:
        for s, a, b in zip(sl, best[1], second[1]):
            if a[1] != b[1] and s["role"] not in mapping:
                ambiguous.append({"role": s["role"], "label": s["label"],
                                  "chosen": a[1], "other": b[1]})
    return {"ok": True, "slots": filled, "fit": round(best[0], 3), "reshape": reshape,
            "ambiguous": ambiguous, "reason": None}


def _fresh_name(want: str, taken: dict) -> str:
    """A name for a column the reshape makes, never one the person already has."""
    name, n = want, 2
    while name in taken:
        name, n = f"{want} {n}", n + 1
    return name


def _all_alternatives(cols: list[dict], s: dict) -> list[str]:
    return [c["name"] for c in cols if _fit(c, s)[0] > 0]


def _missing_reason(s: dict) -> str:
    return {
        "time": "It needs a column of dates or years.",
        "position": "It needs an ordered number column to run along the bottom.",
        "measure": "It needs a column of numbers.",
        "state": "It needs a column of U.S. state codes or names.",
        "category": "It needs a column of groups or categories"
                    + (f" ({s['range'][0]}–{s['range'][1]} of them)" if s.get("range") else "")
                    + ".",
    }[s["type"]]


# --------------------------------------------------------------------------- #
# preparing the table
# --------------------------------------------------------------------------- #
def prepare(df: pd.DataFrame, p: dict, a: dict) -> tuple[pd.DataFrame, list[dict]]:
    """The person's table, rearranged for this template, and every change made."""
    steps = []
    work = df.copy()
    if a.get("reshape"):
        r = a["reshape"]
        ids = [c for c in work.columns if c not in r["from"]]
        work = work.melt(id_vars=ids, value_vars=r["from"], var_name=r["series"],
                         value_name=r["value"])
        steps.append({"kind": "reshape",
                      "text": f"Turned {len(r['from'])} number columns "
                              f"({', '.join(r['from'][:4])}{'…' if len(r['from']) > 4 else ''}) "
                              f"into one series column, one row per series.",
                      "confirm": True})

    out = pd.DataFrame()
    for s in a["slots"]:
        col = work[s["column"]]
        if s.get("change") == "years":
            col = pd.to_datetime(col.astype("Int64").astype(str) + "-01-01", errors="coerce")
            steps.append({"kind": "convert", "text": f"Read {s['column']} as dates "
                                                     f"(1 January of each year).",
                          "confirm": False})
        elif s.get("change") == "state_names":
            col = col.astype(str).str.strip().str.lower().map(profiling.STATE_NAMES)
            steps.append({"kind": "convert",
                          "text": f"Converted state names in {s['column']} to two-letter codes.",
                          "confirm": False})
        elif s.get("change") == "year_as_text":
            col = col.astype("Int64").astype(str)
            steps.append({"kind": "convert",
                          "text": f"Treats each year in {s['column']} as its own group.",
                          "confirm": False})
        out[s["role"]] = col.values

    # Rows that share a key cannot each be one mark: add them up, and say so.
    keys = [s["role"] for s in a["slots"] if s["type"] != "measure"]
    meas = [s["role"] for s in a["slots"] if s["type"] == "measure"]
    if keys and meas and out.duplicated(subset=keys).any():
        n_before = len(out)
        rate = any((next((c for c in p["columns"] if c["name"] == s["column"]), {}) or {})
                   .get("share_like") for s in a["slots"] if s["type"] == "measure")
        how = "mean" if rate else "sum"
        out = out.groupby(keys, sort=False, as_index=False)[meas].agg(how)
        key_names = " + ".join(s["column"] for s in a["slots"] if s["type"] != "measure")
        steps.append({"kind": "aggregate",
                      "text": f"{'Averaged' if how == 'mean' else 'Added up'} {n_before - len(out)} "
                              f"rows that share the same {key_names}.",
                      "confirm": True})

    order = [s["column"] for s in a["slots"]]
    natural = [c["name"] for c in p["columns"] if c["name"] in order]
    if not a.get("reshape") and order != natural[:len(order)]:
        steps.append({"kind": "reorder",
                      "text": "Put your columns in the order this chart reads them.",
                      "confirm": False})
    unused = [c["name"] for c in p["columns"]
              if c["name"] not in order and not (a.get("reshape") and c["name"] in a["reshape"]["from"])]
    if unused:
        steps.append({"kind": "unused",
                      "text": f"Not used by this chart: {', '.join(unused)}.", "confirm": False})
    # Under the person's names, not the template's: the workspace shows them.
    out.columns = [s["column"] for s in a["slots"]]
    return out, steps


def captions_for(a: dict) -> dict:
    """
    Neutral words for the person's data, from their own column names.

    A story's headline belongs to the story's data. Drawn over someone else's
    table, "NYC 311 requests per day" is simply false -- so a chart made from
    their data opens with a title that only says what is in it, ready to rewrite.
    """
    measures = [s["column"] for s in a["slots"] if s["type"] == "measure"]
    dims = [s["column"] for s in a["slots"] if s["type"] in ("category", "state")]
    time = [s["column"] for s in a["slots"] if s["type"] in ("time", "position")]
    m = measures[0] if measures else (dims[0] if dims else "Your data")
    if time and dims:
        title = f"{m} by {dims[0]} over {time[0]}"
    elif time:
        title = f"{m} over {time[0]}"
    elif dims and dims[0] != m:
        title = f"{m} by {dims[0]}"
    else:
        title = m
    return {"title": title[0].upper() + title[1:], "subtitle": "", "source": "", "units": ""}


def verify(chartid: str, prepared: pd.DataFrame, figure: bool = False,
           captions: dict | None = None) -> dict:
    """Draw it. The only test of compatibility that cannot be wrong about the template."""
    src = search.template_source(chartid)
    grid = tabular.to_grid(prepared)
    try:
        df, binding = chartgen.bind(chartid, grid["columns"], grid["rows"], src)
        notes = chartgen.check_against_demo(chartid, df, src, binding)
        blocking = chartgen.blocking_notes(notes)
        st = chartgen.state(chartid, src, df, captions=captions) if not blocking else \
            {"ok": False, "problems": [n["message"] for n in blocking]}
    except Exception as exc:                       # a template can raise anything
        return {"ok": False, "problems": [f"{type(exc).__name__}: {exc}"]}
    out = {"ok": bool(st.get("ok")), "problems": st.get("problems") or [],
           "warnings": [n["message"] for n in notes if n["level"] == "warning"]}
    if figure and st.get("ok"):
        out["figure"] = st["figure"]
    return out


# --------------------------------------------------------------------------- #
# the whole flow
# --------------------------------------------------------------------------- #
def _goal_score(p: dict, doc: dict) -> tuple[float, dict | None]:
    """
    How well what the table can show matches what the template is for.

    Every goal counts, weighted by how strongly the data suggests it, so a
    template serving the top two goals outranks one serving only the first. The
    reason given is the goal closest to the template's OWN purpose -- a stacked
    area is about contribution to a total, even when "change over time" is the
    table's strongest goal.
    """
    have = {t["key"]: t["confidence"] for t in doc["intents"]}
    goals = p["goals"][:4]
    if not goals:
        return 0.0, None
    total = sum(g["strength"] for g in goals)
    score = sum(g["strength"] * have.get(g["intent"], 0.0) for g in goals) / total
    # Blend with the single best match so one perfect purpose is not diluted away.
    best = max(g["strength"] * have.get(g["intent"], 0.0) for g in goals)
    family = (doc.get("families") or [None])[0]
    own = (taxonomy.FAMILIES.get(family) or {}).get("intents") or []
    why = next((g for k in own for g in goals if g["intent"] == k and have.get(k)), None) or \
        max(goals, key=lambda g: g["strength"] * have.get(g["intent"], 0.0))
    if not have.get(why["intent"]):
        why = None
    return 0.5 * score + 0.5 * best, why


def _see(doc: dict, a: dict, p: dict) -> str:
    key = search_index.guidance_key(doc["id"])
    pattern = SEE.get(key) or doc.get("description") or ""
    byname = {c["name"]: c for c in p["columns"]}
    vals, measures, cats = {}, [], []
    for s in a["slots"]:
        n = (byname.get(s["column"]) or {}).get("unique")
        if a.get("reshape") and s["column"] == a["reshape"]["series"]:
            n = len(a["reshape"]["from"])
        if s["type"] == "measure":
            measures.append(s["column"])
        elif s["type"] == "time":
            vals["time"] = s["column"]
        elif s["type"] == "position":
            vals["position"] = s["column"]
        elif s["type"] in ("category", "state"):
            cats.append((s["column"], n))
    vals["measure"] = measures[0] if measures else "the values"
    vals["measure2"] = measures[1] if len(measures) > 1 else ""
    if cats:
        vals["category"], vals["category_n"] = cats[0][0], cats[0][1]
        vals["series"], vals["series_n"] = cats[0][0], cats[0][1]
    if len(cats) > 1:
        vals["part"], vals["part_n"] = cats[1][0], cats[1][1]
    try:
        return pattern.format(**vals)
    except (KeyError, IndexError):
        return doc.get("description") or ""


def recommend(df: pd.DataFrame, q: str = "", *, figures: int = 3) -> dict:
    """
    Profile the table, fit and draw every template, and rank what drew.

    Returns the profile, ranked recommendations (each verified), templates that
    fit on paper but did not draw, and templates that are not a fit -- each with
    the reason in the person's terms.
    """
    p = profiling.profile(df)
    ix = search._ix()
    fits, unfit = {}, []
    for doc in ix.docs:
        if doc["readiness"]["key"] != "ready" or not doc["roles"]:
            continue
        a = assign(p, doc)
        if not a["ok"]:
            unfit.append({**search.card(doc), "status": UNFIT, "status_label": STATUS[UNFIT],
                          "reason": a["reason"]})
            continue
        fits[doc["id"]] = a

    compat, failed, details, drawn = {}, [], {}, {}
    ranked_static = sorted(fits.items(), key=lambda kv: -kv[1]["fit"])[:MAX_VERIFY]
    for cid, a in ranked_static:
        doc = ix.by_id[cid]
        prepared, steps = prepare(df, p, a)
        # Keep the figure from this render: the top few are shown with the
        # person's own data, and drawing them a second time to get it is waste.
        small = len(prepared) <= FIGURE_ROWS
        v = verify(cid, prepared, figure=small, captions=captions_for(a))
        if v.get("figure"):
            drawn[cid] = v.pop("figure")
        gscore, goal = _goal_score(p, doc)
        if not v["ok"]:
            failed.append({**search.card(doc), "status": FAILED, "status_label": STATUS[FAILED],
                           "reason": "; ".join(v["problems"][:2]) or "It did not draw.",
                           "mapping": _mapping_view(a), "steps": steps})
            continue
        confirm = [s for s in steps if s.get("confirm")]
        notes = [s["note"] for s in a["slots"] if s.get("note")]
        status = CHECK if a["ambiguous"] else CHANGED if confirm else READY
        # Suitability: does what this table can show match what the template is
        # for, and how well do its columns fill the roles?
        score = 0.55 * gscore + 0.45 * a["fit"]
        if notes:
            score *= 0.85
        compat[cid] = {"score": round(score, 4)}
        details[cid] = {
            "status": status, "status_label": STATUS[status],
            "why": goal["why"][0].upper() + goal["why"][1:] if goal else None,
            "goal": taxonomy.label("intent", goal["intent"]) if goal else None,
            "see": _see(doc, a, p),
            "steps": steps, "notes": notes + v["warnings"][:2],
            "mapping": _mapping_view(a), "ambiguous": a["ambiguous"],
            "rows": int(len(prepared)),
        }

    order = rank(compat, q)
    recs = [{**order["results"][cid], **details[cid]} for cid in order["recommendations"]]
    others = [{**search.card(ix.by_id[cid]), **details[cid]} for cid in order["others"]]
    # Live charts of the person's own data for the first few, when small enough.
    for r in recs[:figures]:
        if r["id"] in drawn:
            r["figure"] = drawn[r["id"]]
    served = search._ix().facets_all.get("intent", {})
    unserved = [{"intent": g["intent"], "label": taxonomy.label("intent", g["intent"]),
                 "why": g["why"],
                 "families": [taxonomy.label("family", f) for f, fam in taxonomy.FAMILIES.items()
                              if g["intent"] in (fam.get("intents") or [])[:1]][:3]}
                for g in p["goals"] if g["strength"] >= 0.8 and not served.get(g["intent"])]
    return {
        "profile": p,
        "unserved": unserved,
        "query": order["query"],
        # The scores the ranking used, so a new goal can re-rank what already
        # drew (rank(), via /api/rerank) without drawing anything again.
        "compat": {cid: c["score"] for cid, c in compat.items()},
        "recommendations": recs,
        "others": others,
        "failed": failed,
        "unfit": unfit,
        "weights": search.MODES["data"],
    }


def rank(compat: dict, q: str = "") -> dict:
    """
    Order templates that drew, for a stated goal or none.

    The data-first ranking is search.search in data mode -- the same service as
    every other way in. Two stories on one template with the same settings would
    draw a table identically: the first is recommended, the other kept one step
    away with whatever the goal set aside.
    """
    ix = search._ix()
    compat = {cid: c if isinstance(c, dict) else {"score": c}
              for cid, c in compat.items() if cid in ix.by_id}
    ranked = search.search(q, mode="data", compat=compat, limit=len(compat) or 1)
    recs, dupes, seen = [], [], set()
    for r in ranked["results"]:
        twin = (search_index.guidance_key(r["id"]),
                json.dumps((catalog.entry(r["id"]) or {}).get("constants") or {},
                           sort_keys=True, default=str))
        if twin in seen:
            dupes.append(r["id"])
            continue
        seen.add(twin)
        recs.append(r["id"])
    shown = set(recs) | set(dupes)
    return {"recommendations": recs,
            "others": dupes + [cid for cid in compat if cid not in shown],
            "query": ranked["query"] if q else None,
            "results": {r["id"]: r for r in ranked["results"]}}


def _mapping_view(a: dict) -> list[dict]:
    return [{"role": s["role"], "label": s["label"], "column": s["column"], "type": s["type"],
             "alternatives": s.get("alternatives") or [], "chosen_by": s.get("chosen_by")}
            for s in a["slots"]]


def prepare_for(chartid: str, df: pd.DataFrame, mapping: dict | None = None) -> dict:
    """
    One template, one table: the workspace's way in when someone arrives with data.

    Same assignment and preparation as a recommendation, so the chart opened is
    the chart that was recommended.
    """
    ix = search._ix()
    doc = ix.by_id.get(chartid)
    if doc is None:
        return {"ok": False, "problem": "No such chart."}
    p = profiling.profile(df)
    a = assign(p, doc, mapping)
    if not a["ok"]:
        return {"ok": False, "problem": a["reason"], "profile_columns": p["columns"]}
    prepared, steps = prepare(df, p, a)
    grid = tabular.to_grid(prepared)
    return {"ok": True, "grid": grid, "steps": steps, "mapping": _mapping_view(a),
            "ambiguous": a["ambiguous"], "captions": captions_for(a)}
