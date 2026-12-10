// Practice booklet. Cognito (USER_PASSWORD_AUTH) -> HTTP API with JWT authorizer. Endpoints come from config.js (written by scripts/deploy.sh).
// All model-generated text is inserted with textContent, never innerHTML.
"use strict";

const CFG = {
  api: window.QGEN.apiUrl,
  cognito: `https://cognito-idp.${window.QGEN.region}.amazonaws.com/`,
  clientId: window.QGEN.clientId,
};
const $ = (id) => document.getElementById(id);
const LETTERS = ["A", "B", "C", "D", "E", "F", "G"];
const TOPIC_TITLES = {};

// ---------- auth ----------
const session = {
  get: () => JSON.parse(sessionStorage.getItem("qgen.tokens") || "null"),
  set: (t) => sessionStorage.setItem("qgen.tokens", JSON.stringify(t)),
  clear: () => sessionStorage.removeItem("qgen.tokens"),
};

async function cognito(target, body) {
  const r = await fetch(CFG.cognito, {
    method: "POST",
    headers: { "Content-Type": "application/x-amz-json-1.1", "X-Amz-Target": "AWSCognitoIdentityProviderService." + target },
    body: JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.message || data.__type || "Sign-in failed");
  return data;
}

function saveAuth(res, username, refreshFallback) {
  const a = res.AuthenticationResult;
  session.set({
    access: a.AccessToken,
    refresh: a.RefreshToken || refreshFallback,
    exp: Date.now() + (a.ExpiresIn - 60) * 1000,
    username,
  });
}

let pendingChallenge = null;

async function login(ev) {
  ev.preventDefault();
  const username = $("username").value.trim();
  const password = $("password").value;
  $("login-err").textContent = "";
  $("login-btn").disabled = true;
  try {
    if (pendingChallenge) {
      const newpw = $("newpw").value;
      if (!newpw) throw new Error("Enter a new password.");
      const res = await cognito("RespondToAuthChallenge", {
        ClientId: CFG.clientId, ChallengeName: "NEW_PASSWORD_REQUIRED", Session: pendingChallenge,
        ChallengeResponses: { USERNAME: username, NEW_PASSWORD: newpw },
      });
      pendingChallenge = null;
      saveAuth(res, username);
    } else {
      const res = await cognito("InitiateAuth", {
        AuthFlow: "USER_PASSWORD_AUTH", ClientId: CFG.clientId,
        AuthParameters: { USERNAME: username, PASSWORD: password },
      });
      if (res.ChallengeName === "NEW_PASSWORD_REQUIRED") {
        pendingChallenge = res.Session;
        $("newpw-wrap").classList.remove("hidden");
        $("login-btn").textContent = "Set password & sign in";
        $("newpw").focus();
        return;
      }
      if (res.ChallengeName) throw new Error("Unsupported challenge: " + res.ChallengeName);
      saveAuth(res, username);
    }
    $("password").value = ""; $("newpw").value = "";
    start();
  } catch (e) {
    $("login-err").textContent = e.message;
  } finally {
    $("login-btn").disabled = false;
  }
}

async function accessToken() {
  const t = session.get();
  if (!t) throw new Error("signed out");
  if (Date.now() < t.exp) return t.access;
  const res = await cognito("InitiateAuth", {
    AuthFlow: "REFRESH_TOKEN_AUTH", ClientId: CFG.clientId, AuthParameters: { REFRESH_TOKEN: t.refresh },
  });
  saveAuth(res, t.username, t.refresh);
  return session.get().access;
}

async function api(path, opts = {}) {
  let token;
  try { token = await accessToken(); } catch { signOut(); throw new Error("Signed out"); }
  const r = await fetch(CFG.api + path, {
    ...opts,
    headers: { Authorization: "Bearer " + token, ...(opts.body ? { "Content-Type": "application/json" } : {}) },
  });
  if (r.status === 401) { signOut(); throw new Error("Session expired"); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || data.message || "HTTP " + r.status);
  return data;
}

function signOut() {
  session.clear();
  $("main-view").classList.add("hidden");
  $("logout").classList.add("hidden");
  $("login-view").classList.remove("hidden");
  $("username").focus();
}

// ---------- quiz state ----------
// A round is a slice of the bank: unseen first, then last-missed, then least-seen.
// Per-user history is stored server-side (DynamoDB via /progress), keyed by the caller's verified token.
const state = { topic: null, bank: [], order: [], idx: 0, picked: null, checked: false,
  missed: [], rDone: 0, rCorrect: 0, ended: true, sDone: 0, sCorrect: 0 };

function shuffle(a) {
  for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; }
  return a;
}

