/* Histórico: filtros à esquerda, abas CASOS / EVENTOS, tabela paginada e exportação Excel. */
(function () {
  "use strict";

  const ERC = window.ERC;
  const { h, api, config } = ERC;

  const form = document.querySelector("[data-history-filters]");
  const thead = document.querySelector("[data-thead]");
  const tbody = document.querySelector("[data-tbody]");
  const info = document.querySelector("[data-table-info]");
  const pages = document.querySelector("[data-pages]");
  const banner = document.querySelector("[data-history-banner]");
  const exportLink = document.querySelector("[data-export]");
  const filterError = document.querySelector("[data-filter-error]");
  const tabs = Array.from(document.querySelectorAll("[data-tab]"));
  const tableWrap = document.querySelector("[data-table-wrap]");

  const EMPTY = { dateFrom: "", dateTo: "", serial: "", status: "", directRun: "", origins: [], engineTypes: [] };
  const state = { kind: "cases", page: 1, filters: { ...EMPTY }, loading: 0 };

  const statusBadge = (code, text) => (code ? h("span", { class: `badge badge--${code}` }, text) : "—");
  const caseLink = (row) => h("a", { href: `/?case=${encodeURIComponent(row.caseId)}`, title: "Abrir no painel" }, row.engineSerial);

  const COLUMNS = {
    cases: [
      { title: "Nº de série", cls: "nowrap", render: caseLink },
      { title: "Visita", cls: "num", render: (r) => r.visitNumber },
      { title: "Tipo", cls: "nowrap", render: (r) => r.engineType || "—" },
      { title: "Origem", cls: "mid", render: (r) => r.originsText },
      { title: "Ocorrência", cls: "wide", render: (r) => r.occurrenceSummary || "—" },
      { title: "Reparo realizado", cls: "wide", render: (r) => r.repairSummary || "—" },
      { title: "Status", cls: "nowrap", render: (r) => statusBadge(r.currentStatus, r.statusDisplay) },
      { title: "Direct Run", render: (r) => r.directRunText },
      { title: "Retrab.", cls: "num", render: (r) => r.reworkCount },
      { title: "Abertura", cls: "nowrap", render: (r) => r.openedAtText },
      { title: "Encerramento", cls: "nowrap", render: (r) => r.closedAtText || "—" },
      { title: "Tempo de ciclo (HH:MM:SS)", cls: "num", render: (r) => r.cycleTime || "—" },
    ],
    events: [
      { title: "Data/hora", cls: "nowrap", render: (r) => r.occurredAtText },
      { title: "Nº de série", cls: "nowrap", render: caseLink },
      { title: "Visita", cls: "num", render: (r) => r.visitNumber },
      { title: "Tipo", cls: "nowrap", render: (r) => r.engineType || "—" },
      { title: "Evento", render: (r) => r.eventLabel },
      {
        title: "De → Para", cls: "nowrap",
        render: (r) => (r.fromStatus && r.fromStatus !== r.toStatus
          ? `${r.fromStatusDisplay} → ${r.toStatusDisplay}` : r.toStatusDisplay || "—"),
      },
      { title: "Usuário", cls: "nowrap", render: (r) => r.actor },
      { title: "Origem", cls: "mid", render: (r) => r.originLabel || "—" },
      {
        title: "Comentário / reparo", cls: "wide",
        render: (r) => [r.comment, r.repairDescription ? `Reparo: ${r.repairDescription}` : ""].filter(Boolean).join(" · ") || "—",
      },
      { title: "Direct Run", render: (r) => r.directRunText || "—" },
      { title: "Sistema", cls: "mono", render: (r) => r.sourceSystem },
    ],
  };

  // --- filtros -------------------------------------------------------------------------
  function multiValues(name) {
    return Array.from(form.querySelectorAll(`[data-multi="${name}"] input:checked`)).map((input) => input.value);
  }

  function readForm() {
    const data = new FormData(form);
    return {
      dateFrom: (data.get("dateFrom") || "").trim(),
      dateTo: (data.get("dateTo") || "").trim(),
      serial: (data.get("serial") || "").trim().toUpperCase(),
      status: data.get("status") || "",
      directRun: data.get("directRun") || "",
      origins: multiValues("origins"),
      engineTypes: multiValues("engineTypes"),
    };
  }

  function writeForm(filters) {
    form.elements.dateFrom.value = filters.dateFrom;
    form.elements.dateTo.value = filters.dateTo;
    form.elements.serial.value = filters.serial;
    form.elements.status.value = filters.status;
    form.elements.directRun.value = filters.directRun;
    for (const name of ["origins", "engineTypes"]) {
      form.querySelectorAll(`[data-multi="${name}"] input`).forEach((input) => {
        input.checked = filters[name].includes(input.value);
      });
    }
  }

  function queryFor(filters, extra = {}) {
    return { ...filters, ...extra };
  }

  function toSearchParams(query) {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(query)) {
      if (Array.isArray(value)) value.forEach((item) => params.append(key, item));
      else if (value !== "" && value !== null && value !== undefined) params.set(key, value);
    }
    return params;
  }

  function readUrl() {
    const params = new URLSearchParams(window.location.search);
    state.kind = params.get("tab") === "events" ? "events" : "cases";
    state.page = Math.max(1, parseInt(params.get("page") || "1", 10) || 1);
    state.filters = {
      dateFrom: params.get("dateFrom") || "",
      dateTo: params.get("dateTo") || "",
      serial: (params.get("serial") || "").toUpperCase(),
      status: params.get("status") || "",
      directRun: params.get("directRun") || "",
      origins: params.getAll("origins"),
      engineTypes: params.getAll("engineTypes"),
    };
  }

  function writeUrl() {
    const params = toSearchParams(queryFor(state.filters, { tab: state.kind === "events" ? "events" : "", page: state.page > 1 ? state.page : "" }));
    const query = params.toString();
    window.history.replaceState(null, "", query ? `?${query}` : window.location.pathname);
    const exportParams = toSearchParams(queryFor(state.filters, { kind: state.kind }));
    exportLink.href = `${config.exportUrl}?${exportParams.toString()}`;
  }

  function validate(filters) {
    if (filters.dateFrom && filters.dateTo && filters.dateTo < filters.dateFrom) {
      return "A data final não pode ser anterior à data inicial.";
    }
    return "";
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const filters = readForm();
    const error = validate(filters);
    filterError.textContent = error;
    filterError.hidden = !error;
    if (error) return;
    state.filters = filters;
    state.page = 1;
    load();
  });

  form.querySelectorAll("[data-clear]").forEach((button) => {
    button.addEventListener("click", () => {
      const name = button.dataset.clear;
      if (name === "origins" || name === "engineTypes") {
        form.querySelectorAll(`[data-multi="${name}"] input`).forEach((input) => { input.checked = false; });
      } else {
        form.elements[name].value = "";
      }
    });
  });

  form.elements.serial.addEventListener("input", () => {
    form.elements.serial.value = form.elements.serial.value.toUpperCase().replace(/[^A-Z0-9]/g, "");
  });

  tabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      if (state.kind === tab.dataset.tab) return;
      state.kind = tab.dataset.tab;
      state.page = 1;
      load();
    });
  });

  function renderTabs() {
    tabs.forEach((tab) => {
      const active = tab.dataset.tab === state.kind;
      tab.classList.toggle("is-active", active);
      tab.setAttribute("aria-selected", active ? "true" : "false");
    });
  }

  // --- opções dos filtros ---------------------------------------------------------------------
  async function loadOptions() {
    const result = await api("/history/options");
    const data = result.data || {};
    const fillMulti = (name, options) => {
      const box = ERC.clear(form.querySelector(`[data-multi="${name}"]`));
      if (!options.length) {
        box.append(h("p", { class: "multi__empty" }, result.ok ? "Sem dados ainda." : "Indisponível."));
        return;
      }
      options.forEach((option) => box.append(h("label", { class: "multi__item" },
        h("input", { type: "checkbox", value: option.value }), option.label)));
    };
    fillMulti("engineTypes", data.engineTypes || []);
    fillMulti("origins", data.origins || []);
    const fillSelect = (select, options) => {
      ERC.clear(select).append(...options.map((option) => h("option", { value: option.value }, option.label)));
    };
    fillSelect(form.elements.status, data.statuses || [{ value: "", label: "Todos" }]);
    fillSelect(form.elements.directRun, data.directRun || [{ value: "", label: "Todos" }]);
    // Valores vindos da URL que ainda não existem como opção continuam selecionáveis.
    for (const name of ["origins", "engineTypes"]) {
      const box = form.querySelector(`[data-multi="${name}"]`);
      state.filters[name].forEach((value) => {
        if (!box.querySelector(`input[value="${CSS.escape(value)}"]`)) {
          const empty = box.querySelector(".multi__empty");
          if (empty) empty.remove();
          box.append(h("label", { class: "multi__item" }, h("input", { type: "checkbox", value }), value));
        }
      });
    }
    writeForm(state.filters);
  }

  // --- tabela -------------------------------------------------------------------------------------
  function renderHead() {
    ERC.clear(thead).append(h("tr", {}, COLUMNS[state.kind].map((column) => h("th", { scope: "col" }, column.title))));
  }

  function renderRows(rows) {
    const columns = COLUMNS[state.kind];
    ERC.clear(tbody);
    if (!rows.length) {
      tbody.append(h("tr", {}, h("td", { class: "table__empty", colspan: columns.length }, "Nenhum registro para os filtros.")));
      return;
    }
    rows.forEach((row) => {
      tbody.append(h("tr", {}, columns.map((column) => {
        const value = column.render(row);
        return h("td", { class: column.cls || null }, value === null || value === undefined ? "—" : value);
      })));
    });
  }

  function renderPages(data) {
    ERC.clear(pages);
    if (!data.available || data.pages <= 1) return;
    const button = (label, page, current = false) => h("button", {
      type: "button",
      class: `pages__btn${current ? " is-current" : ""}`,
      disabled: current || page < 1 || page > data.pages,
      "aria-current": current ? "page" : null,
      onclick: () => { state.page = page; load(); },
    }, label);
    pages.append(button("‹", data.page - 1));
    const wanted = new Set([1, data.pages, data.page - 2, data.page - 1, data.page, data.page + 1, data.page + 2]);
    let last = 0;
    Array.from(wanted).filter((page) => page >= 1 && page <= data.pages).sort((a, b) => a - b).forEach((page) => {
      if (page - last > 1) pages.append(h("span", { class: "pages__gap" }, "…"));
      pages.append(button(String(page), page, page === data.page));
      last = page;
    });
    pages.append(button("›", data.page + 1));
  }

  async function load() {
    const ticket = ++state.loading;
    renderTabs();
    renderHead();
    writeUrl();
    tableWrap.setAttribute("aria-busy", "true");
    const result = await api(`/history/${state.kind}`, { query: queryFor(state.filters, { page: state.page }) });
    if (ticket !== state.loading) return;
    tableWrap.setAttribute("aria-busy", "false");
    const data = result.data || {};
    if (!result.ok || !data.available) {
      banner.textContent = data.message || "SEM CONEXÃO COM O BANCO";
      banner.hidden = false;
      ERC.setLive(false);
      renderRows([]);
      info.textContent = "";
      ERC.clear(pages);
      return;
    }
    ERC.setLive(true);
    state.page = data.page;
    writeUrl();
    banner.textContent = data.message || "";
    banner.hidden = !data.message;
    renderRows(data.rows);
    renderPages(data);
    const label = state.kind === "cases" ? "visita(s)" : "evento(s)";
    info.textContent = data.total
      ? `${data.total} ${label} · página ${data.page} de ${data.pages}${data.truncated ? " · limite atingido" : ""}`
      : `0 ${label}`;
  }

  readUrl();
  loadOptions().then(load);
})();
