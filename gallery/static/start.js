/*
 * Start with data: paste or upload, see what the table is, and the charts that
 * already drew it.
 *
 * The dataset lives in this tab (sessionStorage "chartgen.data") and goes with the
 * person into whichever chart they choose -- the workspace reads it from there
 * and asks the server to arrange it for that template. Nothing is stored server-
 * side; the analytics event carries the table's shape and nothing else.
 */
(function () {
  "use strict";
  const T = window.ChartGenTrack || { track() {}, store() {}, queryProps: () => ({}) };
  const $ = (id) => document.getElementById(id);
  const el = {
    form: $("data-form"), paste: $("paste"), file: $("file"), header: $("header"),
    goal: $("goal"), err: $("data-err"), summary: $("data-summary"),
    profile: $("profile"), cols: $("profile-cols"), facts: $("profile-facts"),
    goals: $("profile-goals"), recs: $("recs"), list: $("rec-list"), more: $("rec-more"),
    lede: $("recs-lede"), unserved: $("unserved"), status: $("rec-status"), go: $("go"),
  };
  const MAX_BYTES = 2000000;
  let data = null;          // {columns, kinds, rows, header, text, source}
  let ctrl = null;
  let seq = 0;
  let last = null;          // the last /api/recommend answer, re-ranked for a new goal
  // The header box is the server's guess until the person touches it; after
  // that it is their decision, and every parse honours it.
  let headerTouched = false;
  function headerChoice() { return headerTouched ? el.header.checked : null; }

  // Back to the search the person came from, if they came from one.
  const lastSearch = T.store("chartgen.search");
  if (lastSearch) { $("back-link").href = "/?" + lastSearch; $("back-link").textContent = "← Back to results"; }

  // ----------------------------------------------------------- reading ---
  function parse(text, header, source) {
    showErr(null);
    return fetch("/api/parse", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: text, header: header }),
    }).then((r) => r.json()).then((res) => {
      if (!res.ok) { showErr(res.problem); return null; }
      data = { columns: res.grid.columns, kinds: res.grid.kinds, rows: res.grid.rows,
               header: res.header, text: text, source: source };
      el.header.checked = res.header;
      save();
      const kinds = {};
      data.kinds.forEach((k) => { kinds[k] = (kinds[k] || 0) + 1; });
      T.track("data_provided", { rows: data.rows.length, columns: data.columns.length,
                                 kinds: kinds, source: source });
      return data;
    }).catch(() => { showErr("That couldn’t be read. Check your connection and try again."); return null; });
  }

  function save() {
    try {
      sessionStorage.setItem("chartgen.data", JSON.stringify({
        columns: data.columns, kinds: data.kinds, rows: data.rows, header: data.header,
        source: data.source, text: data.text && data.text.length < 400000 ? data.text : null }));
    } catch (e) { /* too big for sessionStorage: it still works on this page */ }
  }

  el.form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const text = el.paste.value.trim();
    // A table carried over from a chart, with nothing new pasted: use it as it is.
    if (!text && data && !data.text) { run(); return; }
    if (!text) { showErr("Paste some rows first, or choose a file."); el.paste.focus(); return; }
    parse(text, headerChoice(), data && data.source === "csv" && data.text === text ? "csv" : "paste")
      .then((d) => d && run());
  });

  el.file.addEventListener("change", () => {
    const f = el.file.files[0];
    if (!f) return;
    if (f.size > MAX_BYTES) {
      showErr("That file is " + Math.round(f.size / 1e6) + " MB. This tool reads up to 2 MB — " +
              "summarise it first, or choose a slice.");
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      el.paste.value = String(reader.result);
      parse(el.paste.value, headerChoice(), "csv").then((d) => d && run());
    };
    reader.onerror = () => showErr("That file couldn’t be read.");
    reader.readAsText(f);
  });

  el.header.addEventListener("change", () => {
    headerTouched = true;
    // Re-read the original text with the new choice. A table carried over from a
    // chart has no original text to re-read; the choice applies to the next paste.
    if (!data || !data.text) return;
    parse(data.text, el.header.checked, data.source).then((d) => d && run());
  });

  $("example").addEventListener("click", () => {
    const ex = JSON.parse($("example-data").textContent);
    el.paste.value = ex.text;
    headerTouched = false;
    parse(ex.text, true, "example").then((d) => d && run());
  });

  // A goal changes the order, not what drew: re-rank what is already here.
  let goalTimer = null;
  let rankCtrl = null;
  el.goal.addEventListener("input", () => {
    clearTimeout(goalTimer);
    if (last) goalTimer = setTimeout(rerank, 300);
  });

  function rerank() {
    if (!last) return;
    if (rankCtrl) rankCtrl.abort();
    rankCtrl = new AbortController();
    fetch("/api/rerank", {
      method: "POST", signal: rankCtrl.signal, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ compat: last.compat, q: el.goal.value.trim() }),
    }).then((r) => r.json()).then((res) => {
      if (!res.ok || !last) return;
      const byId = {};
      last.recommendations.concat(last.others).forEach((r) => { byId[r.id] = r; });
      const view = Object.assign({}, last, {
        recommendations: res.recommendations.map((id) => byId[id]).filter(Boolean),
        others: res.others.map((id) => byId[id]).filter(Boolean),
      });
      renderRecs(view, true);
    }).catch(() => {});
  }

  // ------------------------------------------------------- recommending ---
  function run() {
    if (!data) return;
    if (ctrl) ctrl.abort();
    ctrl = new AbortController();
    const mine = ++seq;
    el.go.disabled = true;
    el.go.textContent = "Checking each chart…";
    el.status.textContent = "Checking which charts can draw your data.";
    fetch("/api/recommend", {
      method: "POST", signal: ctrl.signal, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ columns: data.columns, rows: data.rows, q: el.goal.value.trim() }),
    }).then((r) => r.json()).then((res) => {
      if (mine !== seq) return;
      if (!res.ok) { showErr(res.problem); return; }
      last = res;
      renderProfile(res.profile);
      renderRecs(res);
    }).catch((e) => {
      if (e.name !== "AbortError") showErr("Suggestions didn’t load. Try again in a moment.");
    }).finally(() => {
      if (mine !== seq) return;
      el.go.disabled = false;
      el.go.textContent = "Suggest charts";
    });
  }

  const SEMANTIC = {
    date: (c) => "Dates" + (c.granularity ? ", " + c.granularity : ""),
    year: () => "Years",
    period: (c) => (c.granularity === "quarterly" ? "Quarters" : "Months"),
    measure: (c) => "Numbers" + (c.stats && c.stats.negatives ? ", some negative" : ""),
    category: (c) => "Groups · " + c.unique + " distinct",
    boolean: () => "Yes / no",
    state: () => "U.S. states",
    identifier: () => "An id — not charted",
    text: () => "Free text — not charted",
  };

  function renderProfile(p) {
    el.profile.hidden = false;
    el.summary.textContent = p.rows + (p.rows === 1 ? " row" : " rows") + " · " +
      p.columns.length + (p.columns.length === 1 ? " column" : " columns");
    el.cols.innerHTML = p.columns.map((c) =>
      '<li class="pcol ' + esc(c.role || "") + '"><span class="pcol-n">' + esc(c.name) + "</span>" +
      '<span class="pcol-k">' + esc((SEMANTIC[c.semantic] || (() => c.kind))(c)) + "</span>" +
      (c.missing ? '<span class="pcol-m">' + c.missing + " empty</span>" : "") +
      '<span class="pcol-e" title="Examples">' + esc(c.examples.join(", ")) + "</span></li>").join("");
    el.facts.innerHTML = (p.facts || []).map((f) => '<p class="note info">' + esc(f) + "</p>").join("");
    el.goals.innerHTML = p.goals.length
      ? "<h4>It could show</h4><ul class=\"goals\">" + p.goals.slice(0, 4).map((g) =>
          "<li><b>" + esc(label(g.intent)) + "</b> — " + esc(g.why) + "</li>").join("") + "</ul>"
      : "";
  }

  const INTENT = { change: "Change over time", comparison: "Compare values",
    ranking: "Rank from top to bottom", distribution: "Spread of values",
    relationship: "Relationship between measures", part_to_whole: "Parts of a whole",
    geographic: "Patterns on a map", deviation: "Above or below a reference",
    before_after: "Before and after", target: "Progress against a target" };
  function label(k) { return INTENT[k] || k; }

  function renderRecs(res, reranked) {
    el.recs.hidden = false;
    const recs = res.recommendations;
    const n = { ready: 0, changed: 0, check: 0 };
    recs.forEach((r) => { n[r.status] = (n[r.status] || 0) + 1; });
    el.lede.textContent = recs.length
      ? recs.length + (recs.length === 1 ? " chart drew" : " charts drew") +
        " your data. Best fit first" + (el.goal.value.trim() ? ", for what you want to show." : ".")
      : "None of the charts in the library could draw this table as it is.";
    el.status.textContent = el.lede.textContent;
    el.unserved.innerHTML = (res.unserved || []).map((u) =>
      '<div class="banner soft">Your data looks suited to <b>' + esc(u.label.toLowerCase()) + "</b>" +
      (u.families.length ? " — " + esc(u.families.join(" or ").toLowerCase()) : "") +
      " — and the library has no template for that yet." + "</div>").join("");

    el.list.innerHTML = recs.map((r, i) => recCard(r, i)).join("") || emptyHelp(res);
    drawFigures(recs);

    const others = res.others || [];
    el.more.innerHTML =
      (others.length ? '<details class="panel details"><summary>Also drew with your data (' +
        others.length + ")</summary><div class=\"details-body\"><ul class=\"alt-list\">" +
        others.map((r) => '<li><a href="' + useHref(r.id) + '" data-rec="' + esc(r.id) +
          '" data-status="' + esc(r.status) + '" data-pos="99">' + esc(r.title) + "</a> <span class=\"muted\">" +
          esc(r.form || "") + "</span></li>").join("") + "</ul></div></details>" : "") +
      (res.failed.length ? '<details class="panel details"><summary>Fit on paper, but didn’t draw (' +
        res.failed.length + ")</summary><div class=\"details-body\"><ul class=\"alt-list\">" +
        res.failed.map((r) => "<li><b>" + esc(r.title) + "</b> — " + esc(r.reason) + "</li>").join("") +
        "</ul></div></details>" : "") +
      (res.unfit.length ? '<details class="panel details"><summary>Not a fit for this data (' +
        res.unfit.length + ")</summary><div class=\"details-body\"><ul class=\"alt-list\">" +
        res.unfit.map((r) => "<li><b>" + esc(r.title) + "</b> — " + esc(r.reason) + "</li>").join("") +
        "</ul></div></details>" : "");

    if (reranked) return;               // the same charts, re-ordered: not a new showing
    T.track("recommendations_shown", {
      count: recs.length, ready: n.ready || 0, changed: (n.changed || 0) + (n.check || 0),
      failed: res.failed.length, unfit: res.unfit.length,
      goals: (res.profile.goals || []).slice(0, 3).map((g) => g.intent) });
  }

  function emptyHelp(res) {
    return '<div class="empty-state"><h2>Nothing drew this table yet</h2>' +
      "<p>Charts need at least one column of groups, dates or U.S. states, and one column of " +
      "numbers. Check that the first row holds column names, or add a column that says what " +
      "each row is.</p><p><a href=\"/\">Browse all charts</a></p></div>";
  }

  function useHref(id) { return "/workspace/" + encodeURIComponent(id) + "?data=session&from=start"; }

  function recCard(r, i) {
    const pill = { ready: "ok", changed: "warn", check: "warn" }[r.status] || "warn";
    const steps = (r.steps || []).filter((s) => s.kind !== "unused");
    const unused = (r.steps || []).find((s) => s.kind === "unused");
    return '<article class="rec">' +
      '<div class="rec-shot" data-fig="' + i + '">' +
        (r.preview ? '<img src="' + esc(r.preview) + '" alt="' + esc(r.title) + ' with sample data" loading="lazy">' +
          '<span class="rec-sample">Sample data — open it to see yours</span>' : "") +
      "</div>" +
      '<div class="rec-body">' +
        '<p class="rec-status"><span class="pill ' + pill + '">' + esc(r.status_label) + "</span></p>" +
        "<h3>" + esc(r.title) + '</h3><p class="form">' + esc(r.form || "") + "</p>" +
        (r.why ? '<p class="rec-why"><b>Why it fits:</b> ' + esc(r.why) + "</p>" : "") +
        (r.see ? '<p class="rec-see"><b>You’d see:</b> ' + esc(r.see) + "</p>" : "") +
        (steps.length ? '<ul class="rec-steps">' + steps.map((s) =>
          "<li" + (s.confirm ? ' class="confirm"' : "") + ">" + esc(s.text) +
          (s.confirm ? " <i>Check this is right.</i>" : "") + "</li>").join("") + "</ul>" : "") +
        (r.ambiguous && r.ambiguous.length ? '<p class="rec-check">' + r.ambiguous.map((a) =>
          "Uses <b>" + esc(a.chosen) + "</b> for " + esc(a.label) + " — you can switch to <b>" +
          esc(a.other) + "</b> in the chart.").join(" ") + "</p>" : "") +
        (r.notes || []).map((x) => '<p class="missing">' + esc(cap(x)) + "</p>").join("") +
        '<details class="rec-map"><summary>Which columns it uses</summary><ul>' +
          (r.mapping || []).map((m) => "<li><span>" + esc(m.label) + "</span> ← <b>" + esc(m.column) +
            "</b></li>").join("") + "</ul>" +
          (unused ? '<p class="panel-note">' + esc(unused.text) + "</p>" : "") + "</details>" +
        '<p class="rec-cta"><a class="btn" href="' + useHref(r.id) + '" data-rec="' + esc(r.id) +
          '" data-status="' + esc(r.status) + '" data-pos="' + (i + 1) + '">Use this chart</a></p>' +
      "</div></article>";
  }

  function cap(s) { return s ? s[0].toUpperCase() + s.slice(1) : s; }

  // The person's own data, drawn, for the first few -- loaded only when needed.
  let plotly = null;
  function drawFigures(recs) {
    const withFig = recs.map((r, i) => [r, i]).filter(([r]) => r.figure);
    if (!withFig.length) return;
    plotly = plotly || new Promise((resolve) => {
      if (window.Plotly) return resolve(window.Plotly);
      const s = document.createElement("script");
      s.src = window.PLOTLY_SRC;
      s.onload = () => { Plotly.setPlotConfig({ topojsonURL: "/vendor/topojson/" }); resolve(window.Plotly); };
      document.head.appendChild(s);
    });
    plotly.then((P) => withFig.forEach(([r, i]) => {
      const box = el.list.querySelector('[data-fig="' + i + '"]');
      if (!box) return;
      const layout = JSON.parse(JSON.stringify(r.figure.layout || {}));
      delete layout.width;
      layout.height = 300;
      layout.autosize = true;
      box.innerHTML = "";
      box.setAttribute("role", "img");
      box.setAttribute("aria-label", r.title + ", drawn with your data");
      P.newPlot(box, r.figure.data, layout, { staticPlot: true, responsive: true, displayModeBar: false });
    }));
  }

  document.addEventListener("click", (ev) => {
    const a = ev.target.closest("a[data-rec]");
    if (!a) return;
    T.track("recommended_selected", { template: a.dataset.rec, position: +a.dataset.pos || 0,
                                      status: a.dataset.status });
  });

  function showErr(msg) {
    el.err.hidden = !msg;
    el.err.textContent = msg || "";
  }

  function esc(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  // Arriving with data already in this tab (from the workspace, or Back): use it.
  try {
    const saved = JSON.parse(sessionStorage.getItem("chartgen.data") || "null");
    if (saved && saved.columns) {
      data = Object.assign({}, saved);
      el.header.checked = saved.header !== false;
      if (saved.text) {
        el.paste.value = saved.text;
      } else {
        // Carried over from a chart: the table itself, not text to re-read.
        // Rebuilding a paste from it would lose rows and quoting, so it is used
        // as it is, and anything pasted here replaces it.
        data.text = null;
        el.paste.value = "";
        el.paste.placeholder = "Using the table from your chart (" + saved.rows.length +
          (saved.rows.length === 1 ? " row" : " rows") + ", " + saved.columns.length +
          " columns). Paste here to replace it.";
      }
      run();
    }
  } catch (e) { /* nothing saved */ }
})();
