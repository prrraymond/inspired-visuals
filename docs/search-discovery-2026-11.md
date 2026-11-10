# Search and discovery — 2026-11

Three ways into the library: browse by **look**, **describe** what to show, or
**start with data**. All three use one retrieval and ranking service, and every
path ends in the existing workspace.

## 1. What was there

| | |
|---|---|
| App | Flask (`gallery/app.py`), deployed to Vercel from the frozen `gallery/bundle/` — no Notion, Supabase or network on the request path |
| Usable templates | **17**: 11 stories + 6 basic shapes. Product copy (name, form, job, traits, needs) authored in `gallery/catalog.py` |
| Reference library | **746** Notion rows; 740 at `1. Intake`, 6 with code. `Standard`, `Subplot`, `Time Series`, `Multi-color series` are unset on all 746 (defaults, not data); `Description`, `Theme`, `Chart notes`, `Data contract` empty everywhere |
| Template requirements | Verified: each template's roles are its demo frame's columns, the same frame `check_against_demo` checks a paste against. Binding is by position |
| Data in | Paste → `/api/parse` → grid in the browser; no mapping UI; no CSV upload in the workspace |
| Search, analytics | None |

The `Asset note` / `Asset name` of a template's source chart describe that chart's
**subject** (COVID cases, SAT scores). They are deliberately not search text: a
search for "covid" must not return a stock-ownership template.

## 2. Decisions

1. **Index the 17 usable templates only.** The 746 references are other people's
   published charts, not templates; offering them as results would lead people to
   things they cannot make. They feed an offline coverage report instead
   (`docs/search-coverage.md`).
2. **Provenance on every tag.** `verified` (measured on the rendered demo figure,
   read from the demo contract, or human-reviewed) · `authored` (catalog copy) ·
   `inferred` (rule over evidence, with confidence) · unknown = absent.
3. **No embeddings, no AI on the request path.** With 17 documents, taxonomy-driven
   concept expansion is deterministic, free and testable. The ranking has a slot
   for a semantic component when the catalog outgrows synonyms.
4. **Compatibility is proven by drawing.** Static rules choose and arrange columns;
   only a template that then **rendered the person's table** is called ready.
5. **The URL is the state.** Results are server-rendered HTML fragments, so one card
   template serves first load, live updates and no-JS.

## 3. The search document (`gallery/search_index.py` → `gallery/bundle/search_index.json`)

| Field | Source | Provenance |
|---|---|---|
| `id`, `title`, `form`, `description`, `traits`, `needs_text` | catalog | authored |
| `family`, `families` (with parents: diverging_bar → bar) | trace type, orientation, stacking, panel count on the rendered demo | verified |
| `features` — time series, several series, panels, horizontal/vertical, stacked, labels on data, reference lines, map | figure + roles | verified (shares: authored) |
| `styles` — minimal, colourful, editorial, annotated, highlight | rules over measured colours/legend/labels, attribution, traits | inferred + evidence + confidence |
| `intents` — 12-intent taxonomy, many per template | data shape (strongest), family purposes **gated on the columns that serve them**, authored text | inferred + evidence + confidence |
| `roles`, `shape`, `needs` | demo frame | verified |
| `headline` — stories only: the number the chart leads with (a change printed in the title, or the largest labelled bar), shown on the card | read off the rendered demo figure; absent when the chart prints none that stands alone | verified |
| `guidance` — designed-for ranges (categories, series, panels, parts) | authored | labelled as guidance, never a hard limit |
| `readiness` | renders with its own demo? template present? | verified |
| `completeness` | name, description, needs, preview, credit, review | computed |
| `added` | git history of `bundle/templates/` | real dates or none |
| `source` | catalog template, adapted-from chart, Notion status/viz types | as recorded |

`source_hash` covers the catalog, templates, taxonomy, builder and review file. The
app checks it on load and rebuilds live if the frozen index is stale (≈1 s).

**Review**: `gallery/search_review.json` — per template, `add` / `remove` per group.
A reviewed tag becomes verified. A measured tag cannot be removed. Nothing in review
can make a template compatible with anyone's data.

## 4. Ranking (`gallery/search.py`)

```
score = w_lex·lexical + w_con·concept + w_int·intent + w_data·compat + w_q·quality
```

| Mode | lexical | concept | intent | data | quality |
|---|---:|---:|---:|---:|---:|
| explore (looks) | .40 | .35 | .10 | 0 | .15 |
| describe (purpose) | .15 | .15 | .55 | 0 | .15 |
| data | .05 | .05 | .25 | .55 | .10 |

