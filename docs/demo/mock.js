// Demo harness: runs the real ui/app.js against a mocked API (no AWS, no login) for README screenshots.
// Loaded before app.js. Scene is chosen with ?scene=question|selected|reveal|end|generate&step=N.
"use strict";
window.QGEN = { region: "us-east-1", apiUrl: "https://demo.invalid", clientId: "demo" };
sessionStorage.setItem("qgen.tokens", JSON.stringify({ access: "demo", refresh: "demo", exp: Date.now() + 36e5, username: "demo" }));
localStorage.setItem("qgen.roundSize", "10");
localStorage.setItem("qgen.roundMode", "first");
const _theme = new URLSearchParams(location.search).get("theme");
if (_theme) document.documentElement.dataset.theme = _theme;   // ?theme=dark for screenshots

const DEMO_TOPICS = [
  "agents", "chunking", "customization", "data-processing", "evaluation", "guardrails", "identity-access",
  "inference-cost", "integration-compute", "logging-monitoring", "retrieval-levers", "sagemaker", "vector-stores",
].map((id) => ({ id, title: id.replace(/-/g, " ").replace(/^./, (c) => c.toUpperCase()), group: "Cheat sheet" }));

// Keep the shuffle deterministic so screenshots are reproducible.
let seed = 7;
Math.random = () => ((seed = (seed * 16807) % 2147483647) - 1) / 2147483646;

window.fetch = async (url, opts = {}) => {
  const u = new URL(url), m = (opts.method || "GET").toUpperCase();
  let body = {};
  if (u.pathname === "/topics") body = DEMO_TOPICS;
  else if (u.pathname === "/questions") body = u.searchParams.get("topic") === "guardrails" ? window.DEMO_QUESTIONS : [];
  else if (u.pathname === "/progress") body = m === "GET" ? {} : { ok: true };
  else if (u.pathname === "/generate") body = { id: "demo-run" };
  else if (u.pathname === "/status") body = { status: "RUNNING" };
  return { ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)) };
};
