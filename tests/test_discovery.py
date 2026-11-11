#!/usr/bin/env python3
"""
Search, ranking, data compatibility and the discovery API.

    pytest tests/test_discovery.py -q

Runs against the frozen bundle -- the 17 templates a deployment serves -- so a
failure here is a failure a person would see. A few tests swap in fixed documents
(search.use_index) where the real library cannot produce the case: a template
that is not ready to use.
"""
import copy
import json
import pathlib
import sys

import pandas as pd
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "gallery"))
sys.path.insert(0, str(ROOT / "gallery" / "bundle" / "lib"))

import bundle            # noqa: E402
import catalog           # noqa: E402
import events            # noqa: E402
import profiling         # noqa: E402
import recommend         # noqa: E402
import search            # noqa: E402
import search_index      # noqa: E402
import tabular           # noqa: E402


def ids(res):
    return [r["id"] for r in res["results"]]


def complete_ids(res):
    return [r["id"] for r in res["results"] if r["complete"]]


def frame(d: dict) -> pd.DataFrame:
    """As the browser would send it: every cell text, then typed the app's way."""
    return tabular.coerce(pd.DataFrame(d).astype(str))


# --------------------------------------------------------------------------- #
# the index
# --------------------------------------------------------------------------- #
def test_frozen_index_is_current():
    """A catalog or template edit without a rebuild would serve stale tags."""
    frozen = search_index.load_frozen()
    assert frozen, "run Scripts/build_search_index.py"
    chartids = [c for c in catalog.ORDER if bundle.template(c) is not None]
    assert frozen["source_hash"] == search_index.source_hash(chartids, bundle.template)


def test_every_tag_says_how_it_is_known():
    for d in search._ix().docs:
        for group in ("intents", "styles", "features"):
            for t in d[group]:
                assert t["provenance"] in ("verified", "authored", "inferred"), (d["id"], t)
                assert t["evidence"]
        # Styles are interpretations; none may claim to be measured unless reviewed.
        for t in d["styles"]:
            assert t["provenance"] != "verified" or t.get("review") == "reviewed"


def test_source_subjects_are_not_searchable():
    """The chart a template was adapted from had a subject; the template must not."""
    assert search.search("covid")["total"] == 0
    assert search.search("sat scores")["total"] == 0


def test_measured_structure():
    by = search._ix().by_id
    assert "horizontal" in {t["key"] for t in by["story-education-states"]["features"]}
    assert "small_multiples" in {t["key"] for t in by["story-311-boroughs"]["features"]}
    # A split axis is two panels of one chart, not small multiples.
    assert by["story-stocks-vs-mood"]["families"][0] == "line"
    assert by["CHT-2AAEE9"]["families"][0] == "choropleth"
    # "statement" is not a U.S. state.
    assert by["CHT-ABA629"]["shape"]["key"] == "category_value"


def test_family_purposes_need_the_columns_to_serve_them():
    """Column charts often show trends; one that takes no dates cannot."""
    for d in search._ix().docs:
        intents = {t["key"] for t in d["intents"]}
        shape = d["shape"]["key"]
        if "change" in intents:
            assert shape.startswith(("time", "position")), d["id"]
        if "geographic" in intents:
            assert shape.startswith("state"), d["id"]


def test_review_cannot_remove_a_measured_fact():
    doc = copy.deepcopy(search._ix().by_id["story-education-states"])
    search_index._apply_review(doc, {"features": {"remove": ["horizontal"]},
                                     "styles": {"remove": ["colorful"]}})
    assert "horizontal" in {t["key"] for t in doc["features"]}
    assert "colorful" not in {t["key"] for t in doc["styles"]}


# --------------------------------------------------------------------------- #
# lexical, aliases, typos
# --------------------------------------------------------------------------- #
def test_exact_chart_type():
    res = search.search("choropleth map")
    assert set(complete_ids(res)) == {"CHT-2AAEE9", "story-nfl-home-states"}


@pytest.mark.parametrize("q", ["bar graph", "bar chart", "bar plot", "bars"])
def test_synonyms_are_one_query(q):
    assert set(complete_ids(search.search(q))) == set(complete_ids(search.search("bar chart")))


def test_synonym_is_not_reported_as_a_correction():
    assert search.search("bar graph")["query"]["corrections"] == []


