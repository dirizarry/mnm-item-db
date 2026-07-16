/* Market match review UI.
 * Consumes window.MNM_MARKET_REVIEW (from review-data.js, built by mine_market.py).
 * Confirming an alias / skip POSTs to market_review_server.py when it's running;
 * otherwise the action is recorded locally and exported as JSON to paste in.
 */
(function () {
  "use strict";
  const API = "/api/market-review";
  const bundle = (window.MNM_MARKET_REVIEW && window.MNM_MARKET_REVIEW.queue) || [];
  const state = { active: null, resolved: {}, apiUp: false };

  const $ = (id) => document.getElementById(id);
  const el = {
    empty: $("mr-empty"), root: $("mr-root"), list: $("mr-list"), count: $("mr-count"),
    phrase: $("mr-phrase"), meta: $("mr-meta"), suggestions: $("mr-suggestions"),
    examples: $("mr-examples"), manualInput: $("mr-manual-input"),
    manualConfirm: $("mr-manual-confirm"), skip: $("mr-skip"), log: $("mr-log"),
    apiStatus: $("mr-api-status"), datalist: $("mr-item-list"),
  };

  function showLog(msg, ok) {
    el.log.textContent = msg;
    el.log.className = "mr-log " + (ok ? "ok" : "err");
    el.log.classList.remove("hidden");
  }

  async function checkApi() {
    try {
      const r = await fetch(API + "/status");
      if (!r.ok) throw new Error();
      const j = await r.json();
      state.apiUp = true;
      el.apiStatus.textContent = "Match API connected — aliases save to " + (j.aliases_path || "data/item_aliases.json");
      el.apiStatus.className = "mr-api-status mr-api-on";
      // populate datalist with catalog names for manual entry autocomplete
      (j.items || []).forEach((name) => {
        const o = document.createElement("option"); o.value = name; el.datalist.appendChild(o);
      });
    } catch (e) {
      state.apiUp = false;
      el.apiStatus.textContent = "Match API offline — run `python market_review_server.py`. Decisions are queued for export.";
      el.apiStatus.className = "mr-api-status mr-api-off";
    }
  }

  function renderList() {
    el.list.innerHTML = "";
    const pending = bundle.filter((e) => !state.resolved[e.phrase]);
    el.count.textContent = pending.length + " / " + bundle.length + " pending";
    if (!bundle.length) { el.empty.classList.remove("hidden"); return; }
    el.root.classList.remove("hidden");
    bundle.forEach((entry, i) => {
      const li = document.createElement("li");
      li.dataset.idx = i;
      const resolved = state.resolved[entry.phrase];
      if (resolved) li.classList.add("resolved");
      if (state.active === i) li.classList.add("active");
      li.innerHTML = '<span>' + escapeHtml(entry.phrase) + '</span><span class="mr-seen">' +
        (resolved ? "✓ " + escapeHtml(resolved) : "×" + entry.seen) + "</span>";
      li.addEventListener("click", () => selectEntry(i));
      el.list.appendChild(li);
    });
  }

  function selectEntry(i) {
    state.active = i;
    const e = bundle[i];
    el.phrase.textContent = e.phrase;
    el.meta.textContent = e.type + " · seen " + e.seen + "× · sellers: " + (e.sellers || []).join(", ");
    el.log.classList.add("hidden");
    el.manualInput.value = "";
    el.suggestions.innerHTML = "";
    (e.suggestions || []).forEach((s) => {
      const b = document.createElement("button");
      b.className = "mr-btn mr-suggest"; b.textContent = s;
      b.addEventListener("click", () => confirmAlias(e.phrase, s));
      el.suggestions.appendChild(b);
    });
    el.examples.innerHTML = "";
    (e.examples || []).forEach((ex) => {
      const li = document.createElement("li"); li.textContent = ex; el.examples.appendChild(li);
    });
    renderList();
  }

  async function post(path, body) {
    const r = await fetch(API + path, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    if (!r.ok) throw new Error("HTTP " + r.status);
    return r.json();
  }

  async function confirmAlias(phrase, item) {
    if (!item) { showLog("Pick or type an item first.", false); return; }
    try {
      if (state.apiUp) await post("/alias", { phrase: phrase, item: item });
      state.resolved[phrase] = item;
      showLog((state.apiUp ? "Saved alias: " : "Queued alias: ") + '"' + phrase + '" → ' + item, true);
      renderList();
      advance();
    } catch (e) { showLog("Failed to save: " + e.message, false); }
  }

  async function skip(phrase) {
    try {
      if (state.apiUp) await post("/skip", { phrase: phrase });
      state.resolved[phrase] = "(skipped)";
      showLog('Skipped "' + phrase + '"', true);
      renderList();
      advance();
    } catch (e) { showLog("Failed to skip: " + e.message, false); }
  }

  function advance() {
    const next = bundle.findIndex((e, i) => i > state.active && !state.resolved[e.phrase]);
    if (next !== -1) selectEntry(next);
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  }

  el.manualConfirm.addEventListener("click", () => {
    if (state.active === null) return;
    confirmAlias(bundle[state.active].phrase, el.manualInput.value.trim());
  });
  el.skip.addEventListener("click", () => {
    if (state.active === null) return;
    skip(bundle[state.active].phrase);
  });

  checkApi().finally(() => {
    renderList();
    if (bundle.length) selectEntry(0);
  });
})();
