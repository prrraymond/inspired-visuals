/*
 * The library page: search as you type, filters, and quick look.
 *
 * The URL is the state. Every change -- a query, a filter, a sort -- becomes a
 * query string, and the results below the search box are fetched as HTML from the
 * same route that rendered the page, so there is one card template and a reload
 * or a shared link shows exactly what was on screen. With scripting off the page
 * is a plain GET form and still works.
 *
 * Requests are race-safe: each results fetch aborts the one before it, and a
 * response that arrives out of order is dropped by sequence number.
 */
(function () {
  "use strict";
  document.documentElement.classList.add("js");

  const T = window.ChartGenTrack || { track() {}, queryProps: () => ({}), store() {} };
  const form = document.getElementById("search-form");
  const input = document.getElementById("q");
  const list = document.getElementById("suggest");
  const region = document.getElementById("results-region");
  const dialog = document.getElementById("quick");
  const quickBody = document.getElementById("quick-body");

  // ------------------------------------------------------------- state ---
  // Developer view is part of the page's state like any filter: read once, and
  // carried into every URL this page writes, so a search never switches it off.
  const DEV = new URLSearchParams(location.search).get("dev") === "1";

  function currentParams() {
    const p = new URLSearchParams();
    const q = input.value.trim();
    if (q) p.set("q", q);
    document.querySelectorAll('input[type=checkbox][form="search-form"]:checked').forEach((cb) => {
      p.append(cb.name, cb.value);
    });
    const sort = document.getElementById("sort");
    if (sort && sort.value !== "relevance") p.set("sort", sort.value);
    const mode = form.querySelector('input[name="mode"]');
    if (mode) p.set("mode", mode.value);
    if (DEV) p.set("dev", "1");
    return p;
  }

  function meta() {
    const el = region.querySelector("#res-meta");
    try { return el ? JSON.parse(el.textContent) : null; } catch (e) { return null; }
  }

  // ----------------------------------------------------------- results ---
  let seq = 0;
  let ctrl = null;

  function load(params, how, why) {
    // Any load supersedes a reload still pending from typing. Picking a
    // suggestion with the keyboard used to leave one queued; it fired after the
    // person had moved on, re-rendered the results under them and took their
    // focus with it.
    clearTimeout(typingTimer);
    const qs = params.toString();
    const url = "/" + (qs ? "?" + qs : "");
    if (how === "push" && url !== location.pathname + location.search) history.pushState(null, "", url);
    else if (how === "replace") history.replaceState(null, "", url);
    T.store("chartgen.search", qs);

    if (ctrl) ctrl.abort();
    ctrl = new AbortController();
    const mine = ++seq;
    region.setAttribute("aria-busy", "true");
    region.classList.add("loading");
    return fetch("/?" + (qs ? qs + "&" : "") + "partial=1", { signal: ctrl.signal })
      .then((r) => { if (!r.ok) throw new Error("HTTP " + r.status); return r.text(); })
      .then((html) => {
        if (mine !== seq) return;              // a later request already answered
        const open = openPopover();
        const focus = focusKey();
        region.innerHTML = html;
        if (open) reopen(open);
        restoreFocus(focus);
        const m = meta();
        if (m && why) reportResults(m, why);
      })
      .catch((e) => {
        if (e.name === "AbortError" || mine !== seq) return;
        region.innerHTML = '<div class="banner bad"><strong>Search didn’t load.</strong> ' +
          'Check your connection and try again. <button class="btn tiny" type="button" ' +
          'data-retry>Retry</button></div>';
      })
      .finally(() => {
        if (mine !== seq) return;
        region.setAttribute("aria-busy", "false");
        region.classList.remove("loading");
      });
  }

  // Re-rendering the results must not throw a keyboard user back to the top of
  // the page: whatever control had focus gets it again in the new markup.
  function focusKey() {
    const a = document.activeElement;
    if (!a || !region.contains(a)) return null;
    if (a.matches("input[type=checkbox]")) return 'input[name="' + a.name + '"][value="' + a.value + '"]';
    if (a.id) return "#" + a.id;
    if (a.matches("summary")) {
      const d = a.closest("details.fpop");
      return d && d.dataset.group ? 'details[data-group="' + d.dataset.group + '"] > summary'
                                  : "details.fmore > summary";
    }
    return null;
  }
  function restoreFocus(sel) {
    if (!sel) return;
    const el = region.querySelector(sel);
    if (el) el.focus({ preventScroll: true });
  }

  function devOn() { return DEV; }

  // ------------------------------------------------------------ events ---
  function reportResults(m, why) {
    const qp = T.queryProps(m.query, { results: m.total, complete: m.complete, sort: m.sort,
                                       filters: m.filters });
    if (why === "submit") {
      const last = +T.store("chartgen.lastSearchAt") || 0;
      const picked = T.store("chartgen.pickedSince") === "1";
      qp.reformulation = Date.now() - last < 60000 && !picked && last > 0;
      T.store("chartgen.lastSearchAt", String(Date.now()));
      T.store("chartgen.pickedSince", "0");
      T.track("search_submitted", qp);
    }
    if (m.total === 0 && (m.query.q || (m.filters || []).length)) T.track("zero_results", qp);
    T.track("results_viewed", qp);
  }

  // -------------------------------------------------------- live typing ---
  let typingTimer = null;
  input.addEventListener("input", () => {
    clearTimeout(typingTimer);
    suggest(input.value);
    // Results follow the typing, quietly: replaceState, so Back is not a
    // keystroke-by-keystroke history.
    typingTimer = setTimeout(() => load(currentParams(), "replace", null), 280);
  });

  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    if (activeIndex >= 0 && options()[activeIndex]) { choose(options()[activeIndex]); return; }
    closeSuggest();
    clearTimeout(typingTimer);
    load(currentParams(), "push", "submit");
  });

  // Filters, sort: apply as soon as they change.
  region.addEventListener("change", (ev) => {
    const t = ev.target;
    if (t.matches('input[type=checkbox][form="search-form"]')) {
      T.track("filter_applied", { group: t.name, key: t.value, on: t.checked });
      load(currentParams(), "push", "filter");
    } else if (t.id === "sort") {
      load(currentParams(), "push", "sort");
    }
  });

  // Chips, recovery actions, "show more": links that change the search.
  region.addEventListener("click", (ev) => {
    const a = ev.target.closest("a.chip, a.chip-clear, a[data-more]");
    if (a && a.origin === location.origin && a.pathname === "/") {
      ev.preventDefault();
      const p = new URLSearchParams(a.search);
      input.value = p.get("q") || "";
      load(p, "push", "submit");
      return;
    }
    if (ev.target.closest("[data-retry]")) load(new URLSearchParams(location.search), null, null);
  });

  document.addEventListener("click", (ev) => {
    const s = ev.target.closest("a[data-starter]");
    if (s) {
      ev.preventDefault();
      input.value = s.dataset.starter;
      T.track("suggestion_selected", { kind: "starter", key: "starter", position: 0 });
      load(currentParams(), "push", "submit");
      return;
    }
    const sel = ev.target.closest("a[data-select]");
    if (sel) {
      T.store("chartgen.pickedSince", "1");
      T.track("template_selected", { template: sel.dataset.select, position: +sel.dataset.pos || 0,
                                     from: sel.dataset.from || "library" });
    }
  });

  window.addEventListener("popstate", () => {
    const p = new URLSearchParams(location.search);
    input.value = p.get("q") || "";
    load(p, null, null);
  });

  // ------------------------------------------------------ autocomplete ---
  // Deterministic and server-side: the taxonomy and the index, no model. Each
  // prefix is fetched once per page; the cache makes backspacing instant.
  const cache = new Map();
  let sugCtrl = null;
  let activeIndex = -1;
  let sugTimer = null;

  function options() { return Array.from(list.querySelectorAll("[role=option]")); }

  function suggest(text) {
    clearTimeout(sugTimer);
    sugTimer = setTimeout(() => {
      const key = text.trim().toLowerCase();
      if (cache.has(key)) { renderSuggest(cache.get(key)); return; }
      if (sugCtrl) sugCtrl.abort();
      sugCtrl = new AbortController();
      fetch("/api/suggest?q=" + encodeURIComponent(key), { signal: sugCtrl.signal })
        .then((r) => r.json())
        .then((res) => {
          cache.set(key, res);
          if (input.value.trim().toLowerCase() === key) renderSuggest(res);
        })
        .catch(() => {});
    }, 90);
  }

  function renderSuggest(res) {
    const groups = (res.groups || []).filter((g) => g.items.length);
    activeIndex = -1;
    if (!groups.length || document.activeElement !== input) { closeSuggest(); return; }
    let i = 0;
    list.innerHTML = (res.did_you_mean
      ? '<p class="sug-dym">Did you mean <b>' + esc(res.did_you_mean) + "</b>?</p>" : "") +
      groups.map((g) =>
        '<div role="group" aria-label="' + esc(g.label) + '"><p class="sug-h" aria-hidden="true">' +
        esc(g.label) + "</p>" +
        g.items.map((it) => {
          const id = "sug-" + (i++);
          const meta = it.kind === "template" ? (it.form || "")
            : it.note ? it.note : (it.count !== undefined ? it.count + (it.count === 1 ? " chart" : " charts") : "");
          return '<div role="option" id="' + id + '" class="sug' + (it.note ? " dim" : "") +
            '" aria-selected="false" data-item="' + esc(JSON.stringify(it)) + '">' +
            '<span class="sug-l">' + esc(it.label) + '</span><span class="sug-m">' +
            esc(meta) + "</span></div>";
        }).join("") + "</div>").join("");
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
  }

  function closeSuggest() {
    list.hidden = true;
    activeIndex = -1;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }

  function setActive(i) {
    const opts = options();
    if (!opts.length) return;
    activeIndex = (i + opts.length) % opts.length;
    opts.forEach((o, k) => o.setAttribute("aria-selected", k === activeIndex ? "true" : "false"));
    input.setAttribute("aria-activedescendant", opts[activeIndex].id);
    opts[activeIndex].scrollIntoView({ block: "nearest" });
  }

  function choose(opt) {
    const it = JSON.parse(opt.dataset.item);
    const pos = options().indexOf(opt);
    T.track("suggestion_selected", { kind: it.kind, key: it.key || it.id || it.kind, position: pos });
    closeSuggest();
    if (it.kind === "template") { openQuick(it.id, null, "suggest"); return; }
    if (it.kind === "intent" || it.kind === "style") {
      // A purpose or a look becomes a filter, and the half-typed word goes.
      const p = currentParams();
      p.delete("q");
      p.append(it.kind, it.key);
      if (DEV) p.set("dev", "1");
      input.value = "";
      load(p, "push", "submit");
      return;
    }
    input.value = it.q || it.label;
    load(currentParams(), "push", "submit");
  }

  input.addEventListener("keydown", (ev) => {
    if (ev.key === "ArrowDown") {
      ev.preventDefault();
      if (list.hidden) suggest(input.value); else setActive(activeIndex + 1);
    } else if (ev.key === "ArrowUp") {
      if (!list.hidden) { ev.preventDefault(); setActive(activeIndex - 1); }
    } else if (ev.key === "Escape") {
      if (!list.hidden) { ev.preventDefault(); closeSuggest(); }
      else if (input.value) { input.value = ""; load(currentParams(), "push", null); }
    }
  });
  input.addEventListener("focus", () => suggest(input.value));
  input.addEventListener("blur", () => setTimeout(closeSuggest, 150));
  list.addEventListener("mousedown", (ev) => {
    const opt = ev.target.closest("[role=option]");
    if (opt) { ev.preventDefault(); choose(opt); }
  });

  // ---------------------------------------------------------- popovers ---
  function openPopover() {
    const d = region.querySelector("details.fpop[open]");
    return d ? (d.dataset.group || "more") : null;
  }
  function reopen(group) {
    const d = group === "more" ? region.querySelector("details.fmore")
      : region.querySelector('details.fpop[data-group="' + group + '"]');
    if (d) d.open = true;
  }
  region.addEventListener("toggle", (ev) => {
    if (!ev.target.matches("details.fpop") || !ev.target.open) return;
    region.querySelectorAll("details.fpop[open]").forEach((d) => { if (d !== ev.target) d.open = false; });
  }, true);
  document.addEventListener("click", (ev) => {
    if (ev.target.closest("details.fpop")) return;
    region.querySelectorAll("details.fpop[open]").forEach((d) => { d.open = false; });
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape") return;
    const d = region.querySelector("details.fpop[open]");
    if (d) { d.open = false; d.querySelector("summary").focus(); }
  });

  // -------------------------------------------------------- quick look ---
  let returnFocus = null;
  let quickCtrl = null;

  function openQuick(id, from, via) {
    if (quickCtrl) quickCtrl.abort();
    quickCtrl = new AbortController();
    if (!dialog.open) returnFocus = document.activeElement;
    fetch("/quick/" + encodeURIComponent(id) + (devOn() ? "?dev=1" : ""), { signal: quickCtrl.signal })
      .then((r) => { if (!r.ok) throw new Error(); return r.text(); })
      .then((html) => {
        quickBody.innerHTML = html;
        if (hasData()) quickBody.querySelectorAll(".with-data").forEach((a) => { a.hidden = false; });
        if (!dialog.open) dialog.showModal();
        const h = quickBody.querySelector("#quick-title");
        if (h) { h.setAttribute("tabindex", "-1"); h.focus(); }
      })
      .catch(() => {});
    if (from) T.track("similar_selected", { template: id, from_template: from, position: 0 });
    else T.track("template_previewed", { template: id, position: 0, from: via || "card" });
  }

  function hasData() {
    try { return !!sessionStorage.getItem("chartgen.data"); } catch (e) { return false; }
  }

  document.addEventListener("click", (ev) => {
    const b = ev.target.closest("[data-quick]");
    if (b) { ev.preventDefault(); openQuick(b.dataset.quick, b.dataset.similarFrom || null); return; }
    if (ev.target.closest("[data-close]")) dialog.close();
  });
  dialog.addEventListener("click", (ev) => { if (ev.target === dialog) dialog.close(); });
  dialog.addEventListener("close", () => {
    if (returnFocus && document.contains(returnFocus)) returnFocus.focus();
  });

  // ---------------------------------------------------------------- util ---
  function esc(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  T.store("chartgen.search", location.search.replace(/^\?/, ""));
  const first = meta();
  if (first) reportResults(first, first.query && first.query.q ? "submit" : null);
})();
