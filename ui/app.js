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

// ---------- share: copy question as text / PNG (pre-answer: question only; post-answer: marks + key + explanation) ----------
function shareData() {
  const q = state.order[state.idx];
  const letters = LETTERS.filter((l) => l in q.options);
  return { q, letters, revealed: state.checked, picked: new Set(state.picked || []), key: q.answer.split(","),
           source: q.source === "bank" ? `Bank · ${q.bankId}` : `Reviewed · ${q.judgeScore}/10`,
           topic: TOPIC_TITLES[state.topic] || state.topic };
}

function questionText() {
  const d = shareData(), need = d.key.length;
  const out = [`AIP-C01 practice · ${d.topic} · ${d.source}`, "", d.q.stem];
  if (need > 1) out.push(`(Choose ${need})`);
  out.push("", ...d.letters.map((l) => `${l}. ${d.q.options[l]}`));
  if (d.revealed) {
    const mine = [...d.picked].sort().join(", ");
    out.push("", `Answer: ${d.key.join(", ")}` + (mine && mine !== [...d.key].sort().join(", ") ? `  (marked: ${mine})` : ""), "", d.q.explanation);
  }
  return out.join("\n");
}

function questionPng() {
  const d = shareData(), need = d.key.length;
  const W = 1080, P = 56, IN = W - 2 * P, S = 2;
  const css = getComputedStyle(document.documentElement), v = (n) => css.getPropertyValue(n).trim();
  const C = { paper: v("--paper"), card: v("--card"), ink: v("--ink"), ink2: v("--ink-2"), rule: v("--rule"), accent: v("--accent"), ok: v("--ok"),
              bank: v("--bank"), expl: v("--expl-ink"), onFill: v("--on-fill"), rightBg: v("--right-bg"), wrongBg: v("--wrong-bg") };
  const SERIF = '"Palatino Linotype", Palatino, "Book Antiqua", Georgia, serif', MONO = '"Cascadia Mono", Consolas, monospace';
  const cv = document.createElement("canvas"), ctx = cv.getContext("2d");
  const wrap = (text, font, width) => {
    ctx.font = font; const lines = [];
    for (const para of String(text).split("\n")) {
      let line = "";
      for (const w of para.split(/\s+/).filter(Boolean)) {
        const t = line ? line + " " + w : w;
        if (ctx.measureText(t).width > width && line) { lines.push(line); line = w; } else line = t;
      }
      lines.push(line);
    }
    return lines;
  };
  const F = { kick: `600 15px ${MONO}`, stamp: `700 15px ${MONO}`, stem: `25px ${SERIF}`, opt: `21px ${SERIF}`, bub: `700 16px ${MONO}`,
              verdict: `700 16px ${MONO}`, expl: `19px ${SERIF}`, foot: `14px ${MONO}` };
  // layout pass
  const stem = wrap(d.q.stem, F.stem, IN), opts = d.letters.map((l) => wrap(d.q.options[l], F.opt, IN - 64));
  const expl = d.revealed ? wrap(d.q.explanation, F.expl, IN - 24) : [];
  let H = P + 30 + 26 + stem.length * 36 + (need > 1 ? 34 : 0) + 18;
  for (const o of opts) H += Math.max(44, o.length * 29 + 18) + 10;
  if (d.revealed) H += 26 + 34 + expl.length * 27 + 10;
  H += 52 + P;
  cv.width = W * S; cv.height = H * S; ctx.scale(S, S);
  // draw
  ctx.fillStyle = C.paper; ctx.fillRect(0, 0, W, H);
  ctx.fillStyle = C.card; ctx.strokeStyle = C.rule; ctx.lineWidth = 1.5;
  ctx.fillRect(P / 2, P / 2, W - P, H - P); ctx.strokeRect(P / 2, P / 2, W - P, H - P);
  ctx.textBaseline = "alphabetic"; let y = P + 22;
  ctx.font = F.kick; ctx.fillStyle = C.ink2; ctx.fillText(`AIP-C01 PRACTICE BOOKLET · ${d.topic.toUpperCase()}`.slice(0, 70), P, y);
  ctx.font = F.stamp; const sw = ctx.measureText(d.source.toUpperCase()).width;
  ctx.strokeStyle = d.q.source === "bank" ? C.bank : C.ok; ctx.fillStyle = ctx.strokeStyle; ctx.lineWidth = 2;
  ctx.strokeRect(W - P - sw - 18, y - 17, sw + 18, 26); ctx.fillText(d.source.toUpperCase(), W - P - sw - 9, y + 1);
  y += 22; ctx.strokeStyle = C.ink; ctx.lineWidth = 2.5; ctx.beginPath(); ctx.moveTo(P, y); ctx.lineTo(W - P, y); ctx.stroke();
  y += 40; ctx.font = F.stem; ctx.fillStyle = C.ink;
  for (const l of stem) { ctx.fillText(l, P, y); y += 36; }
  if (need > 1) { ctx.font = F.verdict; ctx.fillStyle = C.accent; ctx.fillText(`CHOOSE ${need}`, P, y); y += 34; }
  y += 8;
  d.letters.forEach((L, i) => {
    const lines = opts[i], h = Math.max(44, lines.length * 29 + 18);
    const right = d.revealed && d.key.includes(L), wrongPick = d.revealed && !right && d.picked.has(L);
    if (right || wrongPick) {
      ctx.fillStyle = right ? C.rightBg : C.wrongBg; ctx.strokeStyle = right ? C.ok : C.accent; ctx.lineWidth = 1.5;
      ctx.fillRect(P - 10, y - 6, IN + 20, h); ctx.strokeRect(P - 10, y - 6, IN + 20, h);
    }
    const cx = P + 18, cy = y + 16;
    ctx.beginPath(); ctx.arc(cx, cy, 16, 0, Math.PI * 2);
    if (right || wrongPick) { ctx.fillStyle = right ? C.ok : C.accent; ctx.fill(); } else { ctx.strokeStyle = C.ink; ctx.lineWidth = 1.6; ctx.stroke(); }
    ctx.font = F.bub; ctx.fillStyle = right || wrongPick ? C.onFill : C.ink; ctx.textAlign = "center"; ctx.fillText(L, cx, cy + 6); ctx.textAlign = "left";
    ctx.font = F.opt; ctx.fillStyle = C.ink; let ly = y + 22;
    for (const l of lines) { ctx.fillText(l, P + 52, ly); ly += 29; }
    y += h + 10;
  });
  if (d.revealed) {
    y += 16; const mine = [...d.picked].sort().join(" + "), ok = mine === [...d.key].sort().join(" + ");
    ctx.fillStyle = C.ink; ctx.fillRect(P, y - 4, 3, expl.length * 27 + 44);
    ctx.font = F.verdict; ctx.fillStyle = ok ? C.ok : C.accent;
    ctx.fillText(ok ? `ANSWER — ${d.key.join(" + ")}` : `ANSWER — ${d.key.join(" + ")}   (MARKED ${mine || "—"})`, P + 20, y + 16); y += 44;
    ctx.font = F.expl; ctx.fillStyle = C.expl;
    for (const l of expl) { ctx.fillText(l, P + 20, y); y += 27; }
    y += 10;
  }
  y += 22; ctx.strokeStyle = C.rule; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(P, y); ctx.lineTo(W - P, y); ctx.stroke();
  ctx.font = F.foot; ctx.fillStyle = C.ink2; ctx.textAlign = "center";
  ctx.fillText(d.q.source === "bank" ? "practice booklet · study-group question bank" : "practice booklet · AI-generated, reviewed blind · verify against AWS docs", W / 2, y + 26);
  ctx.textAlign = "left";
  return new Promise((res) => cv.toBlob(res, "image/png"));
}