@pytest.mark.parametrize("typo,fixed", [("chloropleth", "choropleth"), ("stakced bar", "stacked")])
def test_typos_are_corrected_and_said(typo, fixed):
    res = search.search(typo)
    assert res["total"] > 0
    assert any(c["to"].startswith(fixed) for c in res["query"]["corrections"])


def test_ordinary_words_are_not_corrected():
    assert search.understand("explain where revenue growth is coming from")["corrections"] == []
    assert search.understand("histogram of incomes")["corrections"] == []


def test_partial_word_matches():
    assert "CHT-2AAEE9" in ids(search.search("choro"))


# --------------------------------------------------------------------------- #
# visual-first queries from the brief
# --------------------------------------------------------------------------- #
def test_minimalist_line_chart():
    top = complete_ids(search.search("Minimalist line chart"))
    assert top and all("line" in search._ix().by_id[i]["families"] for i in top)
    assert all("minimal" in {t["key"] for t in search._ix().by_id[i]["styles"]} for i in top)


def test_colorful_stacked_bar():
    assert complete_ids(search.search("Colorful stacked bar"))[0] == "story-education-states"


def test_nyt_style_ranks_credited_designs_first():
    res = search.search("NYT-style editorial visualization")
    assert res["query"]["unknown"] == []
    first = search._ix().by_id[res["results"][0]["id"]]
    assert first["designer"] == "The New York Times"


def test_multiple_charts_in_one_layout():
    assert set(complete_ids(search.search("Multiple charts in one layout"))) == \
        {"story-311-boroughs", "story-subway-boroughs"}


def test_annotations_and_highlights():
    top = complete_ids(search.search("A chart with annotations and highlighted data points"))
    assert top
    for i in top:
        styles = {t["key"] for t in search._ix().by_id[i]["styles"]}
        assert {"annotated", "highlight"} <= styles


def test_horizontal_ranking_with_20_categories_is_honest():
    """No template is a horizontal ranking: say so, rather than pretend."""
    res = search.search("A horizontal ranking with 20 categories")
    assert res["complete_total"] == 0
    assert res["results"][0]["missing"]
    noted = [r for r in res["results"] if r["notes"]]
    assert noted and "Designed for" in noted[0]["notes"][0]


# --------------------------------------------------------------------------- #
# describe-first queries from the brief
# --------------------------------------------------------------------------- #
def test_retention_has_changed_means_change_over_time():
    res = search.search("Show how customer retention has changed")
    assert res["mode"] == "describe"
    by = search._ix().by_id
    for i in complete_ids(res):
        assert any(t["key"] == "change" and t["confidence"] >= 0.6 for t in by[i]["intents"])
    # Charts that take dates come before a line over an ordered position.
    for i in complete_ids(res)[:5]:
        assert "time_series" in {t["key"] for t in by[i]["features"]}


def test_actual_vs_budget():
    top = ids(search.search("Compare actual spending against budget"))[:3]
    assert "CHT-3389CA" in top                     # measure against a baseline


def test_where_growth_comes_from_is_part_to_whole():
    top = ids(search.search("Explain where revenue growth is coming from"))[:2]
    assert set(top) == {"story-stock-ownership", "story-311-share"}


def test_which_neighborhoods_longest_is_ranking():
    top = ids(search.search("Show which neighborhoods have the longest commutes"))[:3]
    intents = [{t["key"] for t in search._ix().by_id[i]["intents"]} for i in top]
    assert all("ranking" in s for s in intents)


def test_leading_verb_is_not_a_style():
    u = search.understand("Highlight the difference between two populations")
    assert u["styles"] == []
    assert u["intents"][0]["key"] == "comparison"


# --------------------------------------------------------------------------- #
# filters, facets, zero results
# --------------------------------------------------------------------------- #
def test_filters_combine_with_text():
    res = search.search("over time", filters={"family": ["stacked_area"], "style": ["colorful"]})
    assert set(ids(res)) == {"story-stock-ownership", "story-311-share"}


def test_filters_or_within_a_group_and_across_groups():
    a = search.search("", filters={"family": ["choropleth", "small_multiples"]})
    assert a["total"] == 4
    b = search.search("", filters={"family": ["choropleth", "small_multiples"],
                                   "feature": ["time_series"]})
    assert b["total"] == 2


