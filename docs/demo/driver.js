// Drives app.js into the scene requested in the URL, using the app's own functions (they are page globals).
"use strict";
(async () => {
  const p = new URLSearchParams(location.search);
  const scene = p.get("scene") || "question", step = Number(p.get("step") || 0);
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  document.querySelector(".byline").textContent = "Drafted by us.anthropic.claude-opus-5-5 · reviewed blind by us.openai.gpt-6.2-astra";
  while (!document.querySelector("#topics button")) await wait(20);
  await selectTopic("guardrails");
  const cur = () => state.order[state.idx];
  const wrong = (q) => ["A", "B", "C", "D"].find((l) => l !== q.answer);

  if (scene === "state") {
    // ?scene=state&q=N&sel=L&reveal=1&hov=opt-B|check|next  -> one frame of the cursor animation
    for (let i = 0; i < Number(p.get("q") || 0); i++) { pick(cur().answer); check(); next(); }
    const sel = p.get("sel");
    if (sel) pick(sel === "key" ? cur().answer : sel === "wrong" ? wrong(cur()) : sel);
    if (p.get("reveal") === "1") check();
    const target = (h) => h && (h.startsWith("opt-") ? document.querySelector(`.opt[data-letter="${h.slice(4)}"]`)
      : h === "check" ? $("check-btn") : h === "next" ? $("next-btn") : null);
    const hov = target(p.get("hov") === "opt-key" ? "opt-" + cur().answer : p.get("hov") === "opt-wrong" ? "opt-" + wrong(cur()) : p.get("hov"));
    if (hov) hov.classList.add("hov");
    const r = (el) => { const b = el.getBoundingClientRect(); return [b.left, b.top, b.width, b.height]; };
    const rects = { stem: r($("q-stem")), check: r($("check-btn")), next: r($("next-btn")), expl: r($("q-reveal")), key: cur().answer, wrong: wrong(cur()) };
    for (const b of document.querySelectorAll(".opt")) rects["opt-" + b.dataset.letter] = r(b);
    const pre = document.createElement("pre"); pre.id = "rects"; pre.hidden = true; pre.textContent = JSON.stringify(rects); document.body.appendChild(pre);
  } else if (scene === "share") {
    // ?scene=share&reveal=1  -> exposes the copy-as-text and copy-as-PNG output for checking
    if (p.get("reveal") === "1") { pick(wrong(cur())); check(); }
    const blob = await questionPng(); const url = await new Promise((r) => { const f = new FileReader(); f.onload = () => r(f.result); f.readAsDataURL(blob); });
    for (const [id, v] of [["share-txt", questionText()], ["share-png", url]]) { const pre = document.createElement("pre"); pre.id = id; pre.hidden = true; pre.textContent = v; document.body.appendChild(pre); }
  } else if (scene === "end") {
    state.order.forEach((q, i) => { pick(i === 2 ? wrong(q) : q.answer); check(); next(); });
  } else if (scene === "generate") {
    const log = $("gen-log");
    const add = (cls, text) => { const li = document.createElement("li"); li.className = cls; li.textContent = text; log.appendChild(li); };
    add("run", "guardrails ×3 — working 24s");
    add("ok", "vector-stores — 3/3 kept, 1 rewrite, 41s");
    add("ok", "chunking — 2/2 kept, 0 rewrites, 27s");
    pick(cur().answer);
  } else {
    for (let i = 0; i < Math.floor(step / 3); i++) { pick(cur().answer); check(); next(); }   // gif: advance questions
    const phase = scene === "question" ? 0 : scene === "selected" ? 1 : scene === "reveal" ? 2 : step % 3;
    if (phase >= 1) pick(p.get("right") === "0" ? wrong(cur()) : cur().answer);
    if (phase >= 2) check();
  }
  document.body.dataset.ready = "1";
})();
