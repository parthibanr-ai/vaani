// Firebase Hosting cannot carry WebSockets, so from there the voice socket goes straight to Cloud Run.
const VOICE_HOST = location.hostname.endsWith(".web.app")
  ? "vaani-808560722004.us-central1.run.app" : location.host;
const $ = (id) => document.getElementById(id);
let ws, ctx, mic, node, playAt = 0, playing = [], lines = {}, pendingId = null, ready = false;

// Screen text follows the chosen reply language.
const lang = () => $("language").value;
const t = (key) => STRINGS[lang()]?.[key] ?? STRINGS.en[key] ?? key;
let statusKey = "notConnected";

function status(key) {
  statusKey = key;
  $("status").textContent = t(key);
}

// What the orb and hint show: off, listening or speaking.
function setState(state) {
  document.body.dataset.state = state;
  const listening = $("hold-mode").checked ? "holdButton" : "hintListening";
  $("hint").textContent = t({ off: "connecting", listening, speaking: "hintSpeaking" }[state]);
  if (state !== "off") status(state);
}

function translate() {
  document.documentElement.lang = lang();
  for (const el of document.querySelectorAll("[data-t]")) el.textContent = t(el.dataset.t);
  for (const el of document.querySelectorAll("[data-label]")) el.setAttribute("aria-label", t(el.dataset.label));
  $("status").textContent = t(statusKey);
  $("sources").style.setProperty("--sources-label", JSON.stringify(t("sources")));
  $("pending-note").textContent = t(STRINGS[lang()]?.voiceYes ? "voiceYes" : "confirmNote");
}

try {
  const saved = localStorage.getItem("vaani-language");
  if ([...$("language").options].some((o) => o.value === saved)) $("language").value = saved;
} catch { /* storage blocked: keep the default */ }
translate();
$("language").addEventListener("change", () => {
  translate();
  try { localStorage.setItem("vaani-language", lang()); } catch { /* not remembered */ }
});

// Stops the phone locking mid-task. Browsers drop the lock when the page is hidden, so ask again on return.
let wakeLock = null;

async function keepAwake() {
  if (!ws || wakeLock || !("wakeLock" in navigator) || document.visibilityState !== "visible") return;
  try {
    const lock = await navigator.wakeLock.request("screen");
    if (!ws || wakeLock) return lock.release();  // session ended while we were waiting
    wakeLock = lock;
    lock.addEventListener("release", () => { if (wakeLock === lock) wakeLock = null; });
  } catch {
    // refused, for example in battery saver mode: voice still works
  }
}

function allowSleep() {
  wakeLock?.release();
  wakeLock = null;
}

document.addEventListener("visibilitychange", keepAwake);

function element(tag, className, text) {
  const el = document.createElement(tag);
  el.className = className;
  if (text) el.textContent = text;
  return el;
}

function addText(role, text) {
  if (!lines[role]) {
    lines[role] = element("div", `line ${role}`);
    lines[role].dir = "auto";  // Urdu, Sindhi and Kashmiri run right to left
    $("log").append(lines[role]);
  }
  lines[role].textContent += text;
  lines[role].scrollIntoView({ block: "nearest" });
}

function play(buffer) {
  const pcm = new Int16Array(buffer);
  const audio = ctx.createBuffer(1, pcm.length, 24000);
  audio.getChannelData(0).set(Float32Array.from(pcm, (v) => v / 0x8000));
  const source = ctx.createBufferSource();
  source.buffer = audio;
  source.connect(ctx.destination);
  playAt = Math.max(playAt, ctx.currentTime);
  source.start(playAt);
  playAt += audio.duration;
  playing.push(source);
  setState("speaking");
  source.onended = () => {
    playing = playing.filter((s) => s !== source);
    if (!playing.length && ready) setState("listening");
  };
}

function flush() {  // barge-in: stop speaking at once
  playing.forEach((s) => s.stop());
  playing = [];
  playAt = 0;
  if (ready) setState("listening");
}