def test_facet_counts_ignore_their_own_group():
    res = search.search("map", filters={"family": ["bar"]})
    fam = next(g for g in res["facets"] if g["key"] == "family")
    assert next(o for o in fam["options"] if o["key"] == "choropleth")["count"] == 2


def test_unsupported_filter_options_are_not_offered():
    keys = {o["key"] for g in search.search("")["facets"] if g["key"] == "intent"
            for o in g["options"]}
    assert "relationship" not in keys and "distribution" not in keys


def test_zero_results_recover():
    res = search.search("map", filters={"family": ["bar"]})
    assert res["total"] == 0
    kinds = {a["kind"] for a in res["recovery"]["actions"]}
    assert "remove_filter" in kinds


def test_absent_family_is_understood_and_said():
    res = search.search("scatter plot")
    assert res["total"] == 0
    assert res["query"]["families"][0]["available"] is False
    assert any("scatter plot" in m for m in res["recovery"]["messages"])
    assert res["recovery"]["alternatives"] == []      # no fake alternatives


def test_feature_absent_from_metadata():
    res = search.search("animated 3d chart")
    assert res["total"] == 0
    assert set(res["query"]["unknown"]) >= {"animated", "3d"}


def test_starters_all_lead_somewhere():
    for s in search.starters()[0]["items"]:
        assert search.search(s["q"])["complete_total"] > 0, s


# --------------------------------------------------------------------------- #
# readiness
# --------------------------------------------------------------------------- #
def test_not_ready_template_ranks_last_and_says_why():
    data = {"docs": copy.deepcopy(search._ix().docs), "source_hash": "test"}
    victim = next(d for d in data["docs"] if d["id"] == "CHT-77B304")
    victim["readiness"] = {"key": "unavailable", "reason": "No template code is available."}
    search.use_index(data)
    try:
        res = search.search("bar chart")
        assert res["results"][-1]["id"] == "CHT-77B304"
        assert res["results"][-1]["ready"] is False
        assert res["results"][-1]["unready_reason"]
        assert "CHT-77B304" not in [s["id"] for s in search.similar("story-311-week")]
    finally:
        search.use_index(None)


# --------------------------------------------------------------------------- #
# autocomplete and similar
# --------------------------------------------------------------------------- #
def test_suggest_chart_types_and_purposes():
    labels = [i["label"] for g in search.suggest("tren")["groups"] for i in g["items"]]
    assert "Change over time" in labels
    first = search.suggest("ba")["groups"][0]["items"][0]
    assert first["label"] == "Bar chart"


def test_suggest_known_misspelling_while_typing():
    res = search.suggest("chlor")
    assert res.get("did_you_mean") == "choropleth"


def test_similar_says_same_columns_only_when_true():
    for s in search.similar("story-311-boroughs"):
        me = [r["kind"] for r in search._ix().by_id["story-311-boroughs"]["roles"] if not r["optional"]]
        them = [r["kind"] for r in search._ix().by_id[s["id"]]["roles"] if not r["optional"]]
        assert s["same_columns"] == (me == them)


# --------------------------------------------------------------------------- #
# data-first
# --------------------------------------------------------------------------- #
MONTHS = [f"2024-{m:02d}" for m in range(1, 13)]


def long_revenue():
    rows = [(m, c, 100 + i * 3 + j * 20) for i, m in enumerate(MONTHS)
            for j, c in enumerate(["Electronics", "Apparel", "Home", "Toys"])]
    return frame({"Month": [r[0] for r in rows], "Product category": [r[1] for r in rows],
                  "Revenue": [r[2] for r in rows]})


def test_profile_reads_meaning_not_column_count():
    p = profiling.profile(long_revenue())
    sem = {c["name"]: c["semantic"] for c in p["columns"]}
    assert sem == {"Month": "date", "Product category": "category", "Revenue": "measure"}
    assert p["columns"][0]["granularity"] == "monthly"
    assert [g["intent"] for g in p["goals"]][:2] == ["change", "comparison"]


def test_time_series_recommendations_are_verified():
    r = recommend.recommend(long_revenue())
    recs = r["recommendations"]
    assert recs, "nothing drew"
    assert all(x["status"] in (recommend.READY, recommend.CHANGED, recommend.CHECK) for x in recs)
    top = {search._ix().by_id[x["id"]]["families"][0] for x in recs[:3]}
    assert top <= {"stacked_area", "small_multiples", "line"}
    # Every recommendation explains itself and what would be seen.
    assert all(x["why"] and x["see"] for x in recs[:3])
    # Templates that need states are not offered, and say why.
    unfit = {u["id"]: u["reason"] for u in r["unfit"]}
    assert "state" in unfit["story-nfl-home-states"].lower()


