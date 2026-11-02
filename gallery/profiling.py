#!/usr/bin/env python3
"""
What a pasted table is, before anyone decides what to draw with it.

Column count says almost nothing. "Month, Product category, Revenue" and "Name,
Email, Phone" are both three columns. What matters is what each column MEANS --
a date, a handful of groups, a measure, an identifier -- how many distinct values
it has, and how the columns relate: one row per month per category, or one row
per month with a column per category. This module answers those questions and
nothing else; recommend.py decides what they imply for each template.

Every judgement here is a heuristic and is reported with the evidence for it, so
the page can say "Month looks like dates (monthly, Jan 2023 – Dec 2024)" rather
than asserting a type.

Nothing here keeps, logs or sends the values. The profile carries counts, kinds
and at most three example values per column for the person's own screen.
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

import tabular

STATE_CODES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "DC", "FL", "GA", "HI", "ID", "IL", "IN",
    "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH",
    "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT",
    "VT", "VA", "WA", "WV", "WI", "WY", "PR",
}
STATE_NAMES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR",
    "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
    "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA",
    "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
    "puerto rico": "PR",
}
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_MONTH = re.compile(r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?$", re.I)
_QUARTER = re.compile(r"^(q[1-4]\s*[-/ ]?\s*\d{2,4}|\d{4}\s*[-/ ]?\s*q[1-4])$", re.I)
_TIME_NAME = re.compile(r"\b(date|day|week|month|year|yr|quarter|qtr|period|time|"
                        r"fiscal|fy|season)\b", re.I)
_ID_NAME = re.compile(r"(^|[\s_])(id|uuid|key|code|zip|zipcode|fips|phone|email|sku)($|[\s_])",
                      re.I)
_SHARE_NAME = re.compile(r"(%|percent|pct|share|rate|proportion|ratio)", re.I)

# Cardinality, in what it means for a chart: two values split a bar; up to seven
# can each have their own colour; up to twenty fit as bars; beyond that a column
# of categories is a list to filter or rank, not a legend.
def cardinality(n: int) -> str:
    if n <= 1:
        return "constant"
    if n == 2:
        return "binary"
    if n <= 7:
        return "low"
    if n <= 20:
        return "medium"
    return "high"


def _words(name: str) -> str:
    return re.sub(r"[_\-]+", " ", str(name))


def _granularity(dates: pd.Series) -> str | None:
    u = pd.Series(sorted(dates.dropna().unique()))
    if len(u) < 3:
        return None
    days = u.diff().dropna().dt.days
    if not len(days):
        return None
    med = float(days.median())
    for label, lo, hi in (("daily", 0.5, 1.5), ("weekly", 6, 8), ("monthly", 27, 32),
                          ("quarterly", 85, 95), ("yearly", 360, 370)):
        if lo <= med <= hi:
            return label
    return "irregular"


def _column(name: str, raw: pd.Series, s: pd.Series, position: int, n_rows: int) -> dict:
    kind = tabular.kind_of(s)
    present = s.dropna()
    nunique = int(present.nunique())
    words = _words(name)
    col = {
        "name": str(name), "position": position, "kind": kind,
        "missing": int(s.isna().sum()), "unique": nunique,
        "cardinality": cardinality(nunique),
        "examples": [str(v) for v in present.astype(str).unique()[:3]],
        "semantic": None, "role": None, "evidence": None,
    }

    if kind == tabular.BOOL:
        col.update(semantic="boolean", role="dimension", evidence="true / false values")
        return col

    if kind == tabular.TEMPORAL:
        g = _granularity(s)
        lo, hi = present.min(), present.max()
        col.update(semantic="date", role="dimension", granularity=g,
                   span=[str(pd.Timestamp(lo).date()), str(pd.Timestamp(hi).date())],
                   evidence=f"dates{f', {g}' if g else ''}, "
                            f"{pd.Timestamp(lo):%b %Y} – {pd.Timestamp(hi):%b %Y}")
        return col

    if kind == tabular.NUMERIC:
        v = present.astype(float)
        integer = bool(len(v)) and bool((v == v.round()).all())
        yearish = integer and len(v) and v.between(1800, 2100).all()
        col["stats"] = {"min": float(v.min()) if len(v) else None,
                        "max": float(v.max()) if len(v) else None,
                        "negatives": bool((v < 0).any()), "integer": integer}
        if yearish and (_TIME_NAME.search(words) or (nunique >= 3 and nunique == len(v.unique())
                                                     and nunique <= 250 and
                                                     re.search(r"year|yr|fy|season", words, re.I))):
            col.update(semantic="year", role="dimension", granularity="yearly",
                       span=[str(int(v.min())), str(int(v.max()))],
                       evidence=f"years, {int(v.min())} – {int(v.max())}")
        elif yearish and nunique >= 3 and nunique <= 250 and not _SHARE_NAME.search(words):
            # Integers that all look like years, in a column not named for a
            # measure. Probably years; said with less confidence.
            col.update(semantic="year", role="dimension", granularity="yearly",
                       span=[str(int(v.min())), str(int(v.max()))],
                       evidence=f"whole numbers {int(v.min())} – {int(v.max())}, "
                                f"which look like years")
        elif _ID_NAME.search(words) and nunique == n_rows:
            col.update(semantic="identifier", role="ignore",
                       evidence="a different value in every row, named like an id")
        else:
            share = bool(_SHARE_NAME.search(words)) or (len(v) and v.between(0, 100).all()
                                                        and not integer)
            col.update(semantic="measure", role="measure", share_like=bool(share),
                       evidence="numbers" + (" that may be shares or rates" if share else ""))
        return col

    # Text: what kind of text?
    text = present.astype(str).str.strip()
    upper = text.str.upper()
    if len(text) and (upper.isin(STATE_CODES).mean() >= 0.9 or
                      text.str.lower().isin(STATE_NAMES).mean() >= 0.9):
        codes = upper.isin(STATE_CODES).mean() >= 0.9
        col.update(semantic="state", role="dimension", state_format="code" if codes else "name",
                   evidence=f"U.S. state {'codes' if codes else 'names'}")
        return col
    if len(text) and (text.str.match(_MONTH).mean() >= 0.9 or text.str.match(_QUARTER).mean() >= 0.9):
        q = text.str.match(_QUARTER).mean() >= 0.9
        col.update(semantic="period", role="dimension",
                   granularity="quarterly" if q else "monthly",
                   evidence=f"{'quarter' if q else 'month'} names")
        return col
    avg_len = float(text.str.len().mean()) if len(text) else 0.0
    if nunique == n_rows and n_rows > 20 and (_ID_NAME.search(words) or avg_len > 40):
        col.update(semantic="identifier" if _ID_NAME.search(words) else "text",
                   role="ignore",
                   evidence="a different value in every row" +
                            (", named like an id" if _ID_NAME.search(words) else ", long text"))
        return col
    if avg_len > 60:
        col.update(semantic="text", role="ignore", evidence="long free text")
        return col
    col.update(semantic="category", role="dimension",
               evidence=f"{nunique} distinct value{'s' if nunique != 1 else ''}")
    return col


def profile(df: pd.DataFrame) -> dict:
    """
    Columns, what each one is, and what the table as a whole could show.

    `df` is already typed by tabular.coerce (the same typing the workspace uses),
    so a column reads the same here as it will when it is drawn.
    """
    n = int(len(df))
    cols = [_column(c, df[c], df[c], i + 1, n) for i, c in enumerate(df.columns)]
    time = [c for c in cols if c["semantic"] in ("date", "year", "period")]
    cats = [c for c in cols if c["semantic"] in ("category", "boolean")]
    states = [c for c in cols if c["semantic"] == "state"]
    measures = [c for c in cols if c["role"] == "measure"]

    out = {
        "rows": n, "columns": cols,
        "dimensions": [c["name"] for c in cols if c["role"] == "dimension"],
        "measures": [c["name"] for c in measures],
        "ignored": [c["name"] for c in cols if c["role"] == "ignore"],
        "time": [c["name"] for c in time],
        "categories": [c["name"] for c in cats],
        "states": [c["name"] for c in states],
        "layout": None, "facts": [], "goals": [],
    }
    facts = out["facts"]

    # One row per key? If not, a chart of it has to add rows up first.
    key = [c["name"] for c in (time[:1] + cats[:1] + states[:1])]
    if key and n:
        dup = int(df.duplicated(subset=key).sum())
        out["duplicate_keys"] = dup
        if dup:
            facts.append(f"{dup} row{'s' if dup != 1 else ''} repeat the same "
                         f"{' + '.join(key)} — those would need adding up.")

    # Long (a column naming the series) or wide (a column per series)?
    if time and len(measures) >= 2 and not cats:
        out["layout"] = "wide"
        facts.append(f"{len(measures)} number columns over {time[0]['name']}: they could be "
                     f"separate measures, or one measure for {len(measures)} different series.")
    elif (time or states) and cats and measures:
        out["layout"] = "long"

    # Parts of a whole: values that add to ~100 per row or per group.
    if len(measures) >= 2:
        s = df[[m["name"] for m in measures]].sum(axis=1)
        if len(s) and np.allclose(s.dropna(), 100, atol=1.5):
            out["shares_across_columns"] = True
            facts.append(f"The number columns add up to 100 in every row — shares of a whole.")
    if measures and cats:
        group = (time[:1] or cats[1:2] or states[:1])
        if group:
            g = df.groupby(group[0]["name"])[measures[0]["name"]].sum()
            if len(g) and np.allclose(g, 100, atol=1.5):
                out["shares_within_groups"] = True
                facts.append(f"{measures[0]['name']} adds up to 100 within each "
                             f"{group[0]['name']} — shares of a whole.")
    if any((m.get("stats") or {}).get("negatives") for m in measures):
        out["has_negatives"] = True
        facts.append("Some values are negative, so the chart needs a zero line.")

    out["goals"] = _goals(out, time, cats, states, measures)
    return out


def _goals(p: dict, time, cats, states, measures) -> list[dict]:
    """
    What this table could be used to show, strongest first, with the reason.

    Built from what the columns MEAN together -- a date and a measure is a trend;
    a date, a handful of groups and a measure is a comparison of trends -- not
    from how many columns there are.
    """
    goals = []

    def add(intent, strength, why):
        goals.append({"intent": intent, "strength": strength, "why": why})

    m = measures[0]["name"] if measures else None
    if time and measures:
        t = time[0]
        if cats and cats[0]["cardinality"] in ("binary", "low", "medium"):
            add("change", 1.0, f"{m} changes over {t['name']} for each {cats[0]['name']}")
            add("comparison", 0.85, f"compare how {cats[0]['unique']} {cats[0]['name']} "
                                    f"values moved over the same period")
            if not p.get("has_negatives"):
                add("part_to_whole", 0.7 if not p.get("shares_within_groups") else 0.95,
                    f"each {cats[0]['name']}'s contribution to the total over time")
        elif p["layout"] == "wide":
            names = ", ".join(x["name"] for x in measures[:3]) + ("…" if len(measures) > 3 else "")
            add("change", 1.0, f"{names} over {t['name']}")
            add("comparison", 0.8, f"compare how {', '.join(x['name'] for x in measures[:3])} moved")
        else:
            add("change", 1.0, f"{m} over {t['name']}"
                               + (f" ({t.get('granularity')})" if t.get("granularity") else ""))
            add("before_after", 0.5, f"where {m} stands now against where it started")
    if states and measures:
        add("geographic", 1.0, f"{m} across U.S. states")
        add("comparison", 0.7, f"compare {m} across {states[0]['unique']} states")
        if states[0]["unique"] >= 4:
            add("ranking", 0.65, f"rank the states by {m}")
    if states and cats and not measures:
        add("geographic", 0.95, f"which states are in each {cats[0]['name']}")
    if cats and measures and not time:
        c = cats[0]
        if len(cats) >= 2:
            add("part_to_whole", 0.9 if p.get("shares_within_groups") else 0.75,
                f"how each {cats[0]['name']} splits by {cats[1]['name']}")
            add("comparison", 0.8, f"compare {m} across {cats[0]['name']} and {cats[1]['name']}")
        else:
            add("comparison", 0.9, f"compare {m} across {c['unique']} {c['name']} values")
            if c["unique"] >= 4:
                add("ranking", 0.85 if c["cardinality"] != "high" else 0.95,
                    f"rank {c['name']} by {m}")
        if p.get("has_negatives"):
            add("deviation", 0.95, f"which {c['name']} values are above or below zero")
        if p.get("shares_across_columns"):
            add("part_to_whole", 0.9, f"how each {c['name']} splits between "
                                      f"{' and '.join(x['name'] for x in measures[:2])}")
    if len(measures) >= 2 and not time and not cats:
        add("relationship", 0.9, f"whether {measures[0]['name']} and {measures[1]['name']} "
                                 f"move together")
    if len(measures) == 1 and not (time or cats or states):
        add("distribution", 0.9, f"how {m} is spread")
    if len(measures) >= 2 and (cats or states) and not time:
        add("relationship", 0.5, f"whether {measures[0]['name']} and {measures[1]['name']} "
                                 f"move together")
    best = {}
    for g in goals:
        if g["intent"] not in best or best[g["intent"]]["strength"] < g["strength"]:
            best[g["intent"]] = g
    return sorted(best.values(), key=lambda g: -g["strength"])