const hist = {
  cache: {},
  async load(topic) { this.cache = (await api("/progress?topic=" + encodeURIComponent(topic))) || {}; },
  all() { return this.cache; },
  get(id) { return this.cache[id]; },
  record(topic, id, ok) {
    const e = this.cache[id] || { seen: 0, wrong: false };
    e.seen++; e.wrong = !ok; this.cache[id] = e;
    api("/progress", { method: "POST", body: JSON.stringify({ topic, id, correct: ok }) })
      .then(() => syncNote(""))
      .catch((err) => syncNote("Progress not saved: " + err.message));
  },
  async reset(topic) {
    const r = await api("/progress" + (topic ? "?topic=" + encodeURIComponent(topic) : ""), { method: "DELETE" });
    this.cache = {};
    return r.deleted;
  },
};

function syncNote(msg) { $("sync-note").textContent = msg; }

async function resetProgress(all) {
  const what = all ? "ALL topics" : `the "${state.topic}" topic`;
  if (!confirm(`Reset your progress for ${what}? Seen/missed history is deleted; questions stay in the bank.`)) return;
  try {
    const n = await hist.reset(all ? null : state.topic);
    syncNote(`Progress reset (${n} record${n === 1 ? "" : "s"} deleted).`);
    state.sDone = 0; state.sCorrect = 0;
    updateStats();
    startRound(buildRound());
  } catch (e) { syncNote("Reset failed: " + e.message); }
}

function roundSize() { const v = $("round-size").value; return v === "all" ? Infinity : Number(v); }

// Modes: "first" = unseen, then missed, then least-seen · "unseen" = never seen only · "missed" = last answer wrong only
function buildRound() {
  const h = hist.all();
  const unseen = shuffle(state.bank.filter((q) => !h[q.id]));
  const missed = shuffle(state.bank.filter((q) => h[q.id]?.wrong));
  const rest = shuffle(state.bank.filter((q) => h[q.id] && !h[q.id].wrong)).sort((a, b) => h[a.id].seen - h[b.id].seen);
  const pool = { first: [...unseen, ...missed, ...rest], unseen, missed }[$("round-mode").value] || unseen;
  return pool.slice(0, roundSize());
}

function startRound(order) {
  Object.assign(state, { order, idx: 0, missed: [], rDone: 0, rCorrect: 0, ended: order.length === 0 });
  renderQuestion();
}

async function loadTopics() {
  const topics = await api("/topics");
  const nav = $("topics");
  nav.replaceChildren();
  let group = null, row = null;
  for (const t of topics) {
    TOPIC_TITLES[t.id] = t.title;
    if (t.group !== group) {
      group = t.group;
      row = document.createElement("div"); row.className = "topic-group";
      const lab = document.createElement("span"); lab.className = "topic-group-label";
      lab.textContent = group;
      row.appendChild(lab); nav.appendChild(row);
    }
    const b = document.createElement("button");
    b.type = "button"; b.dataset.id = t.id; b.title = t.title; b.setAttribute("aria-pressed", "false");
    b.textContent = t.group === "Archetypes" ? t.title.split(":")[0] : t.id; // "A01 · Managed RAG"
    b.addEventListener("click", () => selectTopic(t.id));
    row.appendChild(b);
  }
}

async function selectTopic(topic, merge = false) {
  state.topic = topic;
  for (const b of $("topics").querySelectorAll("button")) b.setAttribute("aria-pressed", String(b.dataset.id === topic));
  $("topic-title").textContent = TOPIC_TITLES[topic] || topic.replace(/-/g, " ");
  $("form-id").textContent = topic.slice(0, 3).toUpperCase() + "-" + new Date().toISOString().slice(5, 10).replace("-", "");
  $("gen-btn").disabled = false;
  const [items] = await Promise.all([api("/questions?topic=" + encodeURIComponent(topic)), hist.load(topic)]);
  if (merge) {
    const known = new Set(state.bank.map((q) => q.id));
    state.bank.push(...items.filter((q) => !known.has(q.id)));
    updateStats();
    if (state.ended) startRound(buildRound()); // idle or on the end card: new questions start a round
    return;
  }
  state.bank = items; state.sDone = 0; state.sCorrect = 0;
  updateStats();
  startRound(buildRound());
}

