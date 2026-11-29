// Tickets, approvals, photos and equipment selection. Shares $, t, lang and element with app.js.
let users = {};
const role = () => users[$("user").value]?.role;
const canWork = () => role() === "technician" || role() === "supervisor";
const userName = (id) => users[id]?.name ?? id;
const when = (seconds) => new Date(seconds * 1000).toLocaleString(`${lang()}-IN`);
const statusLabel = (status) => t(`st_${status === "submitted" ? "pending_approval" : status}`);

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "x-access-code": $("code").value, "x-user": $("user").value, ...options.headers },
  });
  if (!response.ok) throw Object.assign(new Error(response.status), { status: response.status });
  return response;
}

const post = (path, body) => api(path, {
  method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
});

function button(label, className, onClick) {
  const el = element("button", `small ${className}`, label);
  el.type = "button";
  el.addEventListener("click", onClick);
  return el;
}

// Opens a sheet and fills it, with one place for the "need code / wrong code / failed" messages.
async function openSheet(id, path, render) {
  const sheet = $(id), note = sheet.querySelector(".sheet-note"), list = sheet.querySelector(".sheet-list");
  if (!sheet.open) { list.replaceChildren(); sheet.showModal(); }
  if (!$("code").value) { note.textContent = t("needCode"); return; }
  note.textContent = t("loading");
  try {
    const items = await (await api(path)).json();
    note.textContent = items.length ? "" : t("nothing");
    list.replaceChildren(...render(items));
  } catch (error) {
    note.textContent = error.status === 403 ? t("wrongCode") : t("loadFailed");
  }
}

async function act(sheetId, work, reload) {
  const note = $(sheetId).querySelector(".sheet-note");
  note.textContent = t("loading");
  try {
    await work();
    await reload();
  } catch (error) {
    note.textContent = error.status === 413 ? t("photoTooBig") : t("actionFailed");
  }
}

// ---- tickets -------------------------------------------------------------------------------------

const showTickets = () => openSheet("tickets", "/api/tickets", (tickets) => {
  const groups = [["activeTickets", tickets.filter((x) => x.status !== "resolved")],
                  ["pastTickets", tickets.filter((x) => x.status === "resolved")]];
  return groups.filter(([, list]) => list.length).flatMap(([title, list]) =>
    [element("h3", "", `${t(title)} (${list.length})`), ...list.map(ticketCard)]);
});

function ticketCard(ticket) {
  const card = element("article", "card");
  const head = element("div", "ticket-head");
  head.append(element("span", "chip", ticket.ticket_id),
              element("span", `state ${ticket.status}`, statusLabel(ticket.status)));
  card.append(head, element("div", "body", ticket.title),
    element("small", "", `${ticket.asset_name} · ${t(ticket.priority)} · ${userName(ticket.created_by)} · ${when(ticket.created_at)}`));
  if (ticket.purchase_request_id) {
    card.append(element("small", "", `${ticket.part_id} · ${ticket.purchase_request_id}: ${statusLabel(ticket.purchase_status)}`));
  }
  for (const steps of ticket.safety) card.append(element("small", "", `${t("safetyDone")}: ${steps}`));
  if (ticket.resolution) card.append(element("small", "", `${t("fix")}: ${ticket.resolution}`));

  const actions = element("div", "actions");
  if (ticket.has_photo) actions.append(button(t("viewPhoto"), "secondary", () => viewPhoto(ticket, card)));
  if (canWork()) {
    actions.append(button(t(ticket.has_photo ? "replacePhoto" : "addPhoto"), "secondary",
      () => pickPhoto(ticket.ticket_id, () => showTickets())));
    if (ticket.status !== "resolved") actions.append(button(t("resolve"), "secondary", () => resolveForm(ticket, card)));
  }
  if (role() === "supervisor") actions.append(statusPicker(ticket));
  if (actions.children.length) card.append(actions);
  return card;
}

function statusPicker(ticket) {
  const select = element("select", "status-picker");
  select.setAttribute("aria-label", t("changeStatus"));
  if (ticket.status === "resolved") select.add(new Option(statusLabel("resolved"), "resolved"));
  for (const s of ["open", "in_progress", "waiting_part"]) select.add(new Option(statusLabel(s), s));
  select.value = ticket.status;
  select.addEventListener("change", () => act("tickets",
    () => post(`/api/tickets/${ticket.ticket_id}/status`, { status: select.value }), showTickets));
  return select;
}

function resolveForm(ticket, card) {
  if (card.querySelector("form")) return;
  const form = element("form", "resolve");
  const fix = element("textarea", "");
  fix.required = true;
  fix.rows = 3;
  fix.maxLength = 1000;
  fix.placeholder = t("fixPrompt");
  fix.setAttribute("aria-label", t("fixPrompt"));
  const save = element("button", "small confirm", t("saveFix"));
  form.append(fix, save);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    act("tickets", () => post(`/api/tickets/${ticket.ticket_id}/resolve`, { fix: fix.value }), showTickets);
  });
  card.append(form);
  fix.focus();
}