def test_each_recommendation_actually_draws():
    """The claim 'ready' is only made for what a render accepted."""
    df = long_revenue()
    p = profiling.profile(df)
    for x in recommend.recommend(df)["recommendations"]:
        a = recommend.assign(p, search._ix().by_id[x["id"]])
        prepared, _ = recommend.prepare(df, p, a)
        assert recommend.verify(x["id"], prepared)["ok"], x["id"]


def test_high_cardinality_categories():
    df = frame({"Neighborhood": [f"Hood {i}" for i in range(48)],
                "Commute minutes": [20 + i * 0.7 for i in range(48)]})
    r = recommend.recommend(df)
    assert r["profile"]["columns"][0]["cardinality"] == "high"
    assert r["profile"]["goals"][0]["intent"] == "ranking"
    first = r["recommendations"][0]
    assert any("designed for up to" in n for n in first["notes"])


def test_wide_table_is_reshaped_and_said():
    wide = frame({"Month": MONTHS, "Apparel": range(12), "Electronics": range(5, 17),
                  "Home": range(2, 14)})
    r = recommend.recommend(wide)
    sm = next(x for x in r["recommendations"] + r["others"] if x["id"] == "story-311-boroughs")
    assert sm["status"] == recommend.CHANGED
    assert any(s["kind"] == "reshape" and s["confirm"] for s in sm["steps"])


def test_ambiguous_mapping_is_flagged_and_overridable():
    wide = frame({"Month": MONTHS, "Revenue": range(12), "Cost": range(5, 17)})
    out = recommend.prepare_for("story-sp500-year", wide)
    assert out["ok"] and out["ambiguous"]
    measure = next(m for m in out["mapping"] if m["type"] == "measure")
    assert "Cost" in measure["alternatives"]
    switched = recommend.prepare_for("story-sp500-year", wide, {measure["role"]: "Cost"})
    assert switched["grid"]["columns"] == ["Month", "Cost"]
    assert switched["captions"]["title"] == "Cost over Month"


def test_columns_out_of_order_are_reordered():
    df = frame({"Revenue": [1, 2, 3, 2, 3, 5], "Cat": list("AAABBB"),
                "Month": ["2024-01", "2024-02", "2024-03"] * 2})
    out = recommend.prepare_for("story-311-boroughs", df)
    assert out["grid"]["columns"] == ["Month", "Cat", "Revenue"]
    assert any(s["kind"] == "reorder" for s in out["steps"])


def test_years_become_dates_where_a_date_is_needed():
    df = frame({"Year": [2018, 2019, 2020, 2021, 2022], "Members": [10, 12, 9, 14, 18]})
    out = recommend.prepare_for("story-sp500-year", df)
    assert out["ok"] and any(s["kind"] == "convert" for s in out["steps"])


def test_state_names_are_converted_for_maps():
    df = frame({"State": ["California", "Texas", "New York", "Ohio"], "Rate": [3, 2, 4, 1]})
    r = recommend.recommend(df)
    assert r["recommendations"][0]["id"] == "story-nfl-home-states"


def test_single_measure_says_what_is_missing():
    r = recommend.recommend(frame({"Income": [10, 20, 30, 40, 50, 60]}))
    assert r["recommendations"] == []
    assert r["unserved"] and r["unserved"][0]["intent"] == "distribution"


def test_stated_goal_reorders_data_first_results():
    plain = [x["id"] for x in recommend.recommend(long_revenue())["recommendations"]]
    goal = [x["id"] for x in recommend.recommend(
        long_revenue(), "where is revenue growth coming from")["recommendations"]]
    assert search._ix().by_id[goal[0]]["families"][0] == "stacked_area"
    # A goal reorders and narrows; whatever it sets aside still drew, and is
    # still offered under "also drew with your data".
    assert set(goal) <= set(plain)
    withgoal = recommend.recommend(long_revenue(), "where is revenue growth coming from")
    assert set(plain) <= set(goal) | {x["id"] for x in withgoal["others"]}


