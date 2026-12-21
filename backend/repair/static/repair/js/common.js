/* Engine Repair Control - utilitários comuns das páginas (sem dependências).
 *
 * Regras de segurança da interface:
 *  - nenhum dado do servidor entra como HTML: tudo passa por textContent (ERC.h);
 *  - comandos enviam o token CSRF do Django e uma chave de idempotência por
 *    abertura de popup (duplo clique ou reenvio nunca gravam duas vezes).
 */
(function () {
  "use strict";

  const ERC = (window.ERC = window.ERC || {});

  ERC.config = (function readConfig() {
    const node = document.getElementById("erc-config");
    if (!node) return {};
    try {
      return JSON.parse(node.textContent);
    } catch (error) {
      return {};
    }
  })();

  // --- DOM ----------------------------------------------------------------
  ERC.h = function h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    if (attrs) {
      for (const [key, value] of Object.entries(attrs)) {
        if (value === null || value === undefined || value === false) continue;
        if (key === "class") el.className = value;
        else if (key === "text") el.textContent = String(value);
        else if (key === "dataset") Object.assign(el.dataset, value);
        else if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2), value);
        else if (value === true) el.setAttribute(key, "");
        else el.setAttribute(key, String(value));
      }
    }
    for (const child of children.flat(Infinity)) {
      if (child === null || child === undefined || child === false) continue;
      el.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return el;
  };

  ERC.clear = function clear(el) {
    if (el) el.replaceChildren();
    return el;
  };

  ERC.debounce = function debounce(fn, ms) {
    let timer = null;
    return function debounced(...args) {
      clearTimeout(timer);
      timer = setTimeout(() => fn.apply(this, args), ms);
    };
  };

  // --- identificadores e tempo -------------------------------------------------
  ERC.uuid = function uuid() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") return window.crypto.randomUUID();
    const bytes = new Uint8Array(16);
    window.crypto.getRandomValues(bytes);
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  };

  // Diferença entre o relógio do servidor e o do navegador (ms).
  ERC.serverOffset = 0;
  ERC.syncClock = function syncClock(isoText) {
    const server = Date.parse(isoText || "");
    if (!Number.isNaN(server)) ERC.serverOffset = server - Date.now();
  };
  ERC.now = function now() {
    return Date.now() + ERC.serverOffset;
  };

  const pad2 = (n) => String(n).padStart(2, "0");
  ERC.hms = function hms(totalSeconds) {
    const s = Math.max(0, Math.floor(totalSeconds));
    return `${pad2(Math.floor(s / 3600))}:${pad2(Math.floor((s % 3600) / 60))}:${pad2(s % 60)}`;
  };

  const clockFormat = (function makeFormatter() {
    try {
      return new Intl.DateTimeFormat("pt-BR", {
        timeZone: ERC.config.timeZone || undefined,
        day: "2-digit", month: "2-digit", year: "numeric",
        hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false,
      });
    } catch (error) {
      return new Intl.DateTimeFormat("pt-BR", { dateStyle: "short", timeStyle: "medium" });
    }
  })();
  ERC.formatClock = (ms) => clockFormat.format(new Date(ms)).replace(",", "");

  function tickClock() {
    const node = document.querySelector("[data-clock]");
    if (node) node.textContent = ERC.formatClock(ERC.now());
  }
  tickClock();
  setInterval(tickClock, 1000);

  ERC.setLive = function setLive(online, text) {
    const root = document.querySelector("[data-live-indicator]");
    if (!root) return;
    root.classList.toggle("is-offline", !online);
    const label = root.querySelector("[data-live-text]");
    if (label) label.textContent = text || (online ? `DADOS AO VIVO · ATUALIZA ${ERC.config.refreshSeconds || 30} S` : "SEM CONEXÃO");
  };

  // --- API ------------------------------------------------------------------------
  ERC.csrfToken = function csrfToken() {
    const match = document.cookie.split(";").map((part) => part.trim()).find((part) => part.startsWith("csrftoken="));
    return match ? decodeURIComponent(match.slice("csrftoken=".length)) : "";
  };

  ERC.api = async function api(path, options = {}) {
    const url = new URL((ERC.config.api || "/api/v1") + path, window.location.origin);
    for (const [key, value] of Object.entries(options.query || {})) {
      if (Array.isArray(value)) value.forEach((item) => url.searchParams.append(key, item));
      else if (value !== undefined && value !== null && value !== "") url.searchParams.set(key, value);
    }
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), options.timeoutMs || 20000);
    const init = {
      method: options.method || "GET",
      headers: { Accept: "application/json" },
      credentials: "same-origin",
      cache: "no-store",
      signal: controller.signal,
    };
    if (options.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.headers["X-CSRFToken"] = ERC.csrfToken();
      init.body = JSON.stringify(options.body);
    }
    let response;
    try {
      response = await fetch(url, init);
    } catch (error) {
      clearTimeout(timeout);
      return {
        ok: false, status: 0,
        data: { success: false, resultCode: "NETWORK_ERROR", message: "Sem comunicação com o servidor. Verifique a rede e tente de novo." },
      };
    }
    clearTimeout(timeout);
    let data;
    try {
      data = await response.json();
    } catch (error) {
      data = { success: false, resultCode: "BAD_RESPONSE", message: `Resposta inesperada do servidor (HTTP ${response.status}).` };
    }
    if (data && data.generatedAt) ERC.syncClock(data.generatedAt);
    return { ok: response.ok, status: response.status, data: data || {} };
  };

  // --- Toasts ---------------------------------------------------------------------
  ERC.toast = function toast(message, kind = "ok", ms = 5000) {
    const root = document.querySelector("[data-toast-root]");
    if (!root || !message) return;
    const node = ERC.h("div", { class: `toast toast--${kind}`, role: kind === "error" ? "alert" : "status" }, message);
    root.append(node);
    setTimeout(() => node.remove(), ms);
  };

  // --- Modais ---------------------------------------------------------------------
  const FOCUSABLE = "a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])";

  /**
   * Abre um popup. `body` é um Node; `actions` = [{label, kind, submit, onClick}].
   * A ação `submit` dispara `onSubmit(ctl)` (Enter também envia).
   */
  ERC.modal = function modal({ title, body, actions = [], wide = false, onSubmit, onClose }) {
    const root = document.querySelector("[data-modal-root]") || document.body;
    const previousFocus = document.activeElement;
    const titleId = `modal-title-${ERC.uuid().slice(0, 8)}`;
    const errorBox = ERC.h("p", { class: "form-error", role: "alert", hidden: true });
    let busy = false;

    const buttons = actions.map((action) => ERC.h("button", {
      type: action.submit ? "submit" : "button",
      class: `btn btn--${action.kind || "outline"}`,
      onclick: action.submit ? null : () => (action.onClick ? action.onClick(ctl) : ctl.close()),
    }, action.label));

    const form = ERC.h("form", { class: "modal__form", novalidate: true },
      ERC.h("div", { class: "modal__body" }, errorBox, body),
      buttons.length ? ERC.h("div", { class: "modal__foot" }, buttons) : null);
    const dialog = ERC.h("div", { class: `modal${wide ? " modal--wide" : ""}`, role: "dialog", "aria-modal": "true", "aria-labelledby": titleId },
      ERC.h("div", { class: "modal__head" },
        ERC.h("h2", { class: "modal__title", id: titleId }, title),
        ERC.h("button", { type: "button", class: "modal__close", "aria-label": "Fechar", onclick: () => ctl.close() }, "×")),
      form);
    const overlay = ERC.h("div", { class: "modal-overlay" }, dialog);

    const ctl = {
      el: dialog,
      form,
      close() {
        if (busy) return;
        overlay.remove();
        document.removeEventListener("keydown", onKey, true);
        if (onClose) onClose();
        if (previousFocus && typeof previousFocus.focus === "function") previousFocus.focus();
      },
      setBusy(value) {
        busy = Boolean(value);
        buttons.forEach((button) => { button.disabled = busy; });
        dialog.setAttribute("aria-busy", busy ? "true" : "false");
      },
      setError(message) {
        errorBox.textContent = message || "";
        errorBox.hidden = !message;
        if (message) errorBox.scrollIntoView({ block: "nearest" });
      },
      get busy() { return busy; },
    };

    function onKey(event) {
      if (event.key === "Escape") {
        // Fecha só o popup (o dock por trás continua aberto).
        event.preventDefault();
        event.stopPropagation();
        ctl.close();
      } else if (event.key === "Tab") {
        const items = Array.from(dialog.querySelectorAll(FOCUSABLE)).filter((el) => el.offsetParent !== null);
        if (!items.length) return;
        const first = items[0];
        const last = items[items.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
    }

    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (busy || !onSubmit) return;
      onSubmit(ctl);
    });
    overlay.addEventListener("mousedown", (event) => { if (event.target === overlay) ctl.close(); });
    document.addEventListener("keydown", onKey, true);
    root.append(overlay);
    const firstField = dialog.querySelector("input:not([type=hidden]):not([disabled]), select:not([disabled]), textarea:not([disabled])");
    (firstField || dialog.querySelector(".modal__close")).focus();
    return ctl;
  };

  // --- campos de formulário ---------------------------------------------------------
  ERC.field = function field(label, control, hint) {
    return ERC.h("label", { class: "field" },
      ERC.h("span", { class: "field__label" }, label),
      control,
      hint ? ERC.h("span", { class: "field__hint" }, hint) : null);
  };

  ERC.textarea = function textarea(name, { required = true, maxLength = 1000, minLength = 0, placeholder = "", value = "" } = {}) {
    const area = ERC.h("textarea", { class: "textarea", name, maxlength: maxLength, placeholder, required });
    area.value = value;
    const counter = ERC.h("span", { class: "field__counter", "aria-live": "polite" });
    const update = () => {
      const length = area.value.trim().length;
      counter.textContent = minLength ? `${length}/${maxLength} · mínimo ${minLength}` : `${length}/${maxLength}`;
      counter.classList.toggle("is-short", minLength > 0 && length < minLength);
    };
    area.addEventListener("input", update);
    update();
    const wrapper = ERC.h("div", {}, area, counter);
    wrapper.control = area;
    return wrapper;
  };

  ERC.select = function select(name, options, { placeholder, value = "" } = {}) {
    const node = ERC.h("select", { class: "select", name },
      placeholder !== undefined ? ERC.h("option", { value: "" }, placeholder) : null,
      options.map((option) => ERC.h("option", { value: option.value }, option.label)));
    node.value = value;
    return node;
  };

  ERC.markInvalid = function markInvalid(control, invalid) {
    if (control) control.setAttribute("aria-invalid", invalid ? "true" : "false");
    return invalid;
  };
})();
