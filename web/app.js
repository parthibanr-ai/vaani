// Firebase Hosting cannot carry WebSockets, so from there the voice socket goes straight to Cloud Run.
const VOICE_HOST = location.hostname.endsWith(".web.app")
  ? "vaani-808560722004.us-central1.run.app" : location.host;
const $ = (id) => document.getElementById(id);
let ws, ctx, mic, node, playAt = 0, playing = [], lines = {}, pendingId = null, ready = false;

const EXAMPLES = {
  hi: "बोलिए: “Pump 3 का seal leak हो रहा है, क्या करें?”",
  ta: "சொல்லுங்கள்: “பம்ப் மூன்றில் சீல் லீக் ஆகிறது, என்ன செய்ய வேண்டும்?”",
  en: "Try: “Pump 3's seal is leaking, what should I do?”",
};
const HINTS = { off: "Connecting", listening: "Listening. Just speak.", speaking: "Speaking. Interrupt any time." };

// What the orb and hint show: off, listening or speaking.
function setState(state) {
  document.body.dataset.state = state;
  $("hint").textContent = HINTS[state];
  if (state !== "off") status(state === "speaking" ? "Speaking" : "Listening");
}

fetch("/api/users").then((r) => r.json()).then((users) => {
  for (const u of users) $("user").add(new Option(`${u.name} (${u.role})`, u.id));
});

function status(text) { $("status").textContent = text; }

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
    const by = p.author ? ` · by ${p.author}` : "";
    summary.append(element("span", "chip", p.source_id), element("span", "", p.title),
                   element("small", "", `${p.type}${by} · tap to read`));
    card.append(summary, element("div", "body", p.text));
    return card;
  }));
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
    $("pending").hidden = false;
  } else if (e.type === "action_result") {
    if (e.action_id === pendingId) $("pending").hidden = true;
    const ids = e.result ? Object.values(e.result).join(" ") : "";
    const done = e.status === "done";
    const note = element("div", `event ${e.status}`, done ? `✓ Saved: ${ids}` : "Cancelled. Nothing written.");
    $("log").append(note);
    note.scrollIntoView({ block: "nearest" });
  } else if (e.type === "error") status(e.message);
}

// The ring around the orb follows the microphone, so the user can see they are being heard.
function showLevel(buffer) {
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
    status("Microphone permission is needed");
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
    ws.send(JSON.stringify({ user: $("user").value, code: $("code").value, language: $("language").value }));
    $("login").hidden = true;
    $("talk").hidden = false;
    $("example").textContent = EXAMPLES[$("language").value] || "";
    status("Connecting");
    setState("off");
    window.scrollTo(0, 0);
  };
  ws.onmessage = (m) => (typeof m.data === "string" ? onEvent(JSON.parse(m.data)) : play(m.data));
  ws.onclose = (c) => stop(c.reason || "Session ended");
  ready = false;
  node.port.onmessage = (m) => {
    showLevel(m.data);
    if (ready && ws?.readyState === WebSocket.OPEN) ws.send(m.data);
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
  $("login").hidden = false;
  $("log").replaceChildren();
  $("sources").replaceChildren();
  lines = {};
  status(reason);
}

$("login").addEventListener("submit", start);
$("stop").addEventListener("click", () => stop("Session ended"));
$("yes").addEventListener("click", () => ws.send(JSON.stringify({ type: "confirm", action_id: pendingId })));
$("no").addEventListener("click", () => ws.send(JSON.stringify({ type: "cancel", action_id: pendingId })));