def test_recommending_for_the_largest_table_is_fast():
    """
    5,000 rows is the most a paste may hold. A daily total far from zero once
    made the filled line template draw 458 gridlines and take 21 seconds.
    """
    import time
    df = tabular.from_grid(["Day", "Group", "Value"],
                           [[f"2024-01-{(i % 28) + 1:02d}", f"G{i % 8}", i] for i in range(5000)])
    t = time.time()
    r = recommend.recommend(df)
    assert time.time() - t < 6, f"{time.time() - t:.1f}s"
    assert r["recommendations"]


def test_data_first_uses_neutral_captions():
    r = recommend.recommend(long_revenue())
    fig = next(x["figure"] for x in r["recommendations"] if x.get("figure"))
    text = json.dumps(fig["layout"])
    assert "Revenue" in text and "311" not in text and "Federal Reserve" not in text


# --------------------------------------------------------------------------- #
# privacy
# --------------------------------------------------------------------------- #
def test_events_drop_raw_text_and_unknown_fields(capsys):
    row = events.record({"event": "search_submitted", "sid": "abc123",
                         "props": {"q": "my secret query", "q_len": 15,
                                   "families": ["line", "free text here"],
                                   "email": "x@example.com"}}, local=False)
    assert row["props"] == {"q_len": 15, "families": ["line"]}
    assert "secret" not in capsys.readouterr().out


def test_unknown_events_are_refused():
    assert events.record({"event": "dataset_uploaded", "props": {"rows": [[1, 2]]}},
                         local=False) is None


# --------------------------------------------------------------------------- #
# the API
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def client():
    import app
    return app.app.test_client()


def test_search_page_state_is_in_the_url(client):
    html = client.get("/?q=line&family=line&sort=name").get_data(as_text=True)
    assert 'value="line" checked' in html or "value=\"line\"\n" in html or "checked" in html
    assert "Clear all" in html


def test_api_search_and_suggest(client):
    res = client.get("/api/search?q=map").get_json()
    assert res["total"] == 2
    assert client.get("/api/suggest?q=lin").get_json()["groups"]


def test_api_recommend_and_prepare(client):
    body = {"columns": ["Month", "Cat", "Rev"],
            "rows": [["2024-01", "A", 1], ["2024-02", "A", 2], ["2024-03", "A", 3],
                     ["2024-01", "B", 2], ["2024-02", "B", 3], ["2024-03", "B", 5]]}
    r = client.post("/api/recommend", json=body).get_json()
    assert r["ok"] and r["recommendations"]
    p = client.post("/api/prepare/story-311-boroughs", json=body).get_json()
    assert p["ok"] and p["grid"]["columns"] == ["Month", "Cat", "Rev"]


def test_api_recommend_refuses_oversized_tables(client):
    body = {"columns": ["a"], "rows": [[i] for i in range(6000)]}
    r = client.post("/api/recommend", json=body)
    assert r.status_code == 400 and "5,000" in r.get_json()["problem"]


def test_quick_look_and_workspace_similar(client):
    assert client.get("/quick/CHT-77B304").status_code == 200
    html = client.get("/workspace/CHT-77B304").get_data(as_text=True)
    assert "Similar charts" in html


# --------------------------------------------------------------------------- #
# review findings, 2026-11-02 -- each one reproduced first, then fixed
# --------------------------------------------------------------------------- #
def test_many_conflicting_filters_do_not_explode():
    """Recovery once re-ran search per filter, recursively: 6 filters took 21 s."""
    import time
    t = time.time()
    res = search.search("map", filters={"family": ["bar", "line"], "style": ["minimal"],
                                        "feature": ["horizontal", "stacked"],
                                        "intent": ["ranking"]})
    assert res["total"] == 0 and res["recovery"]["actions"]
    assert time.time() - t < 1.0


def test_unknown_filter_values_are_ignored():
    assert search.clean_filters({"family": ["x1", "line", "line"], "bogus": ["a"],
                                 "style": [1, None]}) == {"family": ["line"]}