function showSources(items) {
  $("sources").replaceChildren(...items.map((p) => {
    const card = element("details", "card");
    const summary = element("summary", "");
    const by = p.author ? ` · ${t("by")} ${p.author}` : "";
    summary.append(element("span", "chip", p.source_id), element("span", "", p.title),
                   element("small", "", `${p.type}${by} · ${t("tapRead")}`));
    card.append(summary, element("div", "body", p.text));
    return card;
  }));
}

function addEvent(note) {
  $("log").append(note);
  note.scrollIntoView({ block: "nearest" });
}

// Offered right after a ticket is saved, while the fault is still in front of the user.
function photoButton(ticketId) {
  const add = button(t("addPhoto"), "secondary", () => pickPhoto(ticketId, (ok) => {
    add.textContent = t(ok ? "photoAdded" : "actionFailed");
    add.disabled = ok;
  }));
  return add;
}

function onEvent(e) {
  if (e.type === "ready") { ready = true; setState("listening"); }
  else if (e.type === "transcript") addText(e.role, e.text);
  else if (e.type === "interrupted") { flush(); delete lines.vaani; }
  else if (e.type === "turn_complete") lines = {};
  else if (e.type === "sources") showSources(e.items);
  else if (e.type === "pending") {
    pendingId = e.action_id;
    $("pending-text").textContent = e.summary;
    for (const sheet of document.querySelectorAll("dialog[open]")) sheet.close();  // never hide a confirmation
    $("pending").hidden = false;
  } else if (e.type === "action_result") {
    if (e.action_id === pendingId) $("pending").hidden = true;
    const ids = e.result ? Object.values(e.result).join(" ") : "";
    const done = e.status === "done";
    const note = element("div", `event ${e.status}`, done ? `✓ ${t("saved")}: ${ids}` : t("cancelled"));
    if (done && e.result?.ticket_id?.startsWith("T-") && !e.result.ticket_status) note.append(photoButton(e.result.ticket_id));
    addEvent(note);
  } else if (e.type === "purchase") {
    addEvent(element("div", "event", `${e.request_id} · ${e.part_id}: ${t(e.created ? "sentTo" : "alreadySent")} ${e.approver}`));
  } else if (e.type === "error") status("unavailable");
}

// The ring around the orb follows the microphone, so the user can see they are being heard.
function showLevel(buffer) {
  if ($("hold-mode").checked && !held) return $("orb").style.setProperty("--level", 0);
  const samples = new Int16Array(buffer);
  let sum = 0;
  for (const v of samples) sum += v * v;
  const level = Math.min(1, Math.sqrt(sum / samples.length) / 4000);
  $("orb").style.setProperty("--level", document.body.dataset.state === "listening" ? level.toFixed(2) : 0);
}