function updateStats() {
  const h = hist.all();
  $("stat-bank").textContent = state.bank.length;
  $("stat-done").textContent = state.bank.filter((q) => h[q.id]).length;
  $("stat-score").textContent = state.sDone ? Math.round((100 * state.sCorrect) / state.sDone) + "%" : "—";
}

function renderQuestion() {
  const has = state.bank.length > 0;
  const atEnd = has && (state.ended || state.idx >= state.order.length);
  state.ended = !has || atEnd;
  $("q-empty").classList.toggle("hidden", has);
  $("q-end").classList.toggle("hidden", !atEnd);
  $("q-body").classList.toggle("hidden", !has || atEnd);
  if (!has) return;
  if (atEnd) return showEnd();
  const q = state.order[state.idx];
  state.picked = new Set(); state.checked = false;
  const need = q.answer.split(",").length;

  const seen = hist.get(q.id);
  $("q-num").textContent = `Q ${String(state.idx + 1).padStart(2, "0")} / ${String(state.order.length).padStart(2, "0")}`
    + (seen ? (seen.wrong ? " · missed before" : " · seen before") : " · new");
  $("q-stamp").textContent = q.source === "bank" ? `Bank · ${q.bankId}`
    : `Reviewed · ${q.judgeScore}/10` + (q.attempts > 1 ? ` · rev ${q.attempts}` : "");
  $("q-stamp").classList.toggle("bank", q.source === "bank");
  $("q-stem").textContent = q.stem;
  $("q-choose").textContent = need > 1 ? `Choose ${need}` : "";
  const ol = $("q-options");
  ol.replaceChildren();
  for (const L of LETTERS.filter((x) => x in q.options)) {
    const li = document.createElement("li");
    const btn = document.createElement("button");
    btn.type = "button"; btn.className = "opt"; btn.dataset.letter = L;
    const bub = document.createElement("span"); bub.className = "bubble"; bub.textContent = L;
    const txt = document.createElement("span"); txt.textContent = q.options[L];
    btn.append(bub, txt);
    btn.addEventListener("click", () => pick(L));
    li.appendChild(btn); ol.appendChild(li);
  }
  $("q-reveal").classList.add("hidden");
  $("check-btn").disabled = true;
  $("check-btn").classList.remove("hidden");
}

function pick(L) {
  if (state.checked) return;
  const q = state.order[state.idx];
  if (!(L in q.options)) return;
  const need = q.answer.split(",").length;
  if (need === 1) state.picked = new Set([L]);
  else if (state.picked.has(L)) state.picked.delete(L);
  else if (state.picked.size < need) state.picked.add(L);
  for (const b of $("q-options").querySelectorAll(".opt")) b.classList.toggle("sel", state.picked.has(b.dataset.letter));
  $("check-btn").disabled = state.picked.size !== need;
}

function check() {
  const q = state.order[state.idx];
  const key = q.answer.split(",");
  if (state.checked || state.picked.size !== key.length) return;
  const marked = [...state.picked].sort().join(",");
  const ok = marked === [...key].sort().join(",");
  state.checked = true;
  state.rDone++; state.sDone++;
  if (ok) { state.rCorrect++; state.sCorrect++; } else state.missed.push(q);
  hist.record(state.topic, q.id, ok);
  for (const b of $("q-options").querySelectorAll(".opt")) {
    b.disabled = true;
    if (key.includes(b.dataset.letter)) b.classList.add("right");
    else if (state.picked.has(b.dataset.letter)) b.classList.add("wrong");
  }
  const v = $("q-verdict");
  v.textContent = ok ? `Correct — ${key.join(" + ")}` : `Not quite — you marked ${marked.replace(/,/g, " + ")}, key is ${key.join(" + ")}`;
  v.className = "verdict " + (ok ? "ok" : "bad");
  $("q-expl").textContent = q.explanation;
  $("q-reveal").classList.remove("hidden");
  $("check-btn").classList.add("hidden");
  updateStats();
}

function next() { state.idx++; renderQuestion(); }

function endRound() { state.ended = true; renderQuestion(); }