def test_column_switch_keeps_the_reshape():
    """Switching a column after a reshape once failed with 'not enough columns'."""
    months = [f"2024-{m:02d}" for m in range(1, 13)]
    df = frame({"Month": months, "Year": ["2024"] * 12, "Apples": range(12),
                "Pears": range(3, 15), "Plums": range(5, 17)})
    for cid in ("story-stock-ownership", "story-311-boroughs", "story-stocks-vs-mood"):
        first = recommend.prepare_for(cid, df)
        assert first["ok"] and any(s["kind"] == "reshape" for s in first["steps"])
        mapping = {m["role"]: m["column"] for m in first["mapping"]}
        time_role = next(m["role"] for m in first["mapping"] if m["type"] == "time")
        mapping[time_role] = "Year"
        again = recommend.prepare_for(cid, df, mapping)
        assert again["ok"], (cid, again.get("problem"))
        assert any(s["kind"] == "reshape" for s in again["steps"])


def test_after_a_reshape_one_measure_can_still_be_chosen():
    df = frame({"Month": MONTHS, "Apples": range(12), "Pears": range(3, 15)})
    first = recommend.prepare_for("story-311-boroughs", df)
    measure = next(m for m in first["mapping"] if m["type"] == "measure")
    assert {"Apples", "Pears"} <= set(measure["alternatives"])


def test_rerank_orders_without_drawing(monkeypatch):
    import chartgen
    r = recommend.recommend(long_revenue())
    calls = []
    monkeypatch.setattr(chartgen, "state", lambda *a, **k: calls.append(1))
    order = recommend.rank(r["compat"], "where is revenue growth coming from")
    assert not calls
    assert search._ix().by_id[order["recommendations"][0]]["families"][0] == "stacked_area"


def test_each_template_is_drawn_once_per_recommendation(monkeypatch):
    import chartgen
    real, calls = chartgen.state, []

    def counting(*a, **k):
        calls.append(a[0])
        return real(*a, **k)

    monkeypatch.setattr(chartgen, "state", counting)
    r = recommend.recommend(long_revenue())
    assert len(calls) == len(set(calls)), "a template was drawn twice"
    assert sum(1 for x in r["recommendations"] if x.get("figure")) == 3


def test_no_bundle_still_finds_every_template(monkeypatch):
    monkeypatch.setattr(bundle, "template", lambda c: None)
    monkeypatch.setattr(bundle, "available", lambda: False)
    missing = [c for c in catalog.ORDER if search.template_source(c) is None]
    assert not missing, missing


@pytest.mark.parametrize("url,body", [
    ("/api/events", b"[1]"), ("/api/events", b'{"event":[]}'),
    ("/api/events", b'{"event":"zero_results","props":"mode"}'),
    ("/api/events", b'{"event":"zero_results","props":{"results":Infinity}}'),
    ("/api/recommend", b"[1]"), ("/api/recommend", b'{"columns":["a"],"rows":5}'),
    ("/api/recommend", b'{"columns":["a"],"rows":[5,6]}'), ("/api/recommend", b"not json"),
    ("/api/prepare/story-311-boroughs",
     b'{"columns":["a","b"],"rows":[["x",1]],"mapping":{"borough":["a"]}}'),
    ("/api/rerank", b"[1]"), ("/api/rerank", b'{"compat":{"CHT-77B304":"a"}}'),
    ("/api/render/CHT-77B304", b'{"columns":"x","rows":5}'), ("/api/parse", b"[1]"),
])
def test_malformed_bodies_are_not_server_errors(client, url, body):
    r = client.post(url, data=body, content_type="application/json")
    assert r.status_code < 500, (url, body, r.status_code)


def test_rerank_endpoint(client):
    body = {"columns": ["Month", "Cat", "Rev"],
            "rows": [["2024-01", "A", 1], ["2024-02", "A", 2], ["2024-03", "A", 3],
                     ["2024-01", "B", 2], ["2024-02", "B", 3], ["2024-03", "B", 5]]}
    r = client.post("/api/recommend", json=body).get_json()
    rr = client.post("/api/rerank", json={"compat": r["compat"], "q": ""}).get_json()
    assert rr["recommendations"] == [x["id"] for x in r["recommendations"]]


def test_developer_view_survives_search_links(client):
    html = client.get("/?q=map&family=choropleth&dev=1").get_data(as_text=True)
    chip = html[html.find('class="chip"'):][:300]
    assert "dev=1" in chip


# --------------------------------------------------------------------------- #
# the card: a story's lead number, and what a chart needs
# --------------------------------------------------------------------------- #
def _demo(chartid):
    from demo_data import demo_frame
    return demo_frame(chartid)


