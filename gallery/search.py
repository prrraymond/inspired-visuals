#!/usr/bin/env python3
"""
One retrieval and ranking service for every way into the library.

Browsing by look, describing what to show, and starting from a dataset all ask
the same question -- which templates, in what order, and why -- so all three call
`search()`. They differ only in the WEIGHTS the ranking gives each signal:

    score = w_lex  * lexical      words in the query found in the template's own
                                  words (title, form, job, traits), BM25-style,
                                  with stemming, prefixes and typo correction
          + w_con  * concept      chart types, visual styles and structural
                                  features the query names, matched against the
                                  template's tags (aliases resolved first:
                                  "bar graph" is "bar chart")
          + w_int  * intent       what the query asks to SHOW ("how retention has
                                  changed" -> change over time), against the
                                  intents the template serves
          + w_data * compat       data-first only: how well the person's dataset
                                  fits, as measured by recommend.py
          + w_q    * quality      real signals only: it can be used now, it has a
                                  preview, its metadata is complete. No popularity,
                                  no engagement -- there is none to measure yet.

Each component is in [0, 1]. The weights per mode are in MODES and can change
without touching the page. Hard incompatibilities are not a penalty here: a
template the data cannot fill is excluded by recommend.py before ranking, and a
template that cannot be used at all is ranked after every usable one and says so.

There is no embedding model. With a library this size, concept expansion through
the taxonomy does what embeddings would, deterministically, offline, and free.
`semantic` is the slot one would fill (see MODES) once the catalog is large and
varied enough that synonyms stop covering it.
"""
from __future__ import annotations

import copy
import functools
import math
import re
from collections import Counter

import catalog
import search_index
import taxonomy

MODES = {
    # Visual-first: what it looks like and what it is called.
    "explore":  {"lex": 0.40, "concept": 0.35, "intent": 0.10, "data": 0.00, "quality": 0.15},
    # Describe-first: what the person wants to show.
    "describe": {"lex": 0.15, "concept": 0.15, "intent": 0.55, "data": 0.00, "quality": 0.15},
    # Data-first: whether their data fits, then what it would show.
    "data":     {"lex": 0.05, "concept": 0.05, "intent": 0.25, "data": 0.55, "quality": 0.10},
}

FIELD_BOOST = {"title": 3.0, "form": 2.5, "families": 2.0, "description": 1.5, "traits": 1.5,
               "intents": 1.0, "styles": 1.0, "features": 1.0, "designer": 1.2, "needs": 0.6}
K1, B = 1.2, 0.5
SORTS = {"relevance": "Best match", "recent": "Recently added", "name": "Name (A–Z)"}
PAGE = 24


# --------------------------------------------------------------------------- #
# text
# --------------------------------------------------------------------------- #
def normalise(text: str) -> str:
    t = f" {(text or '').lower()} "
    for wrong, right in taxonomy.CORRECTIONS.items():
        t = re.sub(rf"\b{re.escape(wrong)}\b", right, t)
    for a, b in taxonomy.NORMALISE:
        t = t.replace(a, b)
    t = t.replace("-", " ").replace("/", " ")
    t = re.sub(r"[^\w%. ]+", " ", t)
    t = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", t)       # keep 2.5, drop sentence stops
    return re.sub(r"\s+", " ", t).strip()


def stem(word: str) -> str:
    """Light suffix stripping. Enough that 'stacked' finds 'stack' and 'ranking' 'rank'."""
    for suf, keep in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", ""), ("ly", "")):
        if word.endswith(suf) and len(word) - len(suf) >= 3:
            return word[: -len(suf)] + keep
    return word


def tokens(text: str) -> list[str]:
    return [w for w in normalise(text).split() if w]


def terms(text: str) -> list[str]:
    return [stem(w) for w in tokens(text) if w not in taxonomy.STOPWORDS]