async function start(event) {
  event.preventDefault();
  try {
    mic = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
  } catch {
    status("micNeeded");
    return;
  }
  ctx = new AudioContext();
  await ctx.audioWorklet.addModule("audio-worklet.js");
  node = new AudioWorkletNode(ctx, "pcm-capture");
  ctx.createMediaStreamSource(mic).connect(node);

  ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${VOICE_HOST}/ws`);
  ws.binaryType = "arraybuffer";
  keepAwake();
  ws.onopen = () => {
    ws.send(JSON.stringify({ user: $("user").value, code: $("code").value, language: $("language").value,
                             asset: $("asset").value }));
    $("login").hidden = true;
    $("talk").hidden = false;
    showAsks();
    status("connecting");
    setState("off");
    window.scrollTo(0, 0);
  };
  ws.onmessage = (m) => (typeof m.data === "string" ? onEvent(JSON.parse(m.data)) : play(m.data));
  ws.onclose = (c) => stop({ 4401: "wrongCode", 4429: "tooMany", 4408: "limit", 1011: "unavailable" }[c.code] || "sessionEnded");
  ready = false;
  node.port.onmessage = (m) => {
    showLevel(m.data);
    // Hold to talk: send silence unless held, so site noise is not heard and a turn still ends.
    const muted = $("hold-mode").checked && !held;
    if (ready && ws?.readyState === WebSocket.OPEN) ws.send(muted ? new ArrayBuffer(m.data.byteLength) : m.data);
  };
}

function stop(reason) {
  ready = false;
  document.body.dataset.state = "off";
  $("orb").style.setProperty("--level", 0);
  allowSleep();
  flush();
  mic?.getTracks().forEach((t) => t.stop());
  ctx?.close();
  ctx = null;
  if (ws) { ws.onclose = null; ws.close(); ws = null; }
  $("talk").hidden = true;
  $("pending").hidden = true;
  $("examples").hidden = true;
  for (const sheet of document.querySelectorAll("dialog[open]")) sheet.close();
  setHeld(false);
  $("login").hidden = false;
  $("log").replaceChildren();
  $("sources").replaceChildren();
  lines = {};
  status(reason);
}

let held = false;

function setHeld(value) {
  held = value;
  $("hold").setAttribute("aria-pressed", value);
}

try { $("hold-mode").checked = localStorage.getItem("vaani-hold") === "1"; } catch { /* default off */ }
$("hold").hidden = !$("hold-mode").checked;
$("hold-mode").addEventListener("change", () => {
  $("hold").hidden = !$("hold-mode").checked;
  setHeld(false);
  if (ready) setState(document.body.dataset.state);
  try { localStorage.setItem("vaani-hold", $("hold-mode").checked ? "1" : "0"); } catch { /* not remembered */ }
});
$("hold").addEventListener("pointerdown", (event) => { $("hold").setPointerCapture(event.pointerId); setHeld(true); });
for (const name of ["pointerup", "pointercancel", "lostpointercapture", "blur"]) $("hold").addEventListener(name, () => setHeld(false));
for (const name of ["keydown", "keyup"]) {
  $("hold").addEventListener(name, (event) => {
    if (event.key !== " " && event.key !== "Enter") return;
    event.preventDefault();
    setHeld(name === "keydown");
  });
}
$("hold").addEventListener("contextmenu", (event) => event.preventDefault());  // long press

// Tap a question instead of speaking it: handy for a first try or a noisy hall.
function showAsks() {
  // the server enforces roles; this only hides a dead end
  const questions = t("asks").filter((_, i) => i !== 2 || canWork());
  $("asks").replaceChildren(...questions.map((question) => {
    const button = element("button", "secondary ask", question);
    button.type = "button";
    button.addEventListener("click", () => {
      if (!ready || ws?.readyState !== WebSocket.OPEN) return;
      ws.send(JSON.stringify({ type: "text", text: question }));
      addText("user", question);
      delete lines.user;
      $("examples").hidden = true;
    });
    return button;
  }));
  $("examples").hidden = false;
}

// Android and desktop Chrome offer a prompt; iPhone only has the Share menu.
let installPrompt = null;
const installed = matchMedia("(display-mode: standalone)").matches || navigator.standalone;
window.addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  installPrompt = event;
  $("install").hidden = false;
});
window.addEventListener("appinstalled", () => { $("install").hidden = true; });
$("install").addEventListener("click", async () => {
  await installPrompt?.prompt();
  installPrompt = null;
  $("install").hidden = true;
});
if (!installed && /iPhone|iPad|iPod/.test(navigator.userAgent)) $("install-ios").hidden = false;

$("login").addEventListener("submit", start);
$("stop").addEventListener("click", () => stop("sessionEnded"));
$("yes").addEventListener("click", () => ws.send(JSON.stringify({ type: "confirm", action_id: pendingId })));
$("no").addEventListener("click", () => ws.send(JSON.stringify({ type: "cancel", action_id: pendingId })));