@pytest.mark.parametrize("chartid", ["story-sp500-year", "story-subway-recovery"])
def test_headline_change_is_the_datas_own(chartid):
    """Recomputed from the story data, not from the template: the card can't drift."""
    h = search._ix().by_id[chartid]["headline"]
    d = _demo(chartid)
    t, v = pd.to_datetime(d.iloc[:, 0]), pd.to_numeric(d.iloc[:, 1])
    order = t.sort_values().index
    t, v = t[order], v[order]
    cutoff = t.iloc[-1] - pd.DateOffset(years=1)
    before = v[t <= cutoff]
    # Measured from the last point a year back -- or, when the data starts just
    # after that (a non-trading anniversary), from its first point.
    ref = before.iloc[-1] if len(before) else v.iloc[0]
    assert h["value"] == f"{(v.iloc[-1] / ref - 1) * 100:+.1f}%"
    assert t.iloc[0] <= cutoff + pd.Timedelta(days=7), "the data reaches back a year"
    assert h["label"] == f"over a year, to {t.iloc[-1]:%b. %-d, %Y}"
    assert h["provenance"] == "verified"


def test_headline_bar_is_the_largest_printed_value():
    h = search._ix().by_id["story-311-week"]["headline"]
    d = _demo("story-311-week")
    top = d.loc[pd.to_numeric(d.iloc[:, 1]).idxmax()]
    assert h["value"] == f"{float(top.iloc[1]):,.0f}"
    assert h["label"] == f"{top.iloc[0]}, the largest of {len(d)}"


@pytest.mark.parametrize("chartid", [
    "story-stocks-vs-mood",    # prints end values, but they mean nothing without "= 100"
    "story-nfl-home-states",   # prints no number at all
    "CHT-77B304",              # labelled bars, but sample data has no story to lead with
])
def test_no_headline_unless_the_chart_prints_one_that_stands_alone(chartid):
    assert search._ix().by_id[chartid]["headline"] is None


def test_headline_reads_the_figure_not_the_template():
    fig = {"layout": {"title": {"text": "<b>T</b> <span>Jan. 5, 2026</span> "
                                         "<span style='x'>−4.0% ↓</span>"}}, "data": []}
    h = search_index.headline(fig, {"story": True, "constants": {"CHANGE_SINCE": "ytd"}})
    assert (h["value"], h["label"], h["direction"]) == ("-4.0%", "this year, to Jan. 5, 2026", "down")
    assert search_index.headline(fig, {"story": False}) is None
    # Data that starts well inside the window is not "over a year".
    short = {**fig, "data": [{"type": "scatter", "x": ["2025-10-01", "2026-01-05"]}]}
    h = search_index.headline(short, {"story": True, "constants": {"CHANGE_SINCE": "1y"}})
    assert h["label"] == "since Oct. 1, 2025, to Jan. 5, 2026"
    unlabelled = {"layout": {}, "data": [{"type": "bar", "x": ["a", "b"], "y": [1, 2]}]}
    assert search_index.headline(unlabelled, {"story": True}) is None


def _card_html(html, chartid):
    card = html[html.find(f'data-id="{chartid}"'):]
    return card[:card.find("</article>")]


def test_cards_show_the_lead_number(client):
    html = client.get("/").get_data(as_text=True)
    by = search._ix().by_id
    assert f"<b>{by['story-sp500-year']['headline']['value']}</b>" in html
    assert f"<b>{by['story-311-week']['headline']['value']}</b>" in html
    assert html.count('class="lead-stat"') == sum(1 for d in by.values() if d.get("headline"))


def test_cards_are_short_and_quick_look_holds_the_rest(client):
    """A card invites and identifies; choosing happens in Quick look."""
    html = client.get("/").get_data(as_text=True)
    for cid in ("story-311-week", "CHT-77B304"):
        card = _card_html(html, cid)
        assert catalog.entry(cid)["name"] in card and catalog.entry(cid)["form"] in card
        assert "Design adapted from" in card                         # PRD R16
        for gone in ('class="job"', 'class="tag"', 'class="card-cta"', "needs"):
            assert gone not in card, gone
    q = client.get("/quick/story-311-week").get_data(as_text=True)
    assert catalog.entry("story-311-week")["job"] in q
    assert "What it needs" in q and "Design adapted from" in q