function showEnd() {
  const h = hist.all();
  const unseen = state.bank.filter((q) => !h[q.id]).length;
  const n = state.missed.length;
  const mode = $("round-mode").value;
  const missedLeft = state.bank.filter((q) => h[q.id]?.wrong).length;
  $("q-end").querySelector(".big").textContent = state.order.length ? "End of round." : "Nothing to ask.";
  $("end-score").textContent = state.rDone ? `${state.rCorrect} / ${state.rDone}` : "—";
  const empty = !state.order.length && (mode === "unseen" ? "No unseen questions left: generate more, or switch to “Unseen first”. "
    : mode === "missed" ? "No missed questions to retry. " : "");
  $("end-note").textContent = (empty || (state.rDone === 0 ? "Nothing answered this round. " : n ? `${n} missed this round. ` : "Clean sheet. "))
    + `${unseen} unseen · ${missedLeft} missed in this topic.`;
  $("retry-btn").classList.toggle("hidden", n === 0);
}

// ---------- generation ----------
async function generate() {
  const topic = state.topic;
  const count = Number($("gen-count").value);
  const btn = $("gen-btn");
  btn.disabled = true;
  const li = document.createElement("li");
  li.className = "run";
  li.textContent = `${topic} ×${count} — drafting & reviewing`;
  $("gen-log").prepend(li);
  try {
    const { id } = await api("/generate", { method: "POST", body: JSON.stringify({ topic, count }) });
    const t0 = Date.now();
    for (;;) {
      await new Promise((r) => setTimeout(r, 5000));
      const s = await api("/status?id=" + encodeURIComponent(id));
      const secs = Math.round((Date.now() - t0) / 1000);
      if (s.status === "RUNNING") { li.textContent = `${topic} ×${count} — working ${secs}s`; continue; }
      li.classList.remove("run");
      if (s.status !== "SUCCEEDED") { li.className = "bad"; li.textContent = `${topic} — ${s.status.toLowerCase()} after ${secs}s`; break; }
      const res = s.output.results || [];
      const saved = res.filter((r) => r.status === "saved").length;
      const retries = res.reduce((n, r) => n + (r.attempts - 1), 0);
      li.className = saved ? "ok" : "bad";
      li.textContent = `${topic} — ${saved}/${res.length} kept, ${retries} rewrite${retries === 1 ? "" : "s"}, ${secs}s`;
      if (state.topic === topic) await selectTopic(topic, true);
      break;
    }
  } catch (e) {
    li.className = "bad"; li.textContent = `${topic} — ${e.message}`;
  } finally {
    btn.disabled = !state.topic;
  }
}

// ---------- boot ----------
function start() {
  const t = session.get();
  if (!t) return signOut();
  $("login-view").classList.add("hidden");
  $("main-view").classList.remove("hidden");
  $("logout").classList.remove("hidden");
  $("who").textContent = "(" + t.username + ")";
  loadTopics().catch((e) => alert(e.message));
}

document.addEventListener("keydown", (e) => {
  if ($("main-view").classList.contains("hidden") || ["SELECT", "INPUT"].includes(e.target.tagName)) return;
  if (e.key === "Enter" && e.target.tagName === "BUTTON" && !e.target.classList.contains("opt")) return; // the button handles it
  const k = e.key.toUpperCase();
  if ($("q-body").classList.contains("hidden")) return;
  if (LETTERS.includes(k)) pick(k);
  else if (e.key === "Enter") { state.checked ? next() : check(); }
});

$("login-form").addEventListener("submit", login);
$("logout").addEventListener("click", signOut);
$("check-btn").addEventListener("click", check);
$("next-btn").addEventListener("click", next);
$("gen-btn").addEventListener("click", generate);
$("retry-btn").addEventListener("click", () => startRound(shuffle([...state.missed])));
$("restart-btn").addEventListener("click", () => startRound(buildRound()));
$("end-btn").addEventListener("click", endRound);
$("reset-topic").addEventListener("click", () => resetProgress(false));
$("reset-all").addEventListener("click", () => resetProgress(true));
$("round-size").value = localStorage.getItem("qgen.roundSize") || "10";
$("round-size").addEventListener("change", (e) => localStorage.setItem("qgen.roundSize", e.target.value));
$("round-mode").value = localStorage.getItem("qgen.roundMode") || "first";
$("round-mode").addEventListener("change", (e) => {
  localStorage.setItem("qgen.roundMode", e.target.value);
  if (state.topic && (state.ended || state.rDone === 0)) startRound(buildRound()); // apply now unless mid-round
});
start();
