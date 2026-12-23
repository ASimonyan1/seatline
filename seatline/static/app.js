"use strict";

const byId = id => document.getElementById(id);
const viewers = [...byId("viewers").querySelectorAll("button")];
const price = value => value.toLocaleString("ru-RU") + " ₽";
const dateFormat = new Intl.DateTimeFormat("ru-RU", {
  timeZone: "Europe/Moscow", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit",
});

const storageKey = "seatline:v1";
const emptyCart = () => ({ seats: [], hold: null, requestKey: null, notice: "" });
function restore() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(storageKey));
    if (saved?.carts?.length === 2) return saved;
  } catch {
    // Storage may be disabled in a private window.
  }
  return { viewer: 0, carts: [emptyCart(), emptyCart()] };
}
const state = restore();
const cart = () => state.carts[state.viewer];
function save() {
  try {
    sessionStorage.setItem(storageKey, JSON.stringify(state));
  } catch {
    // Keep working in memory.
  }
}

const seatButtons = new Map();
const rows = ["A", "B", "C", "D", "E", "F"];
const tiers = ["A–B", "C–D", "E–F"];
const tierOf = id => Math.floor(rows.indexOf(id[0]) / 2);
const statusText = { free: "свободно", held: "в брони", sold: "занято" };
let show;
let serverOffset = 0;
let busy = false;
let generation = 0;
let refreshing = false;

function node(tag, value = "", className = "") {
  const element = document.createElement(tag);
  element.textContent = value;
  element.className = className;
  return element;
}

function buildMap() {
  const grid = byId("seats");
  for (const row of ["", ...rows]) {
    grid.append(node("span", row));
    for (let n = 1; n <= 10; n++) {
      if (n === 6) grid.append(node("span")); // central aisle
      if (!row) {
        grid.append(node("span", n));
        continue;
      }
      const id = row + n;
      const button = node("button");
      button.disabled = true;
      button.title = id;
      button.setAttribute("aria-label", id);
      button.addEventListener("click", () => select(id));
      seatButtons.set(id, button);
      grid.append(button);
    }
    grid.append(node("span", row));
  }
}

function select(id) {
  const c = cart();
  if (busy || c.hold || c.requestKey) return;
  c.notice = "";
  if (c.seats.includes(id)) {
    c.seats = c.seats.filter(s => s !== id);
  } else if (c.seats.length === 6) {
    c.notice = "За один раз можно выбрать до 6 мест.";
  } else {
    c.seats.push(id);
  }
  save();
  render();
}

function drawMap(c) {
  for (const { id, status, price: amount } of show.seats) {
    const button = seatButtons.get(id);
    const selected = c.seats.includes(id) && !["cancelled", "expired"].includes(c.hold?.status);
    const conflict = selected && !c.hold && !c.requestKey && status !== "free";
    const style = status === "free" ? "tier" + tierOf(id) : status;
    button.className = selected ? (conflict ? "conflict" : "selected") : style;
    button.textContent = conflict ? "!" : "";
    button.disabled = busy || !!c.hold || !!c.requestKey || (!selected && status !== "free");
    button.setAttribute("aria-pressed", String(selected));
    button.title = id + " · " + price(amount) + " · " + statusText[status];
    button.setAttribute("aria-label", button.title);
  }
}

function secondsLeft(hold) {
  return Math.max(0, Math.ceil((Date.parse(hold.expires_at) - Date.now() - serverOffset) / 1000));
}

function countdown() {
  const clock = byId("clock");
  const hold = cart().hold;
  if (!clock || hold?.status !== "held") return;
  const seconds = secondsLeft(hold);
  clock.textContent = [Math.floor(seconds / 60), seconds % 60].map(n => String(n).padStart(2, "0")).join(":");
  if (seconds === 0) {
    byId("primary").disabled = true;
    byId("hint").textContent = "Проверяем статус брони…";
  }
}