function flash(btn, text) {
  const old = btn.dataset.label || btn.textContent; btn.dataset.label = old;
  btn.textContent = text; setTimeout(() => { btn.textContent = old; }, 1600);
}

async function copyText(btn) {
  try { await navigator.clipboard.writeText(questionText()); flash(btn, "Copied ✓"); }
  catch { flash(btn, "Copy failed"); }
}

async function copyImage(btn) {
  const blob = await questionPng();
  try {
    await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
    flash(btn, "Copied ✓");
  } catch {   // no image clipboard (some Firefox/Safari setups): download instead
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob);
    a.download = `question-${state.topic}-${state.idx + 1}.png`; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    flash(btn, "Saved PNG ✓");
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
// theme toggle: label shows the theme you would switch to
const isDark = () => document.documentElement.dataset.theme === "dark" ||
  (!document.documentElement.dataset.theme && matchMedia("(prefers-color-scheme: dark)").matches);
const themeLabel = () => { $("theme-btn").textContent = isDark() ? "Light" : "Dark"; };
$("theme-btn").addEventListener("click", () => {
  const next = isDark() ? "light" : "dark";
  document.documentElement.dataset.theme = next; localStorage.setItem("qgen.theme", next); themeLabel();
});
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", themeLabel);
themeLabel();
$("copy-txt").addEventListener("click", (e) => copyText(e.currentTarget));
$("copy-png").addEventListener("click", (e) => copyImage(e.currentTarget));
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