- **lexical** BM25F over title/form/family/job/traits/labels/designer; stemming,
  prefixes ("choro"), typo correction toward library + taxonomy vocabulary (1 edit
  ≤7 letters, 2 beyond), designer aliases ("NYT").
- **concept** families (with parents), styles, features named in the query, via
  aliases ("bar graph" = "bar chart"; "multiple charts in one layout" = small multiples).
- **intent** phrase patterns and keywords → weighted intents; a leading imperative
  ("Highlight the difference…") is not read as a style.
- **quality** usable now, has a preview, metadata completeness. No popularity.
- Mode is inferred (purpose words and no form/style → describe) or set by `?mode=`.
- **Hard rules, not penalties**: unready templates sort after every ready one and say
  why; results that lack something asked for are a separate "Partly matching" group
  that says what each lacks; data-first excludes anything the data cannot fill.
- Guidance mismatch ("20 categories" vs designed for ≤12) demotes ×0.75 and says so.
- Zero results recover: name the missing family, name unknown words, offer
  "remove filter" / "clear filters" / reduced query (each pre-counted), and offer
  alternatives only for purposes the library actually serves.

## 5. Start with data (`gallery/profiling.py`, `gallery/recommend.py`)

1. **Profile** — per column: date (with granularity), year, month/quarter names,
   U.S. state codes/names, category, boolean, identifier, free text, measure
   (negatives, share-like); missing, unique, cardinality class. Table: long vs wide,
   duplicate keys, shares summing to 100, then **goals** with reasons ("Revenue
   changes over Month for each Product category").
2. **Fit** each template's verified roles; category slots score against guidance.
3. **Prepare** and name every change: reorder, wide→long reshape, years→dates, state
   names→codes, add up / average duplicates (said as such, marked *check this*).
4. **Verify** by rendering. Status: *Ready with your data* · *Ready after a small
   change* · *Check which columns it uses* (ambiguous) · *Didn't draw* (with reason)
   · *Not a fit* (with the missing role).
5. **Rank** through `search.search(mode="data")`; an optional "what do you want to
   show" reorders. Templates sharing a template and settings are collapsed. Goals
   no template serves are stated ("suited to spread of values — no template yet").

Workspace hand-off: the table stays in `sessionStorage` and goes to
`/api/prepare/<id>` (the same arrangement that was verified). The workspace shows the
arrangement with a column picker per role, gives the chart a neutral title from the
person's column names, and carries the data to similar charts.

## 6. Instrumentation (`gallery/events.py`, `gallery/static/track.js`)

Events: search submitted, zero results, results viewed, suggestion selected, filter
applied, template previewed / selected, similar selected, data provided,
recommendations shown, recommended selected, recommendation changed, mapping
changed, render attempted / succeeded / failed.

Privacy, enforced server-side: allow-listed events and properties only; queries
arrive as **taxonomy keys + length**, never text; datasets as **counts by kind**,
never names or values; random per-tab session id, no cookie; nothing sent under DNT
or GPC. Sink: stdout (Vercel logs) and, locally, `gallery/cache/events.jsonl`.

`python3 Scripts/discovery_funnel.py [file|-]` → search→selection, selection→render,
zero-result rate, reformulation rate, data-first acceptance, time to first chart.

## 7. Performance and accessibility

Measured locally on the bundle:

| | median |
|---|---|
| `/api/suggest` | 6 ms, ~1 KB |
| `/api/search` (natural-language) | 7 ms |
| results fragment | 26 ms, ~25 KB HTML |
| quick look | 4 ms |
| `/api/recommend`, 48 rows | 0.66 s |
| `/api/recommend`, 5,000 rows (the maximum) | 1.5 s — was 22 s, see §9 |
| `/api/rerank` (a stated goal, after recommending) | 6 ms — re-orders what drew, draws nothing |

- Typing: suggestions debounced 90 ms with a per-prefix cache; results 280 ms with
  `replaceState`; Enter/filters `pushState`. Every fetch aborts its predecessor and
  drops out-of-order responses.
- Thumbnails `loading=lazy`, sized; Plotly loads on the start page only when a live
  figure is shown; live figures only for the top 3 and ≤2,000 rows.
- Paging (`page`, `offset/limit`) exists; 24 per page.
- ARIA 1.2 combobox; filters are `details`/`fieldset` with labelled checkboxes;
  result count in a polite live region; quick look is a modal `dialog` that takes
  focus and returns it; focus is restored after every re-render; visible
  `:focus-visible` outline; works as a plain GET form with scripting off.
- Checked in Chromium at 1280 px and 390 px: no sideways scroll on any page.

## 8. Tests

- `pytest tests/test_discovery.py` — 81: index freshness and provenance; every query
  in the brief; synonyms, typos, partial words; filters/facets; zero results; absent
  features; not-ready templates; autocomplete; similarity honesty; profiling;
  verified recommendations; high cardinality; reshape; ambiguous mapping and
  override; reorder; years; state names; single measure; stated goal; neutral
  captions; 5,000-row latency; event privacy; API; and one test per review finding
  (§9a), including 13 malformed request bodies.
- `python3 tests/discovery_flow.py` (server on :5111) — 43 browser checks: three
  journeys, keyboard only, recovery, data carried across charts, mapping, 390 px,
  and the client-side review fixes.
- `python3 tests/deploy_check.py` — 18: the app served from only the files a
  deployment ships, including every discovery route.

## 9. Changed outside discovery

`gallery/stories/templates/line_headline.py` (and its two frozen copies): with the
area filled to zero, a series far from zero produced one gridline per small step —
458 `add_hline` calls, 21 s for a 28-row table, in the workspace too. Steps are now
widened only when there would be more than 12 lines. Both stories' demo figures are
byte-identical to before.

## 9a. Code review fixes (2026-11-02)

Each reproduced before fixing, each with a regression test.

| Finding | Fix |
|---|---|
| Zero-result recovery re-ran search per filter, recursively — 6 conflicting filters took 21 s | Recovery's trial searches never recover; filter values outside the taxonomy are dropped (`clean_filters`); 62 ms |
| A column switch after a wide→long reshape always failed | The reshape is kept unless the person picks one of their own number columns for the measure; those columns are offered in the picker |
| `/api/events`, `/api/recommend`, `/api/prepare` (and the existing `/api/render`) answered malformed bodies with 500 | One body check (`_json_body`, `_grid`); events validate types and survive `Infinity` |
| Start page rebuilt a carried-over table as 200 unquoted rows, then saved that over the original | A carried-over table is used as is; only a new paste replaces it |
| Start page ignored an unticked header box | Once touched, the box is the person's decision on every parse |
| Data pasted on a chart page did not travel to similar charts | Links are rewritten whenever the saved table changes |
| Developer view dropped on the first search | Kept in every URL the page and server write |
| Top recommendations drawn twice; every goal keystroke re-drew everything | One render per template; goals re-rank via `/api/rerank` |
| Starters (11 searches) on every page view; `entries.json` parsed twice per card; demo CSVs loaded per card | Starters cached per index; entries cached per file version; demo data only for developer view |
| Without a bundle, the library listed nothing | Templates resolve from the bundle, else the story template, else the preview cache |

Five findings are in changes that were already uncommitted before this work and are
not part of the app or the deploy (`Scripts/generate_base_code.py`,
`Scripts/nfl_weekly_report_v3.py`, `.gitignore`); they are reported, not changed.

## 10. Limitations

- **17 templates.** The coverage report is the honest picture: no table (64
  references), scatter (20), heatmap (16), dumbbell (15), waffle (14), or simple
  horizontal bar — so "horizontal ranking" can only return partial matches.
- Style and intent tags are **inferred and unreviewed**; `search_review.json` is empty.
- Six basic templates still have placeholder designer credits.
- Data-first handles one table, ≤5,000 rows; no pivot (long → two columns), no
  filtering, no date parsing beyond what pandas reads; month names without years are
  groups, not dates.
- Indexed lines divide by a zero first value (numpy warning; the template draws).
- An empty subtitle/source shows the template's own placeholder text.
- `tests/acceptance_flow.py` check 1 expects 6 previews; the library has shown 17
  since 1f8cdbb. Pre-existing; not changed here.
- No real usage yet, so no ranking signal from behaviour.

## 11. Next, in order

1. Review the inferred tags for the 17 templates (≈30 minutes in `search_review.json`).
2. Build from the coverage gaps, weighted by zero-result searches once events
   accumulate: horizontal ranked bar, table, scatter, dumbbell, heatmap.
3. Fill the six placeholder credits.
4. Pivot support (long data → two-value templates) and a duplicate-handling choice
   (sum / average / latest) in the mapping panel.
5. Once there are ~100+ templates or weeks of zero-result logs: evaluate an offline
   embedding for query → intent, behind the existing `semantic` slot, and image
   similarity for "Similar charts". Not before.
