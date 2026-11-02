/*
 * Discovery funnel events. See gallery/events.py for what is accepted and why.
 *
 * Sends what search understood, never what was typed; the shape of a dataset,
 * never its contents. Nothing at all when Do Not Track or Global Privacy Control
 * is on. The session id is random, per tab, and never leaves sessionStorage
 * except as this id.
 */
(function () {
  "use strict";

  function store(k, v) {
    try {
      if (v === undefined) return sessionStorage.getItem(k);
      sessionStorage.setItem(k, v);
    } catch (e) { /* private mode: events still send, unlinked */ }
    return null;
  }

  const off = navigator.doNotTrack === "1" || window.doNotTrack === "1" ||
              navigator.globalPrivacyControl === true;

  let sid = store("chartgen.sid");
  if (!sid) {
    sid = Math.random().toString(36).slice(2, 12) + Date.now().toString(36);
    store("chartgen.sid", sid);
  }
  // Time to first successful chart is measured from the session's first page.
  if (!store("chartgen.t0")) store("chartgen.t0", String(Date.now()));

  function track(event, props) {
    if (off) return;
    const body = JSON.stringify({ event: event, props: props || {}, sid: sid });
    try {
      if (navigator.sendBeacon &&
          navigator.sendBeacon("/api/events", new Blob([body], { type: "application/json" }))) return;
    } catch (e) { /* fall through */ }
    fetch("/api/events", { method: "POST", body: body, keepalive: true,
                           headers: { "Content-Type": "application/json" } }).catch(() => {});
  }

  // Only taxonomy keys and counts: the server drops anything else anyway.
  function queryProps(u, extra) {
    u = u || {};
    const pick = (xs) => (xs || []).map((x) => x.key).filter(Boolean);
    return Object.assign({
      mode: u.mode,
      q_len: (u.q || "").length,
      q_words: (u.q || "").trim() ? u.q.trim().split(/\s+/).length : 0,
      families: pick(u.families),
      intents: pick((u.intents || []).filter((i) => i.weight >= 0.6)),
      styles: pick(u.styles),
      features: pick(u.features),
      corrected: (u.corrections || []).length > 0,
    }, extra || {});
  }

  function sinceStart() {
    const t0 = +store("chartgen.t0");
    return t0 ? Date.now() - t0 : undefined;
  }

  window.ChartGenTrack = { track: track, queryProps: queryProps, sinceStart: sinceStart, store: store };
})();