// Phone photos are large: shrink to a JPEG the server will take.
async function shrink(file) {
  const bitmap = await createImageBitmap(file);
  for (const [side, quality] of [[1280, .8], [1024, .7], [800, .6]]) {
    const scale = Math.min(1, side / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise((done) => canvas.toBlob(done, "image/jpeg", quality));
    if (blob.size <= 500000) return blob;
  }
  throw Object.assign(new Error("too big"), { status: 413 });
}

function pickPhoto(ticketId, done) {
  const input = document.createElement("input");
  input.type = "file";
  input.accept = "image/*";
  input.addEventListener("change", async () => {
    if (!input.files[0]) return;
    try {
      const body = await shrink(input.files[0]);
      await api(`/api/tickets/${ticketId}/photo`, { method: "POST", headers: { "content-type": "image/jpeg" }, body });
      done(true);
    } catch {
      done(false);
    }
  });
  input.click();
}

async function viewPhoto(ticket, card) {
  if (card.querySelector("img")) return;
  try {
    const url = URL.createObjectURL(await (await api(`/api/tickets/${ticket.ticket_id}/photo`)).blob());
    const image = element("img", "photo");
    image.alt = ticket.title;
    image.onload = () => URL.revokeObjectURL(url);
    image.src = url;
    card.append(image);
  } catch {
    $("tickets").querySelector(".sheet-note").textContent = t("loadFailed");
  }
}

// ---- approvals (supervisor) ----------------------------------------------------------------------

const showApprovals = () => openSheet("approvals", "/api/purchases", (requests) => requests.map((r) => {
  const state = r.status === "submitted" ? "pending_approval" : r.status;
  const card = element("article", "card");
  const head = element("div", "ticket-head");
  head.append(element("span", "chip", r.request_id), element("span", `state ${state}`, statusLabel(state)));
  card.append(head, element("div", "body", `${r.quantity} × ${r.part_id} · ${r.part_name}`),
    element("small", "", `${t(r.source === "system" ? "autoRaised" : "askedBy")} ${userName(r.created_by)}` +
      `${r.ticket_id ? ` · ${r.ticket_id}` : ""} · ${when(r.created_at)}`));
  if (r.urgent) card.append(element("small", "urgent", t("outOfStock")));
  const decide = (decision) => () => act("approvals",
    () => post(`/api/purchases/${r.request_id}/decision`, { decision }), showApprovals);
  const actions = element("div", "actions");
  if (state === "pending_approval") {
    actions.append(button(t("approve"), "confirm", decide("approve")), button(t("reject"), "secondary", decide("reject")));
  } else if (state === "approved") actions.append(button(t("received"), "secondary", decide("received")));
  if (actions.children.length) card.append(actions);
  return card;
}));

// ---- equipment: pick from the list, scan its label, or open the label's link ----------------------

function setAsset(id) {
  const known = [...$("asset").options].some((o) => o.value === id);
  for (const select of document.querySelectorAll(".asset-select")) select.value = known ? id : "";
  if (known && ready) ws.send(JSON.stringify({ type: "asset", id }));
}

const assetFromLink = (text) => {
  try { return new URL(text, location.href).searchParams.get("asset"); } catch { return null; }
};

let scanStream = null;

function stopScan() {
  scanStream?.getTracks().forEach((track) => track.stop());
  scanStream = null;
  if ($("scanner").open) $("scanner").close();
}

async function scan() {
  const note = $("scanner").querySelector(".sheet-note");
  note.textContent = t("scanHelp");
  $("scanner").showModal();
  try {
    const detector = new BarcodeDetector({ formats: ["qr_code"] });
    scanStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
    const video = $("scan-video");
    video.srcObject = scanStream;
    await video.play();
    while (scanStream) {
      const asset = (await detector.detect(video)).map((c) => assetFromLink(c.rawValue)).find(Boolean);
      if (asset) { setAsset(asset); stopScan(); }
      await new Promise((done) => setTimeout(done, 250));
    }
  } catch {
    note.textContent = t("scanFailed");
  }
}

function showRoleButtons() {
  for (const el of document.querySelectorAll(".show-approvals")) el.hidden = role() !== "supervisor";
}

fetch("/api/users").then((r) => r.json()).then((list) => {
  users = Object.fromEntries(list.map((u) => [u.id, u]));
  for (const u of list) $("user").add(new Option(`${u.name} (${u.role})`, u.id));
  showRoleButtons();
});

fetch("/api/assets").then((r) => r.json()).then((assets) => {
  for (const select of document.querySelectorAll(".asset-select")) {
    for (const a of assets) select.add(new Option(`${a.name} (${a.id})`, a.id));
  }
  setAsset(new URLSearchParams(location.search).get("asset") ?? "");
});

$("user").addEventListener("change", showRoleButtons);
for (const el of document.querySelectorAll(".asset-select")) el.addEventListener("change", () => setAsset(el.value));
for (const el of document.querySelectorAll(".show-tickets")) el.addEventListener("click", showTickets);
for (const el of document.querySelectorAll(".show-approvals")) el.addEventListener("click", showApprovals);
for (const el of document.querySelectorAll(".close-sheet")) el.addEventListener("click", () => el.closest("dialog").close());
for (const el of document.querySelectorAll(".scan")) {
  el.hidden = !("BarcodeDetector" in window);
  el.addEventListener("click", scan);
}
$("scanner").addEventListener("close", stopScan);
