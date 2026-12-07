// Rozmowa: wysyłanie bez przeładowania strony i odświeżanie co kilka sekund.
// Bez JavaScriptu formularz działa zwyczajnie (przeładowanie strony).
(function () {
  const box = document.querySelector("section.chat");
  if (!box) return;
  const list = box.querySelector(".chat-list");
  const empty = box.querySelector(".chat-empty");
  const form = box.querySelector(".chat-form");
  const textarea = form.querySelector("textarea");
  const pollUrl = box.dataset.pollUrl;
  let lastId = parseInt(box.dataset.lastId || "0", 10);
  let busy = false;
  const INTERVAL = 8000;

  function append(data) {
    if (data.last_id > lastId) lastId = data.last_id;
    if (!data.count) return;
    const atBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 40;
    const tmp = document.createElement("template");
    tmp.innerHTML = data.html; // HTML wygenerowany i zabezpieczony (escape) przez serwer
    tmp.content.querySelectorAll("li[data-id]").forEach((li) => {
      if (!list.querySelector('li[data-id="' + li.dataset.id + '"]')) list.appendChild(li);
    });
    empty.hidden = true;
    if (atBottom) list.scrollTop = list.scrollHeight;
  }

  async function poll() {
    if (busy || document.visibilityState !== "visible") return;
    busy = true;
    try {
      const r = await fetch(pollUrl + "?po=" + lastId, { headers: { "X-Requested-With": "fetch" } });
      if (r.ok) append(await r.json());
    } catch (e) {
      /* chwilowy brak połączenia – spróbujemy za chwilę */
    } finally {
      busy = false;
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!textarea.value.trim()) return;
    const data = new FormData(form);
    data.append("po", lastId);
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      const r = await fetch(form.action, { method: "POST", body: data, headers: { "X-Requested-With": "fetch" } });
      const json = await r.json();
      if (r.ok) {
        textarea.value = "";
        append(json);
        list.scrollTop = list.scrollHeight;
      } else {
        alert(json.error || "Nie udało się wysłać wiadomości.");
      }
    } catch (e) {
      alert("Brak połączenia z serwerem. Spróbuj ponownie.");
    } finally {
      button.disabled = false;
      textarea.focus();
    }
  });

  textarea.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  list.scrollTop = list.scrollHeight;
  setInterval(poll, INTERVAL);
  document.addEventListener("visibilitychange", poll);
})();