function drawTicket(c) {
  const details = byId("details");
  const primary = byId("primary");
  const secondary = byId("secondary");
  const status = c.hold?.status;
  const active = status === "held";
  const finished = !!status && !active;
  const chosen = show.seats.filter(s => c.seats.includes(s.id));
  const title = {
    held: "Бронь активна", confirmed: "Места подтверждены",
    expired: "Время истекло", cancelled: "Бронь отменена",
  };

  byId("ticket-title").textContent = title[status] || "Ваши места";
  details.replaceChildren();
  if (active) {
    const clock = node("span");
    clock.id = "clock";
    details.append(clock);
  }
  const descriptions = {
    held: "Подтвердите места до конца отсчёта.",
    confirmed: "Места закреплены за вами. Оплата не требуется.",
    expired: "Бронь больше не действует.",
    cancelled: "Теперь можно выбрать другие места.",
  };
  details.append(node("p", descriptions[status] || (chosen.length
    ? "Выбрано мест: " + chosen.length + " из 6"
    : "Выберите до 6 мест на схеме.")));

  for (const [tier, label] of tiers.entries()) {
    const seats = chosen.filter(s => tierOf(s.id) === tier);
    if (chosen.length && !seats.length) continue;
    const row = node("div", "", "row");
    const name = node("span", "", "tier");
    const text = seats.length ? seats.map(s => s.id).join(", ") : "Ряды " + label;
    const amount = seats.length ? seats.reduce((sum, s) => sum + s.price, 0)
      : show.seats.find(s => tierOf(s.id) === tier).price;
    name.append(node("i", "", "tier" + tier), node("span", text));
    row.append(name, node("strong", price(amount)));
    details.append(row);
  }

  const released = status === "cancelled" || status === "expired";
  const total = released ? 0 : (c.hold?.total ?? chosen.reduce((sum, s) => sum + s.price, 0));
  byId("total").textContent = price(total);
  const conflict = chosen.some(s => s.status !== "free");
  byId("notice").textContent = c.notice === "conflict"
    ? (conflict ? "Место уже занято. Бронь не создана. Уберите места с «!» или дождитесь их освобождения."
      : "Места снова свободны. Попробуйте забронировать их ещё раз.")
    : c.notice;
  primary.textContent = busy ? "Проверяем…" : finished ? "Новый выбор" : active
    ? "Подтвердить" : c.requestKey ? "Проверить бронь" : "Забронировать";
  primary.disabled = busy || !chosen.length;
  secondary.hidden = !active;
  secondary.disabled = busy;
  byId("hint").textContent = c.hold ? "" : "Бронь действует " + show.hold_seconds + " секунд";
  countdown();
}

function render() {
  viewers.forEach((button, i) => {
    button.setAttribute("aria-pressed", String(i === state.viewer));
    button.disabled = busy;
  });
  if (!show) return;
  drawMap(cart());
  drawTicket(cart());
}

async function api(path, options) {
  const response = await fetch("/api/" + path, { cache: "no-store", signal: AbortSignal.timeout(10000), ...options });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const error = new Error(typeof body.detail === "string" ? body.detail : "Ошибка запроса");
    error.status = response.status;
    throw error;
  }
  return response.json();
}

// A response from a poll started before a write must never overwrite that write.
async function refresh(force = false) {
  if (busy || (refreshing && !force)) return;
  refreshing = true;
  const version = ++generation;
  try {
    const pending = state.carts.filter(c => c.hold?.status === "held");
    const [snapshot, ...holds] = await Promise.all([
      api("show"), ...pending.map(c => api("holds/" + c.hold.id).catch(error => {
        if (error.status === 404) return null;
        throw error;
      })),
    ]);
    if (version !== generation) return;
    show = snapshot;
    serverOffset = Date.parse(show.server_time) - Date.now();
    holds.forEach((hold, i) => {
      pending[i].hold = hold;
      if (!hold) pending[i].notice = "Сервер не нашёл эту бронь. Выберите места заново.";
      else if (hold.status !== "held") pending[i].notice = "";
    });
    byId("sync").textContent = "Свободно " + show.seats.filter(s => s.status === "free").length + " из " + show.seats.length;
    byId("sync").className = "live";
    byId("title").textContent = show.title;
    byId("date").dateTime = show.starts_at;
    byId("date").textContent = dateFormat.format(new Date(show.starts_at)) + " мск";
    byId("venue").textContent = show.venue;
    save();
    render();
  } catch {
    if (version !== generation) return;
    byId("sync").textContent = "Нет связи";
    byId("sync").className = "";
    if (!show) byId("notice").textContent = "Схема недоступна. Пробуем подключиться снова…";
  } finally {
    if (version === generation) refreshing = false;
  }
}

async function submit(cancel = false) {
  if (busy || !show) return;
  const c = cart();
  if (c.hold && c.hold.status !== "held") {
    state.carts[state.viewer] = emptyCart();
    save();
    render();
    return;
  }
  busy = true;
  generation++;
  c.notice = "";
  render();
  try {
    if (c.hold) {
      const action = cancel ? "cancel" : "confirm";
      c.hold = await api("holds/" + c.hold.id + "/" + action, { method: "POST" });
    } else {
      // Preserve the key and exact selection across timeouts and reloads.
      c.requestKey ??= crypto.randomUUID();
      save();
      c.hold = await api("holds", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": c.requestKey },
        body: JSON.stringify({ seats: c.seats }),
      });
      c.requestKey = null;
    }
  } catch (error) {
    if (error.status >= 400 && error.status < 500) {
      c.requestKey = null;
      c.notice = error.status === 409 && !c.hold ? "conflict" : error.message;
    } else {
      c.notice = "Нет ответа от сервера. Проверьте соединение и повторите запрос.";
    }
  } finally {
    save();
    busy = false;
    render();
    await refresh(true);
  }
}

byId("primary").addEventListener("click", () => submit());
byId("secondary").addEventListener("click", () => submit(true));
byId("about").addEventListener("click", () => document.querySelector("dialog").showModal());
viewers.forEach((button, i) => button.addEventListener("click", () => {
  state.viewer = i;
  save();
  render();
  refresh(true);
}));

buildMap();
render();
refresh();
setInterval(countdown, 250);
setInterval(() => { if (!document.hidden) refresh(); }, 2000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(true); });