def edit_distance(a: str, b: str, cap: int = 3) -> int:
    """Damerau-Levenshtein (optimal string alignment), bailing out above `cap`."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev2, prev = None, list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
            if prev2 is not None and i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        if min(cur) > cap:
            return cap + 1
        prev2, prev = prev, cur
    return prev[-1]


# --------------------------------------------------------------------------- #
# the index, loaded once
# --------------------------------------------------------------------------- #
class Index:
    def __init__(self, data: dict):
        self.docs = [d for d in data["docs"]]
        self.by_id = {d["id"]: d for d in self.docs}
        self.source_hash = data.get("source_hash")
        order = {cid: i for i, cid in enumerate(catalog.ORDER)}
        self.curated = {d["id"]: order.get(d["id"], 999) for d in self.docs}
        self.fields = {d["id"]: self._fields(d) for d in self.docs}
        self.tf = {}
        self.length = {}
        df = Counter()
        for d in self.docs:
            tf = Counter()
            for field, words in self.fields[d["id"]].items():
                for w in words:
                    tf[w] += FIELD_BOOST[field]
            self.tf[d["id"]] = tf
            self.length[d["id"]] = sum(tf.values())
            df.update(set(tf))
        n = max(1, len(self.docs))
        self.idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}
        self.avg_len = sum(self.length.values()) / n
        # Every word search could legitimately mean: the library's own, plus the
        # taxonomy's. Typos are corrected towards these and nothing else.
        vocab = set(self.idf)
        for table in (taxonomy.FAMILIES, taxonomy.STYLES, taxonomy.FEATURES):
            for v in table.values():
                for a in v["aliases"] + [v["label"]]:
                    vocab.update(tokens(a))
        for v in taxonomy.INTENTS.values():
            for k in v["keywords"] + [v["label"]]:
                vocab.update(tokens(k))
        self.vocab = {w for w in vocab if len(w) >= 3}
        self.vocab_stems = {stem(w) for w in self.vocab}
        self.facets_all = facet_counts(self.docs, {})
        self.starters = None

    @staticmethod
    def _fields(d: dict) -> dict[str, list[str]]:
        lab = taxonomy.label
        return {
            "title": terms(d["title"]),
            "form": terms(d.get("form") or ""),
            "families": terms(" ".join(lab("family", f) for f in d["families"])),
            "description": terms(d.get("description") or ""),
            "traits": terms(" ".join(d.get("traits") or [])),
            "intents": terms(" ".join(lab("intent", t["key"]) for t in d["intents"]
                                      if t["confidence"] >= 0.6)),
            "styles": terms(" ".join(lab("style", t["key"]) for t in d["styles"])),
            "features": terms(" ".join(lab("feature", t["key"]) for t in d["features"])),
            "designer": terms(" ".join([d.get("designer") or ""] +
                                       taxonomy.DESIGNERS.get(d.get("designer") or "", []))),
            "needs": terms(d.get("needs_text") or ""),
        }


@functools.lru_cache(maxsize=1)
def index() -> Index:
    """
    The frozen index when it is current; otherwise one built now.

    "Current" is checked, not assumed: a catalog edit that was not followed by a
    rebuild would otherwise serve tags for a template that has since changed.
    Building live costs one render per template, about a second.
    """
    import bundle
    frozen = search_index.load_frozen()
    chartids = [c for c in catalog.ORDER if template_source(c) is not None]
    current = search_index.source_hash(chartids, template_source)
    if frozen and frozen.get("source_hash") == current:
        return Index(frozen)
    print(f"  ! search index is stale or missing; building it live "
          f"(run Scripts/build_search_index.py to freeze it)")
    return Index(search_index.build(chartids=chartids, template_of=template_source,
                                    preview_ok=_preview_ok,
                                    notion_of=lambda c: bundle.entries().get(c)))


def template_source(chartid: str) -> str | None:
    """
    A template's code, wherever this instance keeps it.

    The bundle when there is one -- always, deployed. Locally without it, a story's
    template from the repo, else the copy the preview cache fetched from storage:
    the same places the workspace reads, so search never lists a template the
    workspace cannot open, nor misses one it can.
    """
    import bundle
    src = bundle.template(chartid)
    if src is None:
        src = catalog.story_template(chartid)
    if src is None and not bundle.available():
        import previews
        src = previews.source(chartid)
    return src


def _preview_ok(chartid: str) -> bool:
    import bundle
    if bundle.preview(chartid) is not None:
        return True
    if bundle.available():
        return False
    import previews
    return previews.path(chartid) is not None


_override: Index | None = None


def use_index(data: dict | None) -> None:
    """Search fixed documents instead of the library -- for tests. None restores it."""
    global _override
    _override = Index(data) if data is not None else None


def _ix() -> Index:
    return _override or index()


# --------------------------------------------------------------------------- #
# understanding a query
# --------------------------------------------------------------------------- #
_COUNT = re.compile(r"\b(\d{1,4})\s+(?:\w+\s+)?(categories|category|groups|bars|items|"
                    r"countries|states|series|lines|panels|charts|rows|columns|segments|parts)\b")


def _alias_hits(text: str, table: dict, words: set | None = None) -> dict[str, str]:
    """
    {key: the first alias that matched}, longest alias first, each span used once.

    Every word of every alias that matched goes into `words`, so "NYT-style
    editorial" accounts for "nyt" as well as "editorial" even though both name
    the same style.
    """
    hits, taken = {}, []
    pairs = sorted(((normalise(a), k) for k, v in table.items()
                    for a in v["aliases"] + [v["label"]]), key=lambda p: -len(p[0]))
    for alias, key in pairs:
        if not alias:
            continue
        for m in re.finditer(rf"(?<!\w){re.escape(alias)}(?!\w)", text):
            if any(m.start() < e and s < m.end() for s, e in taken):
                continue
            hits.setdefault(key, alias)
            taken.append((m.start(), m.end()))
            if words is not None:
                words.update(alias.split())
            break
    return hits


def understand(q: str) -> dict:
    """
    What a query asks for, in taxonomy terms, and what was corrected to get there.

    Returned to the page as "Understood as …", so a person can see -- and undo --
    every interpretation search made on their behalf.
    """
    ix = _ix()
    raw = (q or "").strip()
    text = normalise(raw)
    corrections = []
    for wrong, right in taxonomy.CORRECTIONS.items():
        if re.search(rf"\b{re.escape(wrong)}\b", raw.lower()):
            corrections.append({"from": wrong, "to": right})

    # Typo tolerance: a word nobody uses, close to one somebody does.
    fixed = []
    for w in text.split():
        if (len(w) < 4 or w in ix.vocab or w in taxonomy.STOPWORDS or w.isdigit()
                or stem(w) in ix.vocab or stem(w) in ix.vocab_stems
                or (w.endswith("s") and w[:-1] in ix.vocab)):          # a plural is no typo
            fixed.append(w)
            continue
        # One edit up to seven letters, two beyond: "stakced" and "chloropleth" are
        # typos; "explain" is not a typo of "plain".
        cap = 1 if len(w) <= 7 else 2
        best = min(((edit_distance(w, v, cap), v) for v in ix.vocab
                    if abs(len(v) - len(w)) <= cap), default=(cap + 1, None))
        if best[1] and best[0] <= cap:
            corrections.append({"from": w, "to": best[1]})
            fixed.append(best[1])
        else:
            fixed.append(w)
    text = " ".join(fixed)

    known: set[str] = set()
    families = _alias_hits(text, taxonomy.FAMILIES, known)
    # Styles and features are not read from a leading imperative.
    body = re.sub(taxonomy.LEADING_VERB, "", text).strip()
    styles = _alias_hits(body, taxonomy.STYLES, known)
    features = _alias_hits(body, taxonomy.FEATURES, known)
    for aliases in taxonomy.DESIGNERS.values():
        for a in aliases:
            if re.search(rf"(?<!\w){re.escape(a)}(?!\w)", text):
                known.update(a.split())
    # "map" is both a family and a feature; "small multiples" too. One concept each.
    for key in ("geographic", "small_multiples"):
        if key in features and (key == "small_multiples" and "small_multiples" in families
                                or key == "geographic" and "choropleth" in families):
            features.pop(key)
    # Bare "bar" inside "stacked bar" was consumed by the longer alias already.

    intents: dict[str, float] = {}
    evidence: dict[str, str] = {}
    for key, it in taxonomy.INTENTS.items():
        w = 0.0
        for pat in it["phrases"]:
            m = re.search(pat, text)
            if m:
                w, evidence[key] = max(w, 1.0), m.group(0)
        for kw in it["keywords"]:
            m = re.search(rf"(?<!\w){re.escape(normalise(kw))}(?!\w)", text)
            if m and w < 0.6:
                w, evidence[key] = 0.6, m.group(0)
        if w:
            intents[key] = w
    # A named family implies its purposes, weakly: "line chart" leans to change.
    for f in families:
        for key in (taxonomy.FAMILIES[f].get("intents") or []):
            intents.setdefault(key, 0.25)

    constraints = [{"n": int(m.group(1)), "of": m.group(2)} for m in _COUNT.finditer(text)]
    for c in constraints:
        known.add(c["of"])
    for key, ev in evidence.items():
        known.update(ev.split())
    leftover = [w for w in text.split() if w not in taxonomy.STOPWORDS and w not in known
                and not w.isdigit()]
    unknown = [w for w in leftover if stem(w) not in ix.idf and not
               any(v.startswith(w) for v in ix.idf if len(w) >= 3)]

    explicit_intent = any(v >= 0.6 for v in intents.values())
    mode = "describe" if explicit_intent and not (families or styles) else "explore"
    have = {f for d in ix.docs for f in d["families"]}
    return {
        "q": raw, "text": text, "mode": mode,
        "families": [{"key": k, "label": taxonomy.label("family", k), "available": k in have}
                     for k in families],
        "styles": [{"key": k, "label": taxonomy.label("style", k)} for k in styles],
        "features": [{"key": k, "label": taxonomy.label("feature", k)} for k in features],
        "intents": [{"key": k, "label": taxonomy.label("intent", k), "weight": w,
                     "evidence": evidence.get(k)}
                    for k, w in sorted(intents.items(), key=lambda kv: -kv[1])],
        "constraints": constraints,
        "corrections": corrections,
        "unknown": unknown,
        "terms": [stem(w) for w in text.split() if w not in taxonomy.STOPWORDS],
    }


# --------------------------------------------------------------------------- #
# scoring
# --------------------------------------------------------------------------- #
def _lexical(ix: Index, doc_id: str, qterms: list[str]) -> float:
    tf, dl = ix.tf[doc_id], ix.length[doc_id]
    score = 0.0
    for t in set(qterms):
        f = tf.get(t, 0.0)
        idf = ix.idf.get(t)
        if not f and len(t) >= 3:
            # Partial match: "choro" -> "choropleth", "stack" -> "stacked".
            pref = [w for w in tf if w.startswith(t) and w != t]
            if pref:
                f = 0.5 * max(tf[w] for w in pref)
                idf = max(ix.idf[w] for w in pref)
        if not f:
            continue
        score += idf * f * (K1 + 1) / (f + K1 * (1 - B + B * dl / ix.avg_len))
    return score / (score + 4.0)                       # saturate into [0, 1)


def _tags(doc: dict, group: str) -> dict[str, float]:
    return {t["key"]: t["confidence"] for t in doc[group]}


def _concept(doc: dict, u: dict) -> tuple[float, list[str], list[str]]:
    """(score, matched labels, asked-for labels this template lacks)."""
    asked, got, matched, missing = 0, 0.0, [], []
    fams = doc["families"]
    for f in u["families"]:
        asked += 1
        if fams and f["key"] == fams[0]:
            got += 1.0
            matched.append(f["label"])
        elif f["key"] in fams:
            got += 0.8
            matched.append(f["label"])
        else:
            # A family the library lacks still finds its relatives through intent.
            shared = set(taxonomy.FAMILIES[f["key"]].get("intents") or []) & set(_tags(doc, "intents"))
            if not f["available"] and shared:
                got += 0.3
            missing.append(f["label"])
    styles = _tags(doc, "styles")
    for s in u["styles"]:
        asked += 1
        if s["key"] in styles:
            got += styles[s["key"]]
            matched.append(s["label"])
        else:
            missing.append(s["label"])
    feats = _tags(doc, "features")
    for s in u["features"]:
        asked += 1
        if s["key"] in feats:
            got += 1.0
            matched.append(s["label"])
        else:
            missing.append(s["label"])
    return (got / asked if asked else 0.0), matched, missing


def _intent(doc: dict, u: dict) -> tuple[float, list[str]]:
    want = {i["key"]: i["weight"] for i in u["intents"]}
    if not want:
        return 0.0, []
    have = _tags(doc, "intents")
    total = sum(want.values())
    got = sum(w * have.get(k, 0.0) for k, w in want.items())
    matched = [taxonomy.label("intent", k) for k, w in want.items()
               if have.get(k, 0) >= 0.6 and w >= 0.6]
    return got / total, matched


def _quality(doc: dict) -> float:
    ready = doc["readiness"]["key"] == "ready"
    return 0.5 * ready + 0.25 * bool(doc.get("preview")) + 0.25 * doc["completeness"]["score"]


def _guidance_notes(doc: dict, u: dict) -> list[str]:
    g = doc.get("guidance") or {}
    out = []
    for c in u["constraints"]:
        kind = {"categories": "categories", "category": "categories", "groups": "categories",
                "bars": "categories", "items": "categories", "countries": "categories",
                "states": "categories", "series": "series", "lines": "series",
                "panels": "panels", "charts": "panels", "segments": "parts",
                "parts": "parts"}.get(c["of"])
        rng = g.get(kind) or (g.get("groups") if kind == "categories" else None)
        if rng and not (rng[0] <= c["n"] <= rng[1]):
            out.append(f"Designed for {rng[0]}–{rng[1]} {kind}, not {c['n']}"
                       if rng[0] != rng[1] else f"Designed for exactly {rng[0]} {kind}")
    return out


# --------------------------------------------------------------------------- #
# filters and facets
# --------------------------------------------------------------------------- #
_VOCAB = {"family": taxonomy.FAMILIES, "intent": taxonomy.INTENTS, "style": taxonomy.STYLES,
          "shape": taxonomy.SHAPES, "feature": taxonomy.FEATURES, "needs": taxonomy.NEEDS,
          "ready": taxonomy.READINESS}


def clean_filters(filters: dict | None) -> dict[str, list[str]]:
    """
    Only real groups and real values, each once.

    Filters arrive from the URL. A value the taxonomy does not have can match
    nothing, and an unchecked list of them was a way to make one request do a
    great deal of work for no result.
    """
    out = {}
    for group, values in (filters or {}).items():
        vocab = _VOCAB.get(group)
        if not vocab or not values:
            continue
        keep = list(dict.fromkeys(v for v in values if isinstance(v, str) and v in vocab))
        if keep:
            out[group] = keep
    return out


def doc_facets(doc: dict) -> dict[str, set]:
    return {
        "family": set(doc["families"]),
        "intent": {t["key"] for t in doc["intents"] if t["confidence"] >= 0.6},
        "style": {t["key"] for t in doc["styles"]},
        "shape": {doc["shape"]["key"]} if doc.get("shape") else set(),
        "feature": {t["key"] for t in doc["features"]},
        "needs": set(doc.get("needs") or []),
        "ready": {doc["readiness"]["key"]},
    }


def _passes(doc: dict, filters: dict, skip: str | None = None) -> bool:
    f = doc_facets(doc)
    for group, wanted in filters.items():
        if group == skip or not wanted:
            continue
        if group == "needs":
            # "Columns it needs": a template qualifies when it needs nothing the
            # person did not tick -- i.e. their data has every column it asks for.
            if not f["needs"] <= set(wanted):
                return False
        elif not (f.get(group, set()) & set(wanted)):
            return False
    return True


def facet_counts(docs: list[dict], filters: dict) -> dict[str, dict[str, int]]:
    """Per group, how many docs each option would leave -- disjunctive within a group."""
    out = {}
    for g in taxonomy.FILTER_GROUPS:
        key = g["key"]
        counts = Counter()
        for d in docs:
            if _passes(d, filters, skip=key):
                counts.update(doc_facets(d).get(key, set()))
        out[key] = dict(counts)
    return out


def facets_payload(docs: list[dict], filters: dict) -> list[dict]:
    """The filter panel: only groups and options the library actually has."""
    ix = _ix()
    here = facet_counts(docs, filters)
    order = {"family": list(taxonomy.FAMILIES), "intent": list(taxonomy.INTENTS),
             "style": list(taxonomy.STYLES), "feature": list(taxonomy.FEATURES),
             "shape": list(taxonomy.SHAPES), "needs": list(taxonomy.NEEDS),
             "ready": list(taxonomy.READINESS)}
    out = []
    for g in taxonomy.FILTER_GROUPS:
        key = g["key"]
        library = ix.facets_all.get(key, {})
        opts = [{"key": k, "label": taxonomy.label(key, k), "count": here.get(key, {}).get(k, 0),
                 "selected": k in (filters.get(key) or [])}
                for k in order[key] if library.get(k)]
        # A group where every template has the same value filters nothing.
        if len(opts) < 2 and not any(o["selected"] for o in opts):
            continue
        out.append({**g, "options": opts})
    return out


# --------------------------------------------------------------------------- #
# search
# --------------------------------------------------------------------------- #
def search(q: str = "", *, filters: dict | None = None, mode: str | None = None,
           sort: str = "relevance", offset: int = 0, limit: int = PAGE,
           compat: dict | None = None, recovering: bool = False) -> dict:
    """
    Ranked templates for a query and filters.

    `compat` is {doc_id: {"score": 0..1, ...}} from recommend.py. When given, it
    both ranks and RESTRICTS: a template missing from it is one the data cannot
    fill, and data-first search does not offer it as a match.
    """
    ix = _ix()
    filters = clean_filters(filters)
    u = understand(q)
    mode = mode if mode in MODES else ("data" if compat is not None else u["mode"])
    w = MODES[mode]
    has_query = bool(u["terms"])

    scored, matched_query = [], []
    for doc in ix.docs:
        if compat is not None and doc["id"] not in compat:
            continue
        lex = _lexical(ix, doc["id"], u["terms"]) if has_query else 0.0
        con, matched, missing = _concept(doc, u)
        inten, why_int = _intent(doc, u)
        data = (compat or {}).get(doc["id"], {}).get("score", 0.0)
        qual = _quality(doc)
        relevant = (not has_query) or lex > 0.05 or con > 0 or inten >= 0.2
        # Describing a purpose, a template that serves none of it is not a result
        # because a word in its description happened to match.
        if mode == "describe" and u["intents"] and inten == 0 and con == 0:
            relevant = False
        if not relevant:
            continue
        # Facet counts are taken over everything the QUERY matches; filters are
        # applied per group in facet_counts, so ticking "Bar chart" does not make
        # every other chart type read zero.
        matched_query.append(doc)
        if not _passes(doc, filters):
            continue
        score = (w["lex"] * lex + w["concept"] * con + w["intent"] * inten
                 + w["data"] * data + w["quality"] * qual)
        notes = _guidance_notes(doc, u)
        if notes:
            score *= 0.75                       # guidance, not a hard limit: demote, say why
        # Complete = has every form, style and feature named, and serves at least
        # one purpose the query asked for in so many words.
        explicit = [i for i in u["intents"] if i["weight"] >= 0.6]
        if explicit and not why_int:
            missing = missing + [explicit[0]["label"]]
        scored.append({
            "doc": doc, "score": round(score, 4),
            "components": {"lexical": round(lex, 3), "concept": round(con, 3),
                           "intent": round(inten, 3), "data": round(data, 3),
                           "quality": round(qual, 3)},
            "why": _dedupe(matched + why_int),
            "missing": missing,
            "complete": not missing,
            "notes": notes,
        })

    def key(r):
        ready = r["doc"]["readiness"]["key"] == "ready"
        if sort == "recent":
            return (not ready, -(_ts(r["doc"].get("added"))), ix.curated[r["doc"]["id"]])
        if sort == "name":
            return (not ready, r["doc"]["title"].lower())
        if not has_query and compat is None:
            return (not ready, ix.curated[r["doc"]["id"]])
        # Templates that match everything asked for come before partial matches,
        # whatever their score: a partial match is an alternative, not a result.
        return (not ready, not r["complete"], -r["score"], ix.curated[r["doc"]["id"]])

    scored.sort(key=key)
    total = len(scored)
    page = scored[offset: offset + limit]
    out = {
        "query": u, "mode": mode, "weights": w, "sort": sort,
        "sorts": [{"key": k, "label": v} for k, v in SORTS.items()
                  if k != "recent" or any(d.get("added") for d in ix.docs)],
        "total": total, "offset": offset, "limit": limit,
        "complete_total": sum(1 for r in scored if r["complete"]),
        "results": [_result(r) for r in page],
        "facets": facets_payload(matched_query, filters),
        "filters": filters,
        "library_size": len(ix.docs),
    }
    # Said whether or not something else matched: a pie chart search that shows
    # stacked bars must say why there are no pie charts in it.
    out["notices"] = [f"There is no {f['label'].lower()} template yet."
                      for f in u["families"] if not f["available"]]
    if total == 0:
        # The trial searches recovery runs must not recover in turn: each one
        # would try every filter again, and the work grows factorially.
        out["recovery"] = recover(q, filters, u) if not recovering else {}
    return out


def _ts(iso: str | None) -> float:
    if not iso:
        return 0.0
    import datetime as dt
    try:
        return dt.datetime.fromisoformat(iso).timestamp()
    except ValueError:
        return 0.0


def _dedupe(xs: list[str]) -> list[str]:
    seen, out = set(), []
    for x in xs:
        if x.lower() not in seen:
            seen.add(x.lower())
            out.append(x)
    return out


def card(doc: dict) -> dict:
    """What a result card shows. No provenance, no ids beyond the link."""
    return {
        "id": doc["id"],
        "title": doc["title"],
        "form": doc.get("form"),
        "description": doc.get("description"),
        "traits": doc.get("traits") or [],
        "preview": doc.get("preview"),
        "story": doc.get("story"),
        "designer": doc.get("designer"),
        "ready": doc["readiness"]["key"] == "ready",
        "unready_reason": doc["readiness"].get("reason"),
        "intents": [taxonomy.label("intent", t["key"]) for t in doc["intents"]
                    if t["confidence"] >= 0.8][:2],
    }


def _result(r: dict) -> dict:
    return {**card(r["doc"]), "score": r["score"], "components": r["components"],
            "why": r["why"], "missing": r["missing"], "complete": r["complete"],
            "notes": r["notes"]}


# --------------------------------------------------------------------------- #
# when nothing matches
# --------------------------------------------------------------------------- #
def recover(q: str, filters: dict, u: dict) -> dict:
    """
    Ways out of an empty result, each one tried before it is offered.

    Never "no results" alone: say what was understood, which part of the request
    the library cannot meet, and which nearby searches do return something.
    """
    out = {"messages": [], "actions": [], "alternatives": []}
    missing_fams = [f for f in u["families"] if not f["available"]]
    for f in missing_fams:
        out["messages"].append(f"There is no {f['label'].lower()} template yet.")
    if u["unknown"]:
        out["messages"].append(
            "No template mentions " + ", ".join(f"“{w}”" for w in u["unknown"][:3]) + ".")

    for group, values in filters.items():
        for v in values:
            rest = {g: [x for x in vs if not (g == group and x == v)] for g, vs in filters.items()}
            n = search(q, filters=rest, limit=0, recovering=True)["total"] \
                if (q or any(rest.values())) else 0
            if n:
                out["actions"].append({"kind": "remove_filter", "group": group, "key": v,
                                       "label": f"Remove “{taxonomy.label(group, v)}”",
                                       "count": n})
    if u["unknown"] and u["terms"]:
        kept = " ".join(w for w in u["text"].split() if w not in u["unknown"])
        if kept.strip():
            n = search(kept, filters=filters, limit=0, recovering=True)["total"]
            if n:
                out["actions"].append({"kind": "query", "q": kept,
                                       "label": f"Search “{kept}”", "count": n})
    if filters and q:
        n = search(q, filters={}, limit=0, recovering=True)["total"]
        if n:
            out["actions"].append({"kind": "clear_filters", "label": "Clear all filters",
                                   "count": n})

    # Closest alternatives: what the request is FOR, without the form it named --
    # but only purposes some template actually serves. Offering bar charts to
    # someone who asked for a scatter plot is not an alternative, it is noise.
    served = _ix().facets_all.get("intent", {})
    intents = {i["key"] for i in u["intents"] if i["weight"] >= 0.6}
    for f in missing_fams:
        intents.update(taxonomy.FAMILIES[f["key"]].get("intents") or [])
    usable = [k for k in intents if served.get(k)]
    unserved = [k for k in intents if not served.get(k)]
    if unserved and not usable:
        out["messages"].append(
            "Nothing in the library shows " +
            " or ".join(taxonomy.label("intent", k).lower() for k in unserved) + " yet.")
    if usable:
        alt = search("", filters={"intent": usable}, mode="describe", limit=4, recovering=True)
        out["alternatives"] = alt["results"]
        out["alternatives_for"] = [taxonomy.label("intent", k) for k in usable]
    return out


# --------------------------------------------------------------------------- #
# autocomplete
# --------------------------------------------------------------------------- #
def suggest(prefix: str, limit: int = 8) -> dict:
    """
    Deterministic suggestions as a person types: chart types, purposes, templates.

    No model, no network: prefix and alias matching over the taxonomy and the
    index, then edit distance if nothing starts with what was typed.
    """
    ix = _ix()
    p = normalise(prefix)
    if not p:
        return {"q": prefix, "groups": starters()}
    fam_count = ix.facets_all.get("family", {})
    intent_count = ix.facets_all.get("intent", {})
    last = p.split()[-1] if p.split() else p

    def hit(text: str) -> int:
        """0 = no match, 1 = a word starts with it, 2 = the whole starts with it."""
        t = normalise(text)
        if t.startswith(p):
            return 2
        # Two letters match only the start of a name; "ba" is bar, not "baseline"
        # buried in a keyword list.
        if len(p) >= 3 and (f" {p}" in f" {t}" or (any(w.startswith(last) for w in t.split())
                                                   and all(w in t for w in p.split()[:-1]))):
            return 1
        return 0

    fams = []
    for k, f in taxonomy.FAMILIES.items():
        best = max([hit(a) for a in f["aliases"]] + [hit(f["label"])])
        # Families with no template are offered once a word is recognisable.
        if best and (fam_count.get(k) or len(p) >= 3):
            fams.append((-(fam_count.get(k, 0) > 0), -best, -fam_count.get(k, 0), k))
    fams.sort()
    intents = []
    for k, it in taxonomy.INTENTS.items():
        words = it["keywords"] if len(p) >= 3 else []
        best = max([hit(it["label"]), hit(it["prompt"])] + [hit(x) for x in words])
        if best:
            intents.append((-(intent_count.get(k, 0) > 0), -best, k))
    intents.sort()
    templates = []
    for d in ix.docs:
        best = max(hit(d["title"]), hit(d.get("form") or ""))
        if best:
            templates.append((-best, ix.curated[d["id"]], d))
    templates.sort(key=lambda t: t[:2])
    styles = [k for k, s in taxonomy.STYLES.items()
              if any(hit(a) for a in s["aliases"] + [s["label"]])
              and ix.facets_all.get("style", {}).get(k)]

    # A known misspelling being typed: "chlor" is on its way to "chloropleth".
    if not fams:
        for wrong, right in taxonomy.CORRECTIONS.items():
            if len(p) >= 4 and wrong.startswith(p):
                return {"q": prefix, "did_you_mean": right, **suggest(right, limit)}

    did_you_mean = None
    if not (fams or intents or templates or styles) and len(last) >= 4:
        u = understand(prefix)
        if u["corrections"]:
            did_you_mean = " ".join(
                next((c["to"] for c in u["corrections"] if c["from"] == w), w)
                for w in normalise(prefix).split())
            return {"q": prefix, "did_you_mean": did_you_mean, **suggest(did_you_mean, limit)}

    groups = []
    if fams:
        groups.append({"label": "Chart types", "items": [
            {"kind": "family", "key": k, "label": taxonomy.label("family", k),
             "q": taxonomy.label("family", k).lower(), "count": fam_count.get(k, 0),
             "note": None if fam_count.get(k) else "no template yet"}
            for *_, k in fams[:3]]})
    if intents:
        groups.append({"label": "What you want to show", "items": [
            {"kind": "intent", "key": k, "label": taxonomy.label("intent", k),
             "count": intent_count.get(k, 0),
             "note": None if intent_count.get(k) else "no template yet"}
            for *_, k in intents[:3]]})
    if styles:
        groups.append({"label": "Styles", "items": [
            {"kind": "style", "key": k, "label": taxonomy.label("style", k),
             "count": ix.facets_all["style"].get(k, 0)} for k in styles[:2]]})
    if templates:
        groups.append({"label": "Templates", "items": [
            {"kind": "template", "id": d["id"], "label": d["title"], "form": d.get("form"),
             "ready": d["readiness"]["key"] == "ready"} for *_, d in templates[:4]]})
    total = 0
    for g in groups:
        keep = max(0, limit - total)
        g["items"] = g["items"][:keep]
        total += len(g["items"])
    return {"q": prefix, "groups": [g for g in groups if g["items"]]}


def starters() -> list[dict]:
    """
    Examples to show before anyone types -- only those that find something.

    Eleven searches, and the same answer for as long as the index is the same,
    so it is worked out once per index rather than on every page view.
    """
    ix = _ix()
    if ix.starters is None:
        items = []
        for s in taxonomy.STARTERS:
            full = search(s["q"], limit=0, recovering=True)["complete_total"]
            if full:
                items.append({"kind": "query", "label": s["label"], "q": s["q"], "count": full})
        ix.starters = [{"label": "Try", "items": items}]
    return copy.deepcopy(ix.starters)


# --------------------------------------------------------------------------- #
# similar templates
# --------------------------------------------------------------------------- #
def similar(chartid: str, k: int = 4) -> list[dict]:
    """
    Templates like this one in structure, purpose, layout and look.

    Similar is not compatible. "Takes the same columns" is said only when the two
    templates' verified roles match kind for kind; anything else needs the data
    checked again, and the page says so.
    """
    ix = _ix()
    me = ix.by_id.get(chartid)
    if me is None:
        return []

    def jac(a: set, b: set) -> float:
        return len(a & b) / len(a | b) if a | b else 0.0

    def kinds(d):
        return tuple(r["kind"] for r in d["roles"] if not r["optional"])

    mf = doc_facets(me)
    out = []
    for d in ix.docs:
        if d["id"] == chartid or d["readiness"]["key"] != "ready":
            continue
        f = doc_facets(d)
        same_cols = bool(kinds(d)) and kinds(d) == kinds(me)
        s = (0.25 * jac(mf["family"], f["family"]) + 0.25 * jac(mf["intent"], f["intent"])
             + 0.20 * jac(mf["feature"], f["feature"]) + 0.10 * jac(mf["style"], f["style"])
             + 0.20 * (1.0 if same_cols else jac(mf["needs"], f["needs"]) * 0.5))
        # Two stories on one template are near-duplicates; prefer showing variety.
        if me.get("source", {}).get("template") and \
                me["source"]["template"] == d.get("source", {}).get("template"):
            s *= 0.85
        reasons = []
        if same_cols:
            reasons.append("Takes the same columns")
        shared_int = mf["intent"] & f["intent"]
        if shared_int:
            reasons.append("Also " + taxonomy.label("intent", sorted(
                shared_int, key=list(taxonomy.INTENTS).index)[0]).lower())
        if mf["family"] & f["family"]:
            reasons.append(f"Also a {taxonomy.label('family', d['families'][0]).lower()}"
                           if d["families"][0] in mf["family"] else "Related form")
        out.append({**card(d), "similarity": round(s, 3), "reasons": reasons[:2],
                    "same_columns": same_cols})
    out.sort(key=lambda r: (-r["similarity"], ix.curated[r["id"]]))
    return out[:k]
