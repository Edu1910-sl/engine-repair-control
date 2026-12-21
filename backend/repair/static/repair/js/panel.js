/* Painel de operações: KPIs, 3 colunas de cards, dock de detalhes e popups de ação.
 * Equivale às views Perspective do projeto original (card, item de ocorrência,
 * detalhes do caso, cadastro de NOK e popups de reparo e de ocorrência).
 */
(function () {
  "use strict";

  const { h, api, config } = window.ERC;
  const ERC = window.ERC;
  const STATUSES = ["NOK", "IN_REPAIR", "REPAIRED"];
  const user = config.user || {};
  const catalog = config.catalog || { engineTypes: [], origins: [], repairLocations: [] };
  const SERIAL_RE = /^[A-Z0-9]{6,15}$/;

  const state = {
    filters: { search: "", engineType: "", origin: "" },
    pages: { NOK: 1, IN_REPAIR: 1, REPAIRED: 1 },
    counts: null,
    dockCaseId: null,
    dockData: null,
    refreshing: false,
    pending: false,
  };

  // --- referências do DOM --------------------------------------------------------
  const columns = {};
  document.querySelectorAll("[data-column]").forEach((root) => {
    const status = root.dataset.column;
    columns[status] = {
      root,
      cards: root.querySelector("[data-cards]"),
      prev: root.querySelector("[data-page='prev']"),
      next: root.querySelector("[data-page='next']"),
      label: root.querySelector("[data-page-label]"),
      count: root.querySelector("[data-column-count]"),
    };
    columns[status].prev.addEventListener("click", () => changePage(status, -1));
    columns[status].next.addEventListener("click", () => changePage(status, 1));
  });
  const dock = document.querySelector("[data-dock]");
  const dockBackdrop = document.querySelector("[data-dock-backdrop]");
  const banner = document.querySelector("[data-connection-banner]");

  const originOptions = (catalog.origins || []).map((origin) => ({ value: origin.code, label: origin.label }));
  const typeOptions = (catalog.engineTypes || []).map((value) => ({ value, label: value }));
  const locationOptions = (catalog.repairLocations || []).map((value) => ({ value, label: value }));
  const originLabel = (code) => (originOptions.find((item) => item.value === code) || { label: code || "Não informado" }).label;

  // --- filtros (persistidos na URL) -----------------------------------------------
  function readFiltersFromUrl() {
    const params = new URLSearchParams(window.location.search);
    for (const key of Object.keys(state.filters)) state.filters[key] = params.get(key) || "";
    const linked = parseInt(params.get("case") || "", 10);
    state.linkedCase = Number.isInteger(linked) && linked > 0 ? linked : null;
    document.querySelectorAll("[data-filter]").forEach((control) => {
      control.value = state.filters[control.dataset.filter] || "";
    });
  }

  function writeFiltersToUrl() {
    const params = new URLSearchParams();
    for (const [key, value] of Object.entries(state.filters)) if (value) params.set(key, value);
    const query = params.toString();
    window.history.replaceState(null, "", query ? `?${query}` : window.location.pathname);
  }

  function applyFilters() {
    document.querySelectorAll("[data-filter]").forEach((control) => {
      state.filters[control.dataset.filter] = control.value.trim();
    });
    STATUSES.forEach((status) => { state.pages[status] = 1; });
    writeFiltersToUrl();
    refresh();
  }

  const debouncedFilters = ERC.debounce(applyFilters, 350);
  document.querySelectorAll("[data-filter]").forEach((control) => {
    control.addEventListener(control.tagName === "SELECT" ? "change" : "input", () => {
      if (control.dataset.filter === "search") control.value = control.value.toUpperCase();
      debouncedFilters();
    });
  });

  function changePage(status, delta) {
    state.pages[status] = Math.max(1, state.pages[status] + delta);
    refresh();
  }

  // --- leitura e renderização ----------------------------------------------------------
  async function refresh() {
    if (state.refreshing) {
      state.pending = true;
      return;
    }
    state.refreshing = true;
    try {
      const query = state.filters;
      const [summary, ...queues] = await Promise.all([
        api("/summary", { query }),
        ...STATUSES.map((status) => api(`/queue/${status}`, { query: { ...query, page: state.pages[status] } })),
      ]);
      renderSummary(summary);
      let stepBack = false;
      STATUSES.forEach((status, index) => {
        const result = queues[index];
        if (result.ok && result.data.available && state.pages[status] > 1 && !result.data.cards.length) {
          state.pages[status] -= 1;
          stepBack = true;
        }
        renderQueue(status, result);
      });
      const online = summary.ok && summary.data.available && queues.every((q) => q.ok && q.data.available);
      ERC.setLive(online);
      if (banner) banner.hidden = online;
      if (stepBack) state.pending = true;
      if (state.dockCaseId) await loadDock(state.dockCaseId, { quiet: true });
    } finally {
      state.refreshing = false;
      if (state.pending) {
        state.pending = false;
        refresh();
      }
    }
  }

  function renderSummary(result) {
    const data = result.data || {};
    const display = data.display || {};
    document.querySelectorAll("[data-kpi]").forEach((node) => {
      node.textContent = result.ok && data.available ? display[node.dataset.kpi] : "—";
    });
    state.counts = result.ok && data.available ? data.counts : null;
    const countNode = document.querySelector("[data-case-count]");
    if (countNode) {
      countNode.textContent = state.counts
        ? `${state.counts.nok + state.counts.inRepair + state.counts.repaired} CASOS EXIBIDOS`
        : "— CASOS EXIBIDOS";
    }
    const perStatus = state.counts ? { NOK: state.counts.nok, IN_REPAIR: state.counts.inRepair, REPAIRED: state.counts.repaired } : {};
    STATUSES.forEach((status) => {
      columns[status].count.textContent = perStatus[status] === undefined ? "" : `(${perStatus[status]})`;
    });
    renderLineChip(data.line);
  }

  function renderLineChip(line) {
    const chip = document.querySelector("[data-line-chip]");
    if (!chip) return;
    chip.classList.remove("is-live", "is-stale");
    if (!line || !line.available || line.ageSeconds === null) {
      chip.textContent = "LINHA: SEM LEITURA";
      return;
    }
    if (line.ageSeconds <= 75) {
      chip.classList.add("is-live");
      chip.textContent = `LINHA AO VIVO · LEITURA HÁ ${line.ageSeconds}S`;
    } else {
      chip.classList.add("is-stale");
      const minutes = Math.round(line.ageSeconds / 60);
      chip.textContent = minutes >= 120 ? "LINHA: LEITURA ANTIGA" : `LINHA: LEITURA HÁ ${minutes} MIN`;
    }
  }

  function renderQueue(status, result) {
    const column = columns[status];
    const data = result.data || {};
    ERC.clear(column.cards);
    if (!result.ok || !data.available) {
      column.cards.append(h("p", { class: "column__empty" }, data.message || "SEM CONEXÃO COM O BANCO"));
      column.prev.disabled = state.pages[status] <= 1;
      column.next.disabled = true;
      return;
    }
    const filtered = Object.values(state.filters).some(Boolean);
    if (!data.cards.length) {
      column.cards.append(h("p", { class: "column__empty" }, filtered ? "Nenhum motor para os filtros." : "Nenhum motor neste status."));
    }
    data.cards.forEach((card) => column.cards.append(renderCard(card)));
    column.prev.disabled = data.page <= 1;
    column.next.disabled = !data.hasMore;
    column.label.textContent = `PÁGINA ${data.page} · ATÉ ${data.pageSize} MOTORES`;
    tickCountdowns();
  }

  function forecastBlock(prediction) {
    if (!prediction || !prediction.visible) return null;
    const value = h("div", { class: "forecast__value" }, prediction.value);
    if (prediction.countdown && prediction.dueAt) {
      value.dataset.due = prediction.dueAt;
      value.dataset.mode = prediction.countdown;
    } else if (!prediction.dueAt && prediction.type !== "REWORK") {
      value.classList.add("is-muted");
    }
    if (prediction.value === "Prazo atingido") value.classList.add("is-due");
    return h("div", { class: `forecast forecast--${prediction.type}` },
      h("div", { class: "forecast__title" }, prediction.title),
      value,
      prediction.at ? h("div", { class: "forecast__at" }, prediction.at) : null,
      prediction.detail ? h("div", { class: "forecast__detail" }, prediction.detail) : null);
  }

  function renderCard(card, { inDock = false } = {}) {
    const forecast = forecastBlock(card.prediction);
    const plain = card.currentStatus === "REPAIRED" && !forecast;
    const idBlock = plain
      ? h("div", { class: "card__id" },
        h("span", { class: "card__serial" }, card.engineSerial),
        h("span", { class: "card__visit" }, `VISITA ${card.visitNumber}`),
        h("span", { class: "card__type" }, card.engineType || "—"))
      : h("div", { class: "card__id" },
        h("div", { class: "card__serial" }, card.engineSerial),
        h("div", { class: "card__visit" }, `VISITA ${card.visitNumber}`),
        h("div", { class: "card__type" }, card.engineType || "—"));

    const badges = h("div", { class: "card__badges" },
      h("span", { class: `badge badge--${card.currentStatus}` }, card.statusDisplay),
      card.reworkCount > 0 ? h("span", { class: "badge badge--rework" }, `RETRABALHO ${card.reworkCount}`) : null,
      card.entryMode && card.entryMode !== "LOCAL_NOK" ? h("span", { class: "badge badge--external" }, card.entryModeLabel) : null);

    let content;
    if (card.currentStatus === "REPAIRED") {
      content = h("p", { class: "card__summary" }, card.summaryText);
    } else {
      content = h("ul", { class: "card__devs" },
        card.occurrenceLines.map((line) => h("li", { class: "card__dev", title: `${line.originLabel}: ${line.description}` },
          card.occurrenceLines.length > 1 || line.origin !== card.origin ? h("span", { class: "card__dev-origin" }, line.originLabel) : null,
          line.description)),
        card.moreDeviations > 0 ? h("li", { class: "card__more" }, `+${card.moreDeviations} desvio(s) · ver detalhes`) : null);
    }

    const node = h(inDock ? "div" : "article", {
      class: `card card--${card.currentStatus}${inDock ? " dock__card" : ""}${state.dockCaseId === card.caseId && !inDock ? " is-selected" : ""}`,
      tabindex: inDock ? null : "0",
      role: inDock ? null : "button",
      "aria-label": inDock ? null : `Motor ${card.engineSerial}, visita ${card.visitNumber}, ${card.statusDisplay}. Abrir detalhes.`,
      dataset: { caseId: String(card.caseId) },
    },
    h("div", { class: `card__top${forecast ? "" : " card__top--plain"}` }, idBlock, forecast),
    badges,
    content,
    h("div", { class: "card__foot" },
      h("span", {}, card.metaText),
      h("span", { class: "card__origin" }, `ORIGEM ${card.originLabel}`)));
    if (!inDock) {
      node.addEventListener("click", () => openDock(card.caseId));
      node.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          openDock(card.caseId);
        }
      });
    }
    return node;
  }

  // Cronômetros: HH:MM:SS a cada segundo; minutos para origens de tempo fixo / takt.
  function tickCountdowns() {
    const now = ERC.now();
    document.querySelectorAll("[data-due]").forEach((node) => {
      const left = (Date.parse(node.dataset.due) - now) / 1000;
      if (Number.isNaN(left)) return;
      if (left <= 0) {
        node.textContent = "Prazo atingido";
        node.classList.add("is-due");
      } else {
        node.textContent = node.dataset.mode === "HMS" ? ERC.hms(left) : `${Math.ceil(left / 60)} min`;
        node.classList.remove("is-due");
      }
    });
  }
  setInterval(tickCountdowns, 1000);

  // --- dock de detalhes ---------------------------------------------------------------
  async function openDock(caseId) {
    state.dockCaseId = caseId;
    document.querySelectorAll(".card.is-selected").forEach((node) => node.classList.remove("is-selected"));
    document.querySelectorAll(`.card[data-case-id="${CSS.escape(String(caseId))}"]`).forEach((node) => node.classList.add("is-selected"));
    dock.hidden = false;
    dockBackdrop.hidden = false;
    ERC.clear(dock).append(h("div", { class: "dock__body" }, h("p", { class: "dock__notice" }, "Carregando…")));
    dock.focus();
    await loadDock(caseId);
  }

  function closeDock() {
    if (state.linkedCase) {
      state.linkedCase = null;
      writeFiltersToUrl();
    }
    state.dockCaseId = null;
    state.dockData = null;
    dock.hidden = true;
    dockBackdrop.hidden = true;
    document.querySelectorAll(".card.is-selected").forEach((node) => node.classList.remove("is-selected"));
  }
  dockBackdrop.addEventListener("click", closeDock);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !dock.hidden && !document.querySelector(".modal-overlay")) closeDock();
  });

  async function loadDock(caseId, { quiet = false } = {}) {
    const result = await api(`/cases/${caseId}`);
    if (state.dockCaseId !== caseId) return;
    if (result.status === 404) {
      closeDock();
      ERC.toast("Visita não encontrada.", "error");
      return;
    }
    if (!result.ok || !result.data.available) {
      if (!quiet) {
        ERC.clear(dock).append(dockHead(null), h("div", { class: "dock__body" },
          h("p", { class: "form-error" }, (result.data && result.data.message) || "SEM CONEXÃO COM O BANCO")));
      }
      return;
    }
    state.dockData = result.data;
    const scroll = dock.scrollTop;
    renderDock(result.data);
    if (quiet) dock.scrollTop = scroll;
  }

  function dockHead(data) {
    const title = data ? data.case.engineSerial : "Motor";
    const sub = data ? `VISITA ${data.case.visitNumber} · ${data.case.engineType || "—"} · ${data.case.statusDisplay}` : "";
    return h("div", { class: "dock__head" },
      h("div", {}, h("h2", { class: "dock__title" }, title), h("div", { class: "dock__sub" }, sub)),
      h("button", { type: "button", class: "dock__close", "aria-label": "Fechar detalhes", onclick: closeDock }, "×"));
  }

  function fact(label, value) {
    return [h("dt", {}, label), h("dd", {}, value === null || value === undefined || value === "" ? "—" : String(value))];
  }

  function renderDock(data) {
    const info = data.case;
    const card = data.card;
    const actions = h("div", { class: "dock__actions" });
    const can = card.actions || {};
    if (!info.isOpen) {
      actions.append(h("p", { class: "dock__notice" }, `Visita encerrada como OK em ${info.closedAtText}.`));
    } else if (!user.canOperate) {
      actions.append(h("p", { class: "dock__notice" },
        user.authenticated ? "Seu usuário pode consultar, mas não movimentar motores." : "Modo leitura. ",
        user.authenticated ? null : h("a", { href: config.loginUrl }, "Entre para movimentar este motor.")));
    } else {
      if (can.startRepair) actions.append(actionButton("INICIAR REPARO", "warning", () => startRepairModal(data)));
      if (can.completeRepair) actions.append(actionButton("CONCLUIR REPARO", "primary", () => completeRepairModal(data)));
      if (can.confirmOk) actions.append(actionButton("APROVAR TESTE · OK", "success", () => confirmOkModal(data)));
      if (can.returnToNok) actions.append(actionButton("REPROVAR TESTE · NOK", "danger", () => returnToNokModal(data)));
      if (can.directOk && user.canDirectOk) actions.append(actionButton("OK DIRETO", "outline", () => directOkModal(data)));
      if (can.addOccurrence) actions.append(actionButton("ADICIONAR OCORRÊNCIA", "outline", () => addOccurrenceModal(data)));
      if (can.addComment) actions.append(actionButton("COMENTAR", "outline", () => addCommentModal(data)));
    }

    const facts = h("dl", { class: "facts" },
      fact("Entrada", info.entryModeLabel),
      fact("Origem da visita", info.originLabel),
      fact("Abertura", info.openedAtText),
      fact("No status desde", info.statusAtText),
      fact("Retrabalhos", info.reworkCount),
      fact("Direct Run", info.directRunText),
      fact("Primeiro reparo", info.firstRepairedAtText),
      fact("Último reparo", info.lastRepairedAtText),
      fact("OK em", info.okAtText),
      fact("Criado por", info.createdBy),
      fact("Última alteração", `${info.updatedAtText} · ${info.updatedBy}`),
      fact("Versão", info.rowVersion));

    const ndrNotice = data.ndr && data.ndr.ndr
      ? h("p", { class: "notice notice--warn" }, `NDR permanente: ${data.ndr.message}`)
      : null;

    const occurrences = h("ul", { class: "list" }, data.occurrences.map((item) => h("li", { class: "list__item" },
      h("div", { class: "list__meta" }, `${item.originLabel} · ${item.createdAtText} · ${item.createdBy}`),
      h("div", {}, item.description))));

    const events = h("ol", { class: "timeline" }, data.events.map((event) => {
      const lines = [];
      if (event.repairDescription) lines.push(`Reparo: ${event.repairDescription}`);
      if (event.repairLocation) lines.push(`Local: ${event.repairLocation}`);
      if (event.directRunText) lines.push(`Direct Run: ${event.directRunText}`);
      if (event.comment) lines.push(event.comment);
      const statusText = event.fromStatus && event.toStatus && event.fromStatus !== event.toStatus
        ? ` (${event.fromStatusDisplay} → ${event.toStatusDisplay})` : "";
      return h("li", { class: `timeline__item timeline__item--${event.toStatus || ""}` },
        h("div", { class: "timeline__title" }, `${event.eventLabel}${statusText}`),
        h("div", { class: "list__meta" }, [event.occurredAtText, event.actor, event.originLabel].filter(Boolean).join(" · ")),
        lines.length ? h("div", { class: "timeline__text" }, lines.join("\n")) : null);
    }));

    ERC.clear(dock).append(
      dockHead(data),
      h("div", { class: "dock__body" },
        renderCard(card, { inDock: true }),
        h("section", { class: "panel-box" }, h("h3", { class: "panel-box__title" }, "Ações"), actions),
        ndrNotice,
        h("section", { class: "panel-box" }, h("h3", { class: "panel-box__title" }, "Dados da visita"), facts),
        h("section", { class: "panel-box" }, h("h3", { class: "panel-box__title" }, `Desvios (${data.occurrences.length})`), occurrences),
        h("section", { class: "panel-box" }, h("h3", { class: "panel-box__title" }, "Linha do tempo"), events)));
    tickCountdowns();
  }

  function actionButton(label, kind, onClick) {
    return h("button", { type: "button", class: `btn btn--${kind}`, onclick: onClick }, label);
  }

  // --- comandos -------------------------------------------------------------------------
  async function sendCommand(ctl, path, body, onSuccess) {
    ctl.setError("");
    ctl.setBusy(true);
    const result = await api(path, { method: "POST", body });
    ctl.setBusy(false);
    const data = result.data || {};
    if (data.success) {
      ctl.close();
      ERC.toast(data.message || "Registrado.", data.resultCode === "DUPLICATE_COMMAND" ? "warn" : "ok");
      if (data.ndrKept) ERC.toast("NDR mantido: este motor já teve Direct Run 'Não' e continua NDR.", "warn", 8000);
      if (onSuccess) onSuccess(data);
      refresh();
      return;
    }
    if (result.status === 401) {
      ctl.setError("Sua sessão expirou. Entre novamente para continuar.");
      return;
    }
    if (["CONCURRENCY_CONFLICT", "CASE_CLOSED", "INVALID_TRANSITION", "CASE_NOT_FOUND"].includes(data.resultCode)) {
      ctl.close();
      ERC.toast(data.message || "O motor foi alterado por outra ação. Dados atualizados.", "error", 8000);
      refresh();
      return;
    }
    ctl.setError(data.message || "Não foi possível gravar.");
  }

  const caseTitle = (data) => `${data.case.engineSerial} · VISITA ${data.case.visitNumber}`;

  function startRepairModal(data) {
    const key = ERC.uuid();
    ERC.modal({
      title: "Iniciar reparo",
      body: h("p", { class: "modal__lead" }, `Confirmar a chegada do motor ${caseTitle(data)} à mecânica? O status passa para EM REPARO.`),
      actions: [{ label: "CANCELAR" }, { label: "INICIAR REPARO", kind: "warning", submit: true }],
      onSubmit: (ctl) => sendCommand(ctl, `/cases/${data.case.caseId}/start-repair`, {
        rowVersion: data.case.rowVersion, idempotencyKey: key,
      }),
    });
  }

  async function completeRepairModal(data) {
    const key = ERC.uuid();
    const description = ERC.textarea("repairDescription", { placeholder: "O que foi feito no motor (peças trocadas, ajustes...)" });
    const yes = h("input", { type: "radio", name: "directRun", value: "true" });
    const no = h("input", { type: "radio", name: "directRun", value: "false" });
    const ndrBox = h("div", {});
    const choice = h("div", { class: "choice-group", role: "radiogroup", "aria-label": "Direct Run" },
      h("label", { class: "choice" }, yes, "Sim (DR)"),
      h("label", { class: "choice" }, no, "Não (NDR)"));
    ERC.modal({
      title: "Concluir reparo",
      body: h("div", {},
        h("p", { class: "modal__lead" }, `Motor ${caseTitle(data)} → AGUARDANDO TESTE.`),
        ERC.field("Reparo realizado", description),
        ERC.field("Direct Run", choice, "DR = o motor pode seguir direto para o teste sem nova inspeção."),
        ndrBox),
      actions: [{ label: "CANCELAR" }, { label: "CONCLUIR REPARO", kind: "primary", submit: true }],
      onSubmit: (ctl) => {
        const text = description.control.value.trim();
        const selected = yes.checked ? true : no.checked ? false : null;
        if (ERC.markInvalid(description.control, !text)) return ctl.setError("Descreva o reparo realizado.");
        if (selected === null) return ctl.setError("Informe o Direct Run (Sim ou Não).");
        return sendCommand(ctl, `/cases/${data.case.caseId}/complete-repair`, {
          rowVersion: data.case.rowVersion, repairDescription: text, directRun: selected, idempotencyKey: key,
        });
      },
    });
    // NDR permanente: um "Não" anterior em qualquer visita trava a escolha.
    const ndr = data.ndr || (await api(`/engines/${encodeURIComponent(data.case.engineSerial)}/ndr`)).data;
    if (ndr && ndr.ndr) {
      no.checked = true;
      yes.disabled = true;
      no.disabled = true;
      ndrBox.append(h("p", { class: "notice notice--warn" }, ndr.message));
    }
  }

  function returnToNokModal(data) {
    const key = ERC.uuid();
    const reason = ERC.textarea("reason", { placeholder: "Por que o motor reprovou no teste?" });
    ERC.modal({
      title: "Reprovar teste",
      body: h("div", {},
        h("p", { class: "notice notice--danger" }, `O motor ${caseTitle(data)} volta para NOK e o retrabalho passa para ${data.case.reworkCount + 1}.`),
        ERC.field("Motivo da reprovação", reason)),
      actions: [{ label: "CANCELAR" }, { label: "REPROVAR · VOLTAR PARA NOK", kind: "danger", submit: true }],
      onSubmit: (ctl) => {
        const text = reason.control.value.trim();
        if (ERC.markInvalid(reason.control, !text)) return ctl.setError("Descreva o motivo do retorno.");
        return sendCommand(ctl, `/cases/${data.case.caseId}/return-to-nok`, {
          rowVersion: data.case.rowVersion, reason: text, idempotencyKey: key,
        });
      },
    });
  }

  function confirmOkModal(data) {
    const key = ERC.uuid();
    const comment = ERC.textarea("comment", { required: false, placeholder: "Opcional" });
    ERC.modal({
      title: "Aprovar teste",
      body: h("div", {},
        h("p", { class: "notice notice--ok" }, `O motor ${caseTitle(data)} será liberado como OK e a visita será encerrada.`),
        ERC.field("Comentário", comment)),
      actions: [{ label: "CANCELAR" }, { label: "APROVAR · OK", kind: "success", submit: true }],
      onSubmit: (ctl) => sendCommand(ctl, `/cases/${data.case.caseId}/confirm-ok`, {
        rowVersion: data.case.rowVersion, comment: comment.control.value.trim(), idempotencyKey: key,
      }),
    });
  }

  function directOkModal(data) {
    const key = ERC.uuid();
    const justification = ERC.textarea("justification", { minLength: 10, placeholder: "Por que o motor pode ser liberado sem novo reparo?" });
    ERC.modal({
      title: "OK direto (exceção)",
      body: h("div", {},
        h("p", { class: "notice notice--warn" },
          `Exceção auditada: libera o motor ${caseTitle(data)} de NOK direto para OK. Só é permitido depois de um retrabalho.`),
        ERC.field("Justificativa", justification)),
      actions: [{ label: "CANCELAR" }, { label: "CONFIRMAR OK DIRETO", kind: "success", submit: true }],
      onSubmit: (ctl) => {
        const text = justification.control.value.trim();
        if (ERC.markInvalid(justification.control, text.length < 10)) {
          return ctl.setError("Justificativa obrigatória (mínimo de 10 caracteres).");
        }
        return sendCommand(ctl, `/cases/${data.case.caseId}/direct-ok`, {
          rowVersion: data.case.rowVersion, justification: text, idempotencyKey: key,
        });
      },
    });
  }

  function addOccurrenceModal(data) {
    const key = ERC.uuid();
    const origin = ERC.select("origin", originOptions, { value: data.case.origin });
    const description = ERC.textarea("description", { placeholder: "Descreva o novo desvio" });
    ERC.modal({
      title: "Adicionar ocorrência",
      body: h("div", {},
        h("p", { class: "modal__lead" }, `Novo desvio na mesma visita do motor ${caseTitle(data)}. O status não muda.`),
        ERC.field("Origem", origin),
        ERC.field("Ocorrência", description)),
      actions: [{ label: "CANCELAR" }, { label: "ADICIONAR", kind: "primary", submit: true }],
      onSubmit: (ctl) => {
        const text = description.control.value.trim();
        if (ERC.markInvalid(origin, !origin.value)) return ctl.setError("Informe a origem do desvio.");
        if (ERC.markInvalid(description.control, !text)) return ctl.setError("Descreva a ocorrência.");
        return sendCommand(ctl, `/cases/${data.case.caseId}/occurrences`, {
          rowVersion: data.case.rowVersion, origin: origin.value, description: text, idempotencyKey: key,
        });
      },
    });
  }

  function addCommentModal(data) {
    const key = ERC.uuid();
    const comment = ERC.textarea("comment", { placeholder: "Anotação para a linha do tempo" });
    ERC.modal({
      title: "Comentário",
      body: h("div", {}, h("p", { class: "modal__lead" }, `Motor ${caseTitle(data)}.`), ERC.field("Comentário", comment)),
      actions: [{ label: "CANCELAR" }, { label: "SALVAR", kind: "primary", submit: true }],
      onSubmit: (ctl) => {
        const text = comment.control.value.trim();
        if (ERC.markInvalid(comment.control, !text)) return ctl.setError("Digite um comentário.");
        return sendCommand(ctl, `/cases/${data.case.caseId}/comments`, { comment: text, idempotencyKey: key });
      },
    });
  }

  // --- cadastro de NOK e reparo externo ------------------------------------------------------
  function serialInput() {
    const input = h("input", {
      class: "input", name: "engineSerial", maxlength: 15, autocomplete: "off", spellcheck: "false",
      placeholder: "Ex.: MT2026A0001", inputmode: "text",
    });
    input.addEventListener("input", () => {
      const position = input.selectionStart;
      input.value = input.value.toUpperCase().replace(/[^A-Z0-9]/g, "");
      input.setSelectionRange(position, position);
    });
    return input;
  }

  function registerNokModal() {
    const key = ERC.uuid();
    const serial = serialInput();
    const type = ERC.select("engineType", typeOptions, { placeholder: "Selecione o tipo" });
    const origin = ERC.select("origin", originOptions, { placeholder: "Selecione a origem" });
    const description = ERC.textarea("description", { placeholder: "Descreva o desvio encontrado" });
    const preview = h("div", { "aria-live": "polite" });
    let openCase = null;
    let previewSeq = 0;

    const updatePreview = ERC.debounce(async () => {
      const value = serial.value.trim();
      const seq = ++previewSeq;
      ERC.clear(preview);
      openCase = null;
      type.disabled = false;
      if (!SERIAL_RE.test(value)) return;
      const result = await api(`/engines/${encodeURIComponent(value)}/preview`);
      if (seq !== previewSeq) return;
      const data = result.data || {};
      if (!result.ok || !data.available) {
        preview.append(h("p", { class: "notice notice--warn" }, data.message || "Não foi possível consultar o motor."));
        return;
      }
      openCase = data.openCase;
      const kind = data.action === "RETURNED_TO_NOK" ? "danger" : data.action === "OCCURRENCE_ADDED" ? "warn" : "ok";
      const lines = [data.message];
      if (openCase) lines.push(`Visita ${openCase.visitNumber} aberta em ${openCase.openedAtText} · origem ${openCase.originLabel}.`);
      preview.append(h("p", { class: `notice notice--${kind}` }, lines.join(" ")));
      if (openCase) {
        if (openCase.engineType) type.value = openCase.engineType;
        type.disabled = true;
      }
    }, 300);
    serial.addEventListener("input", updatePreview);

    ERC.modal({
      title: "Cadastrar motor NOK",
      body: h("div", {},
        ERC.field("Nº de série", serial, "6 a 15 letras ou números."),
        preview,
        h("div", { class: "grid-2" }, ERC.field("Tipo de motor", type), ERC.field("Origem do desvio", origin)),
        ERC.field("Desvio", description)),
      actions: [{ label: "CANCELAR" }, { label: "CADASTRAR", kind: "primary", submit: true }],
      onSubmit: (ctl) => {
        const value = serial.value.trim();
        const text = description.control.value.trim();
        if (ERC.markInvalid(serial, !SERIAL_RE.test(value))) return ctl.setError("Nº de série deve ter de 6 a 15 letras ou números.");
        if (ERC.markInvalid(type, !openCase && !type.value)) return ctl.setError("Selecione o tipo do motor.");
        if (ERC.markInvalid(origin, !origin.value)) return ctl.setError("Selecione a origem do desvio.");
        if (ERC.markInvalid(description.control, !text)) return ctl.setError("Descreva o desvio.");
        return sendCommand(ctl, "/deviations", {
          engineSerial: value,
          engineType: openCase ? openCase.engineType : type.value,
          origin: origin.value,
          description: text,
          idempotencyKey: key,
        }, (result) => { if (result.caseId) openDock(result.caseId); });
      },
    });
  }

  function externalRepairModal() {
    const key = ERC.uuid();
    const serial = serialInput();
    const type = ERC.select("engineType", typeOptions, { placeholder: "Selecione o tipo" });
    const origin = ERC.select("origin", originOptions, { placeholder: "Selecione a origem" });
    const location = ERC.select("repairLocation", locationOptions, { placeholder: "Selecione o local" });
    const occurrence = ERC.textarea("occurrence", { placeholder: "Desvio que levou ao reparo" });
    const repair = ERC.textarea("repairDescription", { placeholder: "O que foi reparado fora da mecânica" });
    ERC.modal({
      title: "Reparo externo",
      wide: true,
      body: h("div", {},
        h("p", { class: "notice" }, "Motor reparado fora da mecânica: a visita já nasce AGUARDANDO TESTE."),
        h("div", { class: "grid-2" }, ERC.field("Nº de série", serial), ERC.field("Tipo de motor", type)),
        h("div", { class: "grid-2" }, ERC.field("Origem do desvio", origin), ERC.field("Local do reparo", location)),
        h("div", { class: "grid-2" }, ERC.field("Desvio", occurrence), ERC.field("Reparo realizado", repair))),
      actions: [{ label: "CANCELAR" }, { label: "REGISTRAR", kind: "primary", submit: true }],
      onSubmit: (ctl) => {
        const value = serial.value.trim();
        if (ERC.markInvalid(serial, !SERIAL_RE.test(value))) return ctl.setError("Nº de série deve ter de 6 a 15 letras ou números.");
        if (ERC.markInvalid(type, !type.value)) return ctl.setError("Selecione o tipo do motor.");
        if (ERC.markInvalid(origin, !origin.value)) return ctl.setError("Selecione a origem do desvio.");
        if (ERC.markInvalid(location, !location.value)) return ctl.setError("Selecione o local do reparo.");
        if (ERC.markInvalid(occurrence.control, !occurrence.control.value.trim())) return ctl.setError("Descreva o desvio.");
        if (ERC.markInvalid(repair.control, !repair.control.value.trim())) return ctl.setError("Descreva o reparo realizado.");
        return sendCommand(ctl, "/external-repairs", {
          engineSerial: value,
          engineType: type.value,
          origin: origin.value,
          repairLocation: location.value,
          occurrence: occurrence.control.value.trim(),
          repairDescription: repair.control.value.trim(),
          idempotencyKey: key,
        }, (result) => { if (result.caseId) openDock(result.caseId); });
      },
    });
  }

  // --- OK do dia ------------------------------------------------------------------------------
  function todayOkModal() {
    let page = 1;
    const body = h("div", {});
    const pager = h("div", { class: "pages" });
    const ctl = ERC.modal({
      title: "Motores OK hoje",
      wide: true,
      body: h("div", {}, body, h("div", { class: "table-foot" }, h("span", {}), pager)),
      actions: [{ label: "FECHAR" }],
    });
    async function load() {
      ERC.clear(body).append(h("p", { class: "dock__notice" }, "Carregando…"));
      const result = await api("/today-ok", { query: { ...state.filters, page } });
      const data = result.data || {};
      ERC.clear(body);
      ERC.clear(pager);
      if (!result.ok || !data.available) {
        body.append(h("p", { class: "form-error" }, data.message || "SEM CONEXÃO COM O BANCO"));
        return;
      }
      if (!data.items.length) {
        body.append(h("p", { class: "dock__notice" }, "Nenhuma visita encerrada como OK hoje."));
        return;
      }
      const columnsDef = ["Nº de série", "Visita", "Tipo", "Origem", "Retrabalhos", "Direct Run", "OK em", "Por"];
      body.append(h("div", { class: "table-wrap" }, h("table", { class: "table" },
        h("thead", {}, h("tr", {}, columnsDef.map((title) => h("th", {}, title)))),
        h("tbody", {}, data.items.map((item) => h("tr", {},
          h("td", { class: "nowrap" }, item.engineSerial),
          h("td", { class: "num" }, item.visitNumber),
          h("td", {}, item.engineType || "—"),
          h("td", {}, item.originLabel),
          h("td", { class: "num" }, item.reworkCount),
          h("td", {}, item.directRunText),
          h("td", { class: "nowrap" }, item.okAtText),
          h("td", {}, item.okBy)))))));
      pager.append(
        h("button", { type: "button", class: "pages__btn", disabled: page <= 1, onclick: () => { page -= 1; load(); } }, "‹"),
        h("button", { type: "button", class: "pages__btn is-current", disabled: true }, String(page)),
        h("button", { type: "button", class: "pages__btn", disabled: !data.hasMore, onclick: () => { page += 1; load(); } }, "›"));
    }
    load();
    return ctl;
  }

  // --- ligações iniciais -------------------------------------------------------------------------
  document.querySelectorAll("[data-requires='operate']").forEach((button) => {
    if (!user.canOperate) {
      button.disabled = true;
      button.title = user.authenticated ? "Seu usuário não tem permissão para esta ação." : "Entre para registrar motores.";
    }
  });
  const registerButton = document.querySelector("[data-action='register-nok']");
  if (registerButton) registerButton.addEventListener("click", registerNokModal);
  const externalButton = document.querySelector("[data-action='external-repair']");
  if (externalButton) externalButton.addEventListener("click", externalRepairModal);
  const todayButton = document.querySelector("[data-open-today-ok]");
  if (todayButton) todayButton.addEventListener("click", todayOkModal);

  readFiltersFromUrl();
  refresh().then(() => { if (state.linkedCase) openDock(state.linkedCase); });
  const intervalMs = Math.max(10, Number(config.refreshSeconds) || 30) * 1000;
  setInterval(() => { if (!document.hidden) refresh(); }, intervalMs);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
})();
