const $ = (id) => document.getElementById(id);

function element(tag, text) {
  const el = document.createElement(tag);
  el.textContent = text;
  return el;
}

$("load").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("status").textContent = "Loading";
  const response = await fetch("/api/audit", {
    headers: { "x-access-code": $("code").value, "x-user": "meena" },
  });
  if (!response.ok) {
    $("status").textContent = response.status === 403 ? "Wrong access code" : "Could not load";
    return;
  }
  const entries = await response.json();
  $("status").textContent = `${entries.length} entries`;
  $("entries").replaceChildren(...entries.map((e) => {
    const card = element("div", "");
    card.className = "card";
    card.append(
      element("strong", `${e.event} · ${e.user}`),
      element("small", new Date(e.ts * 1000).toLocaleString()),
      element("pre", JSON.stringify(e.detail, null, 1)),
    );
    return card;
  }));
});
