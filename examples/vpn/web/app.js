const byId = (id) => document.getElementById(id);
let csrf = "";
let editing = false;

function notice(message, error = false) {
  const target = byId("operation");
  target.textContent = message;
  target.hidden = !message;
  target.dataset.error = String(error);
}

function showSession(active) {
  byId("sign-in").hidden = active;
  byId("session-controls").hidden = !active;
  byId("dashboard").hidden = !active;
  if (!active) {
    csrf = "";
    byId("peers").replaceChildren();
    byId("journal").textContent = "";
    byId("template-text").value = "";
    if (byId("template").open) byId("template").close();
    resetForm();
  }
}

async function api(path, method = "GET", body) {
  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET" && csrf) headers["X-CSRF-Token"] = csrf;
  return fetch(path, {
    method,
    headers,
    credentials: "same-origin",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

function resetForm() {
  editing = false;
  byId("peer-form").reset();
  byId("public-key").readOnly = false;
  byId("form-title").textContent = "Добавить клиента";
  byId("save-peer").textContent = "Добавить";
  byId("cancel-edit").hidden = true;
}

function editPeer(peer) {
  editing = true;
  byId("form-title").textContent = "Изменить клиента";
  byId("public-key").value = peer.public_key;
  byId("public-key").readOnly = true;
  byId("allowed-ips").value = peer.allowed_ips.join("\n");
  byId("save-peer").textContent = "Сохранить";
  byId("cancel-edit").hidden = false;
  byId("allowed-ips").focus();
}

function action(label, callback, danger = false) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = label;
  button.className = danger ? "quiet danger" : "quiet";
  button.addEventListener("click", async () => {
    button.disabled = true;
    try { await callback(); }
    catch { notice("Действие завершилось ошибкой связи.", true); }
    finally { button.disabled = false; }
  });
  return button;
}

async function showTemplate(peer) {
  const response = await api("/api/template", "POST", { public_key: peer.public_key });
  if (!response.ok) throw new Error("template");
  byId("template-text").value = await response.text();
  byId("template").showModal();
}

function renderStatus(data) {
  byId("tunnel").textContent = data.pending || data.controller_error ? "Ожидается применение" : "Активен";
  byId("active-peers").textContent = data.effective_count;
  byId("revision").textContent = data.revision;
  const rows = data.peers.map((peer) => {
    const row = document.createElement("tr");
    const key = document.createElement("code");
    key.textContent = peer.public_key;
    const prefixes = document.createElement("span");
    prefixes.className = "prefixes";
    prefixes.textContent = peer.allowed_ips.join(", ");
    const identity = row.insertCell();
    identity.append(key, prefixes);
    if (!peer.applied) {
      const pending = document.createElement("small");
      pending.className = "pending";
      pending.textContent = "Ожидается применение";
      identity.append(pending);
    }
    row.insertCell().textContent = peer.latest_handshake
      ? new Date(peer.latest_handshake * 1000).toLocaleString("ru-RU") : "—";
    row.insertCell().textContent = `${peer.rx_bytes.toLocaleString("ru-RU")} / ${peer.tx_bytes.toLocaleString("ru-RU")} Б`;
    const actions = document.createElement("div");
    actions.className = "actions";
    actions.append(
      action("Изменить", () => editPeer(peer)),
      action("Шаблон", () => showTemplate(peer)),
      action("Отозвать", () => updatePeer("DELETE", { public_key: peer.public_key }), true),
    );
    row.insertCell().append(actions);
    return row;
  });
  byId("peers").replaceChildren(...rows);
  byId("empty").hidden = rows.length > 0;
  byId("table").hidden = rows.length === 0;
}

async function refresh() {
  try {
    const response = await api("/api/status");
    if (response.status === 401) { showSession(false); return; }
    if (!response.ok) throw new Error("status");
    const data = await response.json();
    renderStatus(data);
    if (data.audit_error) notice(`Ошибка журнала (${data.audit_error}).`, true);
    else if (data.apply_error) notice(`Конфигурация сохранена. Применение ожидается (${data.apply_error}).`, true);
    const journal = await api("/api/logs");
    if (journal.ok) byId("journal").textContent = await journal.text();
  } catch { notice("Связь с админкой прервана.", true); }
}

async function updatePeer(method, body) {
  const response = await api("/api/peers", method, body);
  if (response.status === 401) { showSession(false); return; }
  const data = await response.json();
  if (Array.isArray(data.peers)) renderStatus(data);
  if (response.ok) {
    resetForm();
    notice(method === "DELETE" ? "Доступ отозван." : "Изменения применены.");
  } else if (data.audit_error) {
    notice(`Версия ${data.revision}. Ошибка журнала (${data.audit_error}).`, true);
  } else if (data.pending) {
    notice(`Версия ${data.revision} сохранена. Применение ожидается (${data.apply_error}).`, true);
  } else if (response.status === 409) { notice("Публичный ключ или AllowedIPs пересекаются с сохранённой конфигурацией.", true); }
  else { notice(`Ошибка сохранения (${data.error ?? response.status}).`, true); }
  if (response.ok) await refresh();
}

byId("login").addEventListener("submit", async (event) => {
  event.preventDefault();
  const control = byId("secret");
  try {
    const response = await api("/api/login", "POST", { secret: control.value });
    if (!response.ok) {
      notice(response.status === 429 ? "Повторите вход позже." : "Вход отклонён.", true);
      return;
    }
    csrf = (await response.json()).csrf_token;
    notice("");
    showSession(true);
    await refresh();
  } catch { notice("Связь с админкой прервана.", true); }
  finally { control.value = ""; }
});

byId("peer-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = byId("save-peer");
  button.disabled = true;
  const body = {
    public_key: byId("public-key").value.trim(),
    allowed_ips: byId("allowed-ips").value.split(/\n|,/).map((value) => value.trim()).filter(Boolean),
  };
  try { await updatePeer(editing ? "PUT" : "POST", body); }
  catch { notice("Связь с админкой прервана.", true); }
  finally { button.disabled = false; }
});

byId("cancel-edit").addEventListener("click", resetForm);
byId("refresh").addEventListener("click", refresh);
byId("logout").addEventListener("click", async () => {
  try {
    const response = await api("/api/logout", "POST", {});
    if (!response.ok && response.status !== 401) throw new Error("logout");
    showSession(false);
    notice("");
  } catch { notice("Выход завершился ошибкой связи.", true); }
});

try {
  const response = await api("/api/session");
  if (response.ok) {
    csrf = (await response.json()).csrf_token;
    showSession(true);
    await refresh();
  }
} catch { notice("Связь с админкой прервана.", true); }
setInterval(() => { if (csrf && !document.hidden) refresh(); }, 5000);
