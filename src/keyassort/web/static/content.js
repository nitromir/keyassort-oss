/* Content sidecar UI: planned pages, native semantics and frozen references.
 *
 * This screen only shows what the sidecar and .kap actually contain.  A
 * missing snapshot is rendered as unknown, never as zero rows or zero URLs.
 */
(function () {
  "use strict";

  var KA = window.KA;
  if (!KA) return;

  var qs = KA.qs;
  var qsa = KA.qsa;
  var api = KA.api;
  var formData = KA.formData;
  var setStatus = KA.setStatus;
  var readonly = KA.readonly;

  var state = {
    pages: [],
    page: null,
    snapshot: null,
    snapshotError: "",
    loading: false,
    tab: "semantics",
    groups: null,
    groupNames: {},
    groupsError: "",
    resultsTabId: null,
    pageToken: 0,
    busy: false,
    taskPlan: null,
    taskKey: "",
    taskProvider: "",
    taskGoal: "references",
    taskCommission: false,
    taskMode: "manual",
    llmProfile: null,
    batchPlan: null,
    batchId: null,
    batchTimer: null,
    taskId: null,
    artifacts: null,
    artifactsError: "",
    artifactTask: null,
    artifactToken: 0
  };

  function clear(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
  }

  function elem(tag, className, value) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (value !== undefined && value !== null) node.textContent = String(value);
    return node;
  }

  function note(host, textValue, className) {
    host.appendChild(elem("p", className || "ka-hint", textValue));
  }

  function fmt(value) {
    if (value === null || value === undefined || value === "") return "—";
    return String(value);
  }

  function findPage(pageId) {
    return state.pages.find(function (item) { return item.pageId === pageId; }) || null;
  }

  function groupName(groupId) {
    return state.groupNames[Number(groupId)] || ("Группа #" + groupId);
  }

  function setRegistryStatus(text, error) {
    var node = qs("[data-content-registry-status]");
    if (!node) return;
    node.textContent = text || "";
    node.classList.toggle("ka-content-error-text", !!error);
  }

  function setDetailError(text) {
    var node = qs("[data-content-error]");
    if (!node) return;
    node.textContent = text || "";
    node.hidden = !text;
  }

  function setCreateError(text) {
    var node = qs("[data-content-create-error]");
    if (!node) return;
    node.textContent = text || "";
    node.hidden = !text;
  }

  function pageLabel(page) {
    return page.workingTitle + " — " + page.targetUrl;
  }

  function fillPageSelect(selectedId) {
    var select = qs("[data-content-page-select]");
    if (!select) return;
    clear(select);
    if (!state.pages.length) {
      var empty = elem("option", "", "Страницы не созданы");
      empty.value = "";
      empty.disabled = true;
      empty.selected = true;
      select.appendChild(empty);
      select.disabled = true;
      return;
    }
    select.disabled = false;
    state.pages.forEach(function (page) {
      var option = elem("option", "", pageLabel(page));
      option.value = page.pageId;
      if (page.pageId === selectedId) option.selected = true;
      select.appendChild(option);
    });
  }

  function setSnapshotInputs(page) {
    var latest = page && page.latestSnapshot ? page.latestSnapshot : {};
    var engine = qs("[data-content-engine]");
    var depth = qs("[data-content-depth]");
    var references = qs("[data-content-n]");
    if (engine) engine.value = latest.engine || (KA.state.engine === "yandex" ? "yandex" : "google");
    if (depth) depth.value = String(latest.depth || 20);
    if (references) references.value = String(latest.referencesRequested || 10);
  }

  async function loadPages(preferredId) {
    var token = ++state.pageToken;
    setRegistryStatus("Загрузка реестра…");
    setDetailError("");
    try {
      var payload = await api("/api/content/pages");
      if (token !== state.pageToken) return;
      state.pages = payload.pages || [];
      var binding = payload.projectId
        ? "проект " + String(payload.projectId).slice(0, 8) + " · rev " + payload.registryRevision
        : "реестр ещё не создан";
      setRegistryStatus(binding);
      var selected = preferredId || (state.page && state.page.pageId) || "";
      var target = findPage(selected) || state.pages[0] || null;
      fillPageSelect(target ? target.pageId : "");
      if (!target) {
        state.page = null;
        state.snapshot = null;
        renderEmpty();
        return;
      }
      await loadPage(target.pageId);
    } catch (err) {
      if (token !== state.pageToken) return;
      setRegistryStatus("Реестр недоступен: " + err.message, true);
      setDetailError(err.message);
      state.pages = [];
      state.page = null;
      state.snapshot = null;
      fillPageSelect("");
      renderEmpty();
    }
  }

  async function loadGroups() {
    if (state.groups && !state.groupsError) return;
    try {
      var payload = await api("/api/workspace/tree?tab=results&groups=1");
      state.resultsTabId = Number(payload.tab_id || 0);
      state.groups = [];
      state.groupNames = {};
      (function walk(nodes) {
        (nodes || []).forEach(function (node) {
          state.groups.push(node);
          state.groupNames[Number(node.id)] = node.name;
          walk(node.children);
        });
      })(payload.nodes);
      state.groupsError = "";
    } catch (err) {
      state.groups = [];
      state.groupNames = {};
      state.groupsError = err.message;
    }
    fillGroupSelect();
  }

  function fillGroupSelect() {
    var select = qs("[data-content-group-select]");
    if (!select) return;
    clear(select);
    var placeholder = elem("option", "", "Добавить results-группу…");
    placeholder.value = "";
    select.appendChild(placeholder);
    if (!state.groups || !state.groups.length) {
      var unavailable = elem(
        "option",
        "",
        state.groupsError ? "Группы недоступны" : "Нет results-групп"
      );
      unavailable.value = "";
      unavailable.disabled = true;
      select.appendChild(unavailable);
      select.disabled = true;
      return;
    }
    select.disabled = false;
    state.groups.forEach(function (group) {
      var option = elem(
        "option",
        "",
        group.name + " (#" + group.id + ", строк " + Number(group.count || 0) + ")"
      );
      option.value = String(group.id);
      select.appendChild(option);
    });
  }

  async function loadPage(pageId) {
    var page = findPage(pageId);
    if (!page) {
      state.page = null;
      state.snapshot = null;
      renderEmpty();
      return;
    }
    var token = ++state.pageToken;
    state.artifactToken += 1;
    state.page = page;
    state.snapshot = null;
    state.snapshotError = "";
    state.taskPlan = null;
    state.taskKey = "";
    state.taskProvider = "";
    state.taskId = null;
    state.artifacts = null;
    state.artifactsError = "";
    state.artifactTask = null;
    resetTaskPanel();
    state.loading = true;
    setDetailError("");
    setSnapshotInputs(page);
    fillPageSelect(page.pageId);
    renderPage();
    loadGroups();
    try {
      var snapshot = await api(
        "/api/content/pages/" + encodeURIComponent(page.pageId) + "/snapshot"
      );
      if (token !== state.pageToken) return;
      state.snapshot = snapshot.status === "NO_SNAPSHOT" ? null : snapshot;
    } catch (err) {
      if (token !== state.pageToken) return;
      state.snapshotError = err.message;
    } finally {
      if (token === state.pageToken) {
        state.loading = false;
        renderPage();
        loadArtifacts();
      }
    }
  }

  async function loadArtifacts() {
    if (!state.page) return;
    var pageId = state.page.pageId;
    var token = ++state.artifactToken;
    try {
      var listed = await api(
        "/api/content/tasks?page_id=" + encodeURIComponent(pageId)
      );
      if (token !== state.artifactToken) return;
      var authoring = (listed.tasks || [])
        .filter(function (task) {
          return task.goal === "brief" || task.goal === "draft";
        })
        .sort(function (a, b) {
          return String(b.updatedAt || "").localeCompare(String(a.updatedAt || ""));
        })[0] || null;
      state.artifactTask = authoring;
      var url = "/api/content/pages/" + encodeURIComponent(pageId) + "/artifacts";
      var params = [];
      if (authoring) {
        params.push("task_id=" + encodeURIComponent(authoring.taskId));
        if (authoring.plan && authoring.plan.inputSnapshotId) {
          params.push(
            "input_snapshot_id="
              + encodeURIComponent(authoring.plan.inputSnapshotId)
          );
        }
      }
      if (params.length) url += "?" + params.join("&");
      var payload = await api(url);
      if (token !== state.artifactToken) return;
      state.artifacts = payload;
      state.artifactsError = "";
    } catch (err) {
      if (token !== state.artifactToken) return;
      state.artifacts = null;
      state.artifactsError = err.message;
    }
    renderBrief();
  }

  function renderEmpty() {
    var empty = qs("[data-content-empty]");
    var card = qs("[data-content-card]");
    var assign = qs("[data-content-assign]");
    if (empty) empty.hidden = false;
    if (card) card.hidden = true;
    if (assign) assign.hidden = true;
    var snapshotButton = qs("[data-content-snapshot]");
    if (snapshotButton) snapshotButton.disabled = true;
  }

  function renderPage() {
    var empty = qs("[data-content-empty]");
    var card = qs("[data-content-card]");
    var assign = qs("[data-content-assign]");
    if (!state.page) {
      renderEmpty();
      return;
    }
    if (empty) empty.hidden = true;
    if (card) card.hidden = false;
    if (assign) assign.hidden = false;
    renderMeta();
    renderTabs();
    renderSemantics();
    renderReferences();
    renderBrief();
    renderHistory();
    var snapshotButton = qs("[data-content-snapshot]");
    if (snapshotButton) {
      snapshotButton.disabled = readonly || state.busy || !state.page;
      snapshotButton.textContent = state.busy ? "Фиксирую…" : "Зафиксировать вход";
    }
  }

  function renderMeta() {
    var host = qs("[data-content-meta]");
    if (!host) return;
    clear(host);
    var page = state.page;
    host.appendChild(elem("h3", "ka-content-title", page.workingTitle));
    var target = elem("a", "ka-content-target-link", page.targetUrl);
    target.href = page.targetUrl;
    target.target = "_blank";
    target.rel = "noopener";
    host.appendChild(target);
    var facts = [
      "язык: " + page.language,
      "тип: " + page.pageType,
      "состояние: " + page.planningState,
      "запись: rev " + page.recordRevision,
      "pageId: " + page.pageId
    ];
    host.appendChild(elem("p", "ka-hint", facts.join(" · ")));
    if (state.snapshot && state.snapshot.status === "ready"
        && Number(state.snapshot.pageRecordRevision) !== Number(page.recordRevision)) {
      host.appendChild(elem(
        "p",
        "ka-content-warning",
        "Назначения изменены после снимка. Показан старый вход; зафиксируйте новый, чтобы строки и URL совпали."
      ));
    }
  }

  function renderTabs() {
    qsa("[data-content-tab]").forEach(function (button) {
      button.classList.toggle("active", button.dataset.contentTab === state.tab);
    });
    qsa("[data-content-panel]").forEach(function (panel) {
      panel.hidden = panel.dataset.contentPanel !== state.tab;
    });
  }

  function snapshotUnavailable(host, message) {
    note(host, message, "ka-hint");
  }

  function renderSemantics() {
    var host = qs("[data-content-semantics]");
    if (!host) return;
    clear(host);
    if (state.loading) {
      snapshotUnavailable(host, "Загрузка снимка входа…");
      return;
    }
    if (state.snapshotError) {
      note(host, "Снимок недоступен: " + state.snapshotError, "ka-content-warning");
      return;
    }
    if (!state.snapshot) {
      snapshotUnavailable(
        host,
        "Снимок входа не создан. Состав строк и master ID неизвестен до фиксации."
      );
      return;
    }
    if (state.snapshot.status === "BLOCKED_NO_SEMANTICS") {
      note(
        host,
        "Снимок не создан: у страницы нет назначенной семантики. Добавьте results-группу.",
        "ka-content-warning"
      );
      return;
    }
    if (state.snapshot.status !== "ready") {
      note(host, "Состояние входа: " + state.snapshot.status, "ka-content-warning");
      return;
    }
    var rows = state.snapshot.rows || [];
    note(
      host,
      "Снимок " + state.snapshot.inputSnapshotId + " · строк: " + rows.length
        + " · master ID: " + (state.snapshot.masterPhraseIds || []).length
        + " · engine: " + state.snapshot.engine + " · глубина: " + state.snapshot.depth,
      "ka-hint"
    );
    var groups = state.snapshot.groups || [];
    var namespace = elem("div", "ka-content-chips");
    if (!groups.length) {
      namespace.appendChild(elem("span", "ka-content-chip", "Только явные строки"));
    } else {
      groups.forEach(function (group) {
        namespace.appendChild(elem(
          "span",
          "ka-content-chip",
          groupName(group.groupId) + " · tab " + group.tabId
        ));
      });
    }
    host.appendChild(namespace);
    if (!rows.length) {
      snapshotUnavailable(host, "В назначенной семантике нет строк.");
      return;
    }
    var wrap = elem("div", "ka-content-table-wrap");
    var table = elem("table", "ka-content-table");
    var head = elem("thead");
    var headRow = elem("tr");
    ["Группа / namespace", "Row ID", "Master phrase ID", "Текст строки", "Tab"]
      .forEach(function (title) { headRow.appendChild(elem("th", "", title)); });
    head.appendChild(headRow);
    table.appendChild(head);
    var body = elem("tbody");
    rows.forEach(function (row) {
      var tr = elem("tr");
      tr.appendChild(elem("td", "", groupName(row.groupId)));
      tr.appendChild(elem("td", "mono", row.rowId));
      tr.appendChild(elem("td", "mono", row.phraseId));
      var textCell = elem("td", "");
      textCell.appendChild(elem("span", "", fmt(row.text)));
      if (row.masterText && row.masterText !== row.text) {
        textCell.appendChild(elem("span", "ka-content-override", "master: " + row.masterText));
      }
      tr.appendChild(textCell);
      tr.appendChild(elem("td", "", row.tab + " / " + row.tabId));
      body.appendChild(tr);
    });
    table.appendChild(body);
    wrap.appendChild(table);
    host.appendChild(wrap);
  }

  function renderReferences() {
    var host = qs("[data-content-references]");
    if (!host) return;
    clear(host);
    if (state.loading) {
      snapshotUnavailable(host, "Загрузка кандидатов…");
      return;
    }
    if (state.snapshotError) {
      note(host, "Кандидаты недоступны: " + state.snapshotError, "ka-content-warning");
      return;
    }
    if (!state.snapshot) {
      snapshotUnavailable(host, "Кандидаты не загружены: снимок входа не создан.");
      return;
    }
    if (state.snapshot.status === "BLOCKED_NO_SEMANTICS") {
      snapshotUnavailable(host, "Кандидаты не определены: нет назначенной семантики.");
      return;
    }
    if (state.snapshot.status !== "ready") {
      note(host, "Состояние входа: " + state.snapshot.status, "ka-content-warning");
      return;
    }
    var candidates = state.snapshot.candidates || [];
    var requested = Number(state.snapshot.referencesRequested || 10);
    note(
      host,
      "N = " + requested + " · сохранённых кандидатов: " + candidates.length
        + " · engine: " + state.snapshot.engine + " · глубина: " + state.snapshot.depth
        + " · Disabled=0",
      "ka-hint"
    );
    if (!candidates.length) {
      snapshotUnavailable(
        host,
        "В сохранённой выдаче нет подходящих URL для этого входа."
      );
      return;
    }
    var selected = candidates.slice(0, requested);
    var wrap = elem("div", "ka-content-table-wrap");
    var table = elem("table", "ka-content-table");
    var head = elem("thead");
    var headRow = elem("tr");
    ["#", "URL", "Фраз", "Входов", "Лучшая", "Средняя"]
      .forEach(function (title) { headRow.appendChild(elem("th", "", title)); });
    head.appendChild(headRow);
    table.appendChild(head);
    var body = elem("tbody");
    selected.forEach(function (row, index) {
      var tr = elem("tr");
      tr.appendChild(elem("td", "mono", index + 1));
      tr.appendChild(elem("td", "ka-content-url", row.url));
      tr.appendChild(elem("td", "", row.phrases));
      tr.appendChild(elem("td", "", row.cnt));
      tr.appendChild(elem("td", "", row.npp));
      tr.appendChild(elem("td", "", row.avg_position));
      body.appendChild(tr);
    });
    table.appendChild(body);
    wrap.appendChild(table);
    host.appendChild(wrap);
    if (candidates.length > requested) {
      note(
        host,
        "Показаны первые " + requested + " из " + candidates.length
          + "; остальные остаются в неизменном снимке кандидатов.",
        "ka-hint"
      );
    }
  }

  function versionLabel(item) {
    if (!item) return "не зарегистрирован";
    return "зарегистрирован · " + String(item.artifactVersionId).slice(0, 8)
      + " · " + fmt(item.registeredAt);
  }

  function artifactCheckLabel(artifacts) {
    if (!artifacts || !artifacts.selfCheck) return "нет записи";
    var entry = artifacts.selfCheck;
    if (entry.state === "passed") return "пройдена · " + String(
      entry.current.artifactVersionId
    ).slice(0, 8);
    if (entry.state === "blocked") return "blocked: результат не принят";
    if (entry.state === "stale") return "устарела: версии файлов изменились";
    return "нет записи";
  }

  function renderBrief() {
    var host = qs("[data-content-brief]");
    if (!host) return;
    clear(host);
    if (!state.page) {
      note(host, "Страница не выбрана.");
      return;
    }
    if (state.artifactsError) {
      note(host, "Регистрации недоступны: " + state.artifactsError, "ka-content-error-text");
      return;
    }
    if (!state.artifacts) {
      note(host, "Загрузка регистраций…");
      return;
    }
    var artifacts = state.artifacts;
    var latest = artifacts.latest || {};
    var task = state.artifactTask;
    var intro = elem("div", "ka-content-artifact-intro");
    intro.appendChild(elem("h3", "", "Бриф и черновик"));
    intro.appendChild(elem(
      "p",
      "ka-hint",
      "ИИ запускается только после подтверждения автономной задачи. Файлы принимаются только "
        + "после проверки UTF-8, схемы, чтения источников и привязки к снимку."
    ));
    if (artifacts.stale) {
      intro.appendChild(elem(
        "p",
        "ka-content-warning",
        "Назначения изменились после этого снимка. Регистрации остаются "
          + "привязанными к старому входу и не становятся текущими для нового."
      ));
    }
    intro.appendChild(elem(
      "p",
      "",
      (task
        ? "Задача " + String(task.taskId).slice(0, 8) + " · цель " + task.goal
          + " · сохранено " + ((task.captures || []).length)
        : "Авторская задача не запускалась; доступна ручная привязка к снимку")
        + " · источников в пакете: " + ((artifacts.pack || {}).sourceVersionIds || []).length
    ));
    host.appendChild(intro);

    var table = elem("table", "ka-content-artifact-table");
    var head = elem("thead");
    var headRow = elem("tr");
    ["Файл", "Состояние", "Что проверяет сервер"]
      .forEach(function (title) { headRow.appendChild(elem("th", "", title)); });
    head.appendChild(headRow);
    table.appendChild(head);
    var body = elem("tbody");
    [
      ["brief.md", latest.brief, "непустой UTF-8, заголовок, чтение и оценки каждого источника"],
      ["map.json", latest.map, "схема, строки запросов, sourceVersionId только этого пакета"],
      ["draft.md", latest.draft, "только по отдельному заказу задачи"],
      ["self-check", null, "ссылки на текущие версии brief/map/draft"]
    ].forEach(function (row) {
      var tr = elem("tr");
      tr.appendChild(elem("td", "mono", row[0]));
      var stateCell;
      if (row[0] === "self-check") {
        stateCell = elem("td", "", artifactCheckLabel(artifacts));
      } else {
        stateCell = elem("td", "", versionLabel(row[1]));
      }
      tr.appendChild(stateCell);
      tr.appendChild(elem("td", "ka-hint", row[2]));
      body.appendChild(tr);
    });
    table.appendChild(body);
    host.appendChild(table);

    var summary = elem("p", "ka-hint",
      "Готовность: бриф " + (artifacts.readiness.brief ? "зарегистрирован" : "нет")
        + " · черновик " + (artifacts.readiness.draft ? "зарегистрирован" : "нет")
        + " · self-check " + (artifacts.readiness.selfCheckPassed ? "пройдена" : "не пройдена")
        + " · цель " + (artifacts.readiness.goalCompleted ? "выполнена" : "не выполнена")
    );
    host.appendChild(summary);

    if (readonly) return;
    var form = elem("div", "ka-content-artifact-form");
    form.appendChild(elem("h4", "", "Регистрация файла"));
    var kindLabel = elem("label", "ka-inline-label", "Тип ");
    var kindSelect = elem("select");
    [
      ["brief", "brief.md"],
      ["map", "map.json"],
      ["draft", "draft.md"],
      ["self_check", "self-check.json"]
    ].forEach(function (entry) {
      var option = elem("option", "", entry[1]);
      option.value = entry[0];
      kindSelect.appendChild(option);
    });
    kindLabel.appendChild(kindSelect);
    form.appendChild(kindLabel);

    var fileLabel = elem("label", "ka-inline-label", "Файл ");
    var fileInput = document.createElement("input");
    fileInput.type = "file";
    fileInput.accept = ".md,.json,text/markdown,application/json";
    fileLabel.appendChild(fileInput);
    form.appendChild(fileLabel);

    var commissionLabel = elem("label", "ka-inline-label", "Причина заказа черновика ");
    var commissionInput = document.createElement("input");
    commissionInput.type = "text";
    commissionInput.placeholder = "кто и зачем заказал draft.md";
    commissionLabel.appendChild(commissionInput);
    commissionLabel.hidden = true;
    form.appendChild(commissionLabel);

    var register = elem("button", "ka-btn ka-btn-primary", "Зарегистрировать");
    register.type = "button";
    form.appendChild(register);
    var formError = elem("p", "ka-content-error-text");
    formError.hidden = true;
    form.appendChild(formError);
    host.appendChild(form);

    function syncKindFromFile() {
      var file = fileInput.files && fileInput.files[0];
      if (!file) return;
      var name = String(file.name || "").toLowerCase();
      if (name === "brief.md") kindSelect.value = "brief";
      else if (name === "map.json") kindSelect.value = "map";
      else if (name === "draft.md") kindSelect.value = "draft";
      else if (name.indexOf("self-check") >= 0) kindSelect.value = "self_check";
      syncCommission();
    }
    function syncCommission() {
      commissionLabel.hidden = kindSelect.value !== "draft";
    }
    fileInput.addEventListener("change", syncKindFromFile);
    kindSelect.addEventListener("change", syncCommission);
    register.addEventListener("click", function () {
      registerArtifact(fileInput, kindSelect, commissionInput, formError, register);
    });
    syncCommission();

    var exportBox = elem("div", "ka-content-artifact-form");
    exportBox.appendChild(elem("h4", "", "Приватный экспорт пакета"));
    exportBox.appendChild(elem(
      "p",
      "ka-hint",
      "ZIP собирается только из зарегистрированных файлов и версий тел. "
        + "CLI: ka content export. MCP: ka-content-mcp project.kap."
    ));
    var destinationLabel = elem("label", "ka-inline-label", "ZIP-файл ");
    var destinationInput = document.createElement("input");
    destinationInput.type = "text";
    destinationInput.placeholder = "D:\\exports\\page-pack.zip";
    destinationLabel.appendChild(destinationInput);
    exportBox.appendChild(destinationLabel);
    var modeLabel = elem("label", "ka-inline-label", "Режим ");
    var modeSelect = elem("select");
    var fullOption = elem("option", "", "full: тела и артефакты");
    fullOption.value = "full";
    var metaOption = elem("option", "", "metadata: только manifest и снимок");
    metaOption.value = "metadata";
    modeSelect.appendChild(fullOption);
    modeSelect.appendChild(metaOption);
    modeLabel.appendChild(modeSelect);
    exportBox.appendChild(modeLabel);
    var exportButton = elem("button", "ka-btn", "Экспорт");
    exportButton.type = "button";
    exportBox.appendChild(exportButton);
    var exportError = elem("p", "ka-content-error-text");
    exportError.hidden = true;
    exportBox.appendChild(exportError);
    var exportResult = elem("p", "ka-hint");
    exportBox.appendChild(exportResult);
    host.appendChild(exportBox);
    exportButton.addEventListener("click", function () {
      exportPack(destinationInput, modeSelect, exportButton, exportError, exportResult);
    });
  }

  async function exportPack(
    destinationInput, modeSelect, button, errorHost, resultHost
  ) {
    if (readonly || state.busy || !state.page || !state.artifacts) return;
    var destination = String(destinationInput.value || "").trim();
    errorHost.hidden = true;
    resultHost.textContent = "";
    if (!destination) {
      errorHost.textContent = "Укажите путь к .zip.";
      errorHost.hidden = false;
      return;
    }
    button.disabled = true;
    try {
      var task = state.artifactTask;
      var payload = await api(
        "/api/content/pages/" + encodeURIComponent(state.page.pageId) + "/export",
        {
          method: "POST",
          body: formData({
            destination: destination,
            mode: modeSelect.value,
            task_id: task ? task.taskId : "",
            input_snapshot_id: state.artifacts.inputSnapshotId || ""
          })
        }
      );
      resultHost.textContent =
        "Записано: " + payload.path + " · " + payload.entryCount
        + " файлов · " + payload.bytes + " байт · sha256 "
        + String(payload.sha256).slice(0, 16) + "…";
      setStatus("Пакет экспортирован: " + payload.path);
    } catch (err) {
      errorHost.textContent = "Экспорт отклонён: " + err.message;
      errorHost.hidden = false;
    } finally {
      button.disabled = false;
    }
  }

  function renderHistory() {
    var host = qs("[data-content-history]");
    if (!host) return;
    clear(host);
    if (!state.page) {
      note(host, "Страница не выбрана.");
      return;
    }
    var latest = state.snapshot && state.snapshot.inputSnapshotId
      ? state.snapshot
      : state.page.latestSnapshot;
    if (!latest) {
      note(host, "Событий нет: вход ещё не фиксировался.");
      return;
    }
    var wrap = elem("div", "ka-content-table-wrap");
    var table = elem("table", "ka-content-table");
    var head = elem("thead");
    var headRow = elem("tr");
    ["Событие", "Когда", "Снимок", "Строк", "Кандидатов"]
      .forEach(function (title) { headRow.appendChild(elem("th", "", title)); });
    head.appendChild(headRow);
    table.appendChild(head);
    var body = elem("tbody");
    var tr = elem("tr");
    var rowCount = latest.rowCount !== undefined
      ? latest.rowCount
      : (latest.rows ? latest.rows.length : "—");
    var candidateCount = latest.candidateCount !== undefined
      ? latest.candidateCount
      : (latest.candidates ? latest.candidates.length : "—");
    tr.appendChild(elem("td", "", "input snapshot"));
    tr.appendChild(elem("td", "", latest.createdAt || "—"));
    tr.appendChild(elem("td", "mono", latest.inputSnapshotId || "—"));
    tr.appendChild(elem("td", "", fmt(rowCount)));
    tr.appendChild(elem("td", "", fmt(candidateCount)));
    body.appendChild(tr);
    table.appendChild(body);
    wrap.appendChild(table);
    host.appendChild(wrap);
  }

  function resetTaskPanel(message) {
    var plan = qs("[data-content-task-plan]");
    var start = qs("[data-content-task-start]");
    if (plan) {
      plan.textContent = message
        || "Подготовка покажет точные URL, бюджет и привязку к снимку.";
    }
    if (start) start.disabled = true;
  }

  async function loadReaderCapabilities() {
    var select = qs("[data-content-provider]");
    if (!select) return;
    try {
      var payload = await api("/api/content/reader/capabilities");
      var current = select.value;
      clear(select);
      (payload.providers || []).forEach(function (provider) {
        var option = elem(
          "option",
          "",
          provider.name + (provider.network ? " (сеть, платно)" : " (без сети)")
        );
        option.value = provider.name;
        option.disabled = !provider.available;
        if (provider.name === current) option.selected = true;
        select.appendChild(option);
      });
      if (!select.value) select.value = payload.default || "jina";
      if (select.selectedOptions && select.selectedOptions[0]
          && select.selectedOptions[0].disabled) {
        select.value = "jina";
      }
    } catch (err) {
      var plan = qs("[data-content-task-plan]");
      if (plan) plan.textContent = "Capabilities reader недоступны: " + err.message;
    }
  }

  async function registerArtifact(
    fileInput, kindSelect, commissionInput, errorHost, button
  ) {
    if (readonly || state.busy || !state.page || !state.artifacts) return;
    var file = fileInput.files && fileInput.files[0];
    errorHost.hidden = true;
    if (!file) {
      errorHost.textContent = "Выберите файл.";
      errorHost.hidden = false;
      return;
    }
    button.disabled = true;
    try {
      var content = await file.text();
      var task = state.artifactTask;
      var payload = await api(
        "/api/content/pages/" + encodeURIComponent(state.page.pageId) + "/artifacts",
        {
          method: "POST",
          body: formData({
            kind: kindSelect.value,
            filename: file.name,
            content: content,
            input_snapshot_id: state.artifacts.inputSnapshotId || "",
            task_id: task ? task.taskId : "",
            commission: commissionInput.value
          })
        }
      );
      state.artifacts = payload.page;
      state.artifactTask = payload.task || state.artifactTask;
      renderBrief();
      setStatus(
        "Файл зарегистрирован: "
          + (payload.artifact && payload.artifact.artifactVersionId
            ? String(payload.artifact.artifactVersionId).slice(0, 8)
            : "версия создана")
      );
    } catch (err) {
      errorHost.textContent = "Регистрация отклонена: " + err.message;
      errorHost.hidden = false;
    } finally {
      button.disabled = false;
    }
  }

  async function prepareTask() {
    if (readonly || state.busy || !state.page) return;
    var planHost = qs("[data-content-task-plan]");
    var start = qs("[data-content-task-start]");
    var button = qs("[data-content-task-prepare]");
    var providerSelect = qs("[data-content-provider]");
    var provider = providerSelect ? providerSelect.value : "jina";
    var goalSelect = qs("[data-content-goal]");
    var goal = goalSelect ? goalSelect.value : "references";
    var commissionInput = qs("[data-content-commission]");
    var commission = !!(commissionInput && commissionInput.checked);
    var modeSelect = qs("[data-content-mode]");
    var mode = modeSelect ? modeSelect.value : "manual";
    var tokensInput = qs("[data-content-max-tokens]");
    var maxTokens = tokensInput ? parseInt(tokensInput.value, 10) || 0 : 0;
    if (mode === "auto" && maxTokens <= 0) {
      if (planHost) planHost.textContent = "Укажите положительный лимит токенов.";
      return;
    }
    if (button) button.disabled = true;
    if (planHost) planHost.textContent = "Подготовка задачи…";
    if (start) start.disabled = true;
    state.taskPlan = null;
    try {
      var prepared = await api("/api/content/tasks/prepare", {
        method: "POST",
        body: formData({
          page_id: state.page.pageId,
          goal: goal,
          provider: provider,
          commission: commission ? "1" : "",
          execution_mode: mode,
          max_total_tokens: mode === "auto" ? maxTokens : 0,
          commission_reason: goal === "draft" ? "draft commissioned in UI" : ""
        })
      });
      if (!prepared.canStart) {
        state.taskPlan = null;
        if (planHost) {
          planHost.textContent = "Старт недоступен: " + (prepared.blockedReason || "нет плана");
        }
        if (prepared.existingTaskId) {
          setStatus("У страницы уже есть незавершённая задача: " + prepared.existingTaskId);
        }
        return;
      }
      state.taskPlan = prepared.plan;
      state.taskProvider = provider;
      state.taskGoal = goal;
      state.taskCommission = commission;
      state.taskMode = mode;
      state.taskKey =
        prepared.plan.planDigest + ":" + Date.now().toString(36)
        + Math.random().toString(36).slice(2, 8);
      var caps = prepared.capabilities || {};
      if (planHost) {
        planHost.textContent =
          "Снимок " + prepared.plan.inputSnapshotId
          + " · engine " + prepared.plan.engine
          + " · глубина " + prepared.plan.depth
          + " · URL " + prepared.plan.selectedUrls.length
          + " из " + prepared.plan.candidateCount
          + " · бюджет " + prepared.plan.requestBudget
          + " · цель " + goal
          + (goal === "draft" ? " (черновик заказан)" : "")
          + " · reader " + provider
          + (caps.network ? " · сеть, платных запросов: " + caps.paidRequests : " · без сети")
          + (caps.executor === "manual-registration"
            ? " · executor: ручная регистрация файлов"
            : "");
      }
      if (start) start.disabled = false;
    } catch (err) {
      if (planHost) planHost.textContent = "Ошибка подготовки: " + err.message;
      setStatus("Ошибка подготовки задачи: " + err.message, true);
    } finally {
      if (button) button.disabled = false;
    }
  }

  async function startTask() {
    if (readonly || state.busy || !state.page) return;
    if (!state.taskPlan) {
      setDetailError("Сначала подготовьте задачу.");
      return;
    }
    var planHost = qs("[data-content-task-plan]");
    var start = qs("[data-content-task-start]");
    if (start) start.disabled = true;
    try {
      var task = await api("/api/content/tasks", {
        method: "POST",
        body: formData({
          page_id: state.page.pageId,
          goal: state.taskGoal || "references",
          provider: state.taskProvider || "jina",
          commission: state.taskCommission ? "1" : "",
          execution_mode: state.taskMode || "manual",
          max_total_tokens: state.taskPlan.maxTotalTokens || 0,
          commission_reason: state.taskGoal === "draft"
            ? "draft commissioned in UI" : "",
          idempotency_key: state.taskKey || state.taskPlan.planDigest,
          plan_digest: state.taskPlan.planDigest,
          input_snapshot_id: state.taskPlan.inputSnapshotId,
          page_record_revision: state.taskPlan.pageRecordRevision
        })
      });
      state.taskId = task.taskId;
      if (planHost) {
        planHost.textContent =
          "Задача " + task.taskId + " · state: " + task.state
          + " · ожидает worker";
      }
      setStatus("Задача поставлена: " + task.taskId);
      if (typeof KA.runAction === "function") KA.runAction("content-tasks");
      setTimeout(loadArtifacts, 400);
    } catch (err) {
      if (/stale|prepare the task again|preview/i.test(err.message || "")) {
        state.taskPlan = null;
        state.taskKey = "";
        if (start) start.disabled = true;
        if (planHost) {
          planHost.textContent = "План устарел. Подготовьте задачу заново.";
        }
        setStatus("План устарел — нужен новый preview.", true);
      } else {
        if (planHost) planHost.textContent = "Ошибка старта: " + err.message;
        setStatus("Ошибка старта задачи: " + err.message, true);
      }
    }
  }

  function showCreateForm(show) {
    var form = qs("[data-content-create]");
    if (!form) return;
    form.hidden = !show;
    if (show) {
      var title = qs('[data-content-create] [name="title"]');
      if (title) title.focus();
    }
  }

  async function loadNativePreview() {
    var host = qs("[data-content-migration-result]");
    if (!host) return;
    clear(host);
    note(host, "Загрузка native-связей…");
    try {
      var data = await api("/api/content/migration/preview");
      clear(host);
      note(
        host,
        "Связей: " + data.associationCount + " · без URL: " + data.missingUrlCount
          + " · nativeRevision: null · только просмотр",
        "ka-hint"
      );
      var rows = data.associations || [];
      if (!rows.length) {
        note(host, "В проекте нет ResTable.idUrlSite-связей с непустым URL.");
        return;
      }
      var wrap = elem("div", "ka-content-table-wrap");
      var table = elem("table", "ka-content-table");
      var head = elem("thead");
      var headRow = elem("tr");
      ["Row ID", "Область", "Название", "Tab", "URL", "Совпадение"]
        .forEach(function (title) { headRow.appendChild(elem("th", "", title)); });
      head.appendChild(headRow);
      table.appendChild(head);
      var body = elem("tbody");
      rows.forEach(function (row) {
        var tr = elem("tr");
        tr.appendChild(elem("td", "mono", row.rowId));
        tr.appendChild(elem("td", "", row.scope === "group" ? "группа" : "строка"));
        tr.appendChild(elem("td", "", row.label));
        tr.appendChild(elem("td", "", row.pane + " / " + row.tabId));
        tr.appendChild(elem("td", "ka-content-url", row.url));
        tr.appendChild(elem(
          "td",
          "",
          row.issue ? row.issue : ((row.matchingPageIds || []).length
            ? "совпадает страниц: " + row.matchingPageIds.length
            : "—")
        ));
        body.appendChild(tr);
      });
      table.appendChild(body);
      wrap.appendChild(table);
      host.appendChild(wrap);
    } catch (err) {
      clear(host);
      note(host, "Предпросмотр недоступен: " + err.message, "ka-content-warning");
    }
  }

  function toggleMigrationPreview() {
    var panel = qs("[data-content-migration-panel]");
    if (!panel) return;
    var show = panel.hidden;
    panel.hidden = !show;
    if (show) loadNativePreview();
  }

  async function createPage() {
    if (readonly || state.busy) return;
    setCreateError("");
    var values = {
      title: qs('[data-content-create] [name="title"]').value.trim(),
      target_url: qs('[data-content-create] [name="target_url"]').value.trim(),
      language: qs('[data-content-create] [name="language"]').value.trim(),
      page_type: qs('[data-content-create] [name="page_type"]').value
    };
    if (!values.title || !values.target_url || !values.language) {
      setCreateError("Заполните название, URL и язык.");
      return;
    }
    state.busy = true;
    var button = qs("[data-content-create-run]");
    if (button) button.disabled = true;
    try {
      var result = await api("/api/content/pages", {
        method: "POST",
        body: formData(values)
      });
      qs('[data-content-create] [name="title"]').value = "";
      qs('[data-content-create] [name="target_url"]').value = "";
      showCreateForm(false);
      setStatus("Страница добавлена: " + result.page.workingTitle);
      await loadPages(result.page.pageId);
    } catch (err) {
      setCreateError(err.message);
    } finally {
      state.busy = false;
      if (button) button.disabled = false;
      renderPage();
    }
  }

  async function assignGroup() {
    if (readonly || state.busy || !state.page) return;
    var select = qs("[data-content-group-select]");
    var groupId = select ? select.value : "";
    if (!groupId) {
      setDetailError("Выберите results-группу.");
      return;
    }
    setDetailError("");
    state.busy = true;
    renderPage();
    var pageId = state.page.pageId;
    try {
      await api(
        "/api/content/pages/" + encodeURIComponent(pageId) + "/assignments",
        {
          method: "POST",
          body: formData({
            group_id: groupId,
            tab_id: state.resultsTabId === null ? "" : state.resultsTabId
          })
        }
      );
      setStatus("Группа добавлена в семантику страницы");
      await loadPages(pageId);
    } catch (err) {
      setDetailError(err.message);
    } finally {
      state.busy = false;
      renderPage();
    }
  }

  async function buildSnapshot() {
    if (readonly || state.busy || !state.page) return;
    var engine = qs("[data-content-engine]").value;
    var depth = Number(qs("[data-content-depth]").value);
    var references = Number(qs("[data-content-n]").value);
    if (!depth || depth < 1) {
      setDetailError("Глубина SERP должна быть положительной.");
      return;
    }
    if (!(references >= 5 && references <= 15)) {
      setDetailError("N должно быть от 5 до 15.");
      return;
    }
    setDetailError("");
    state.busy = true;
    renderPage();
    var pageId = state.page.pageId;
    try {
      var built = await api(
        "/api/content/pages/" + encodeURIComponent(pageId) + "/snapshot",
        {
          method: "POST",
          body: formData({
            engine: engine,
            depth: String(depth),
            references: String(references)
          })
        }
      );
      await loadPages(pageId);
      if (!state.page || state.page.pageId !== pageId) return;
      state.snapshot = built;
      state.taskPlan = null;
      state.taskKey = "";
      state.taskProvider = "";
      resetTaskPanel("Снимок обновлён. Подготовьте задачу заново.");
      renderPage();
      if (built.status === "BLOCKED_NO_SEMANTICS") {
        setStatus("Вход не зафиксирован: нет назначенной семантики.", true);
      } else {
        setStatus("Вход зафиксирован: " + built.inputSnapshotId);
      }
    } catch (err) {
      setDetailError(err.message);
      setStatus("Ошибка фиксации входа: " + err.message, true);
    } finally {
      state.busy = false;
      renderPage();
    }
  }

  function setBatchStatus(text, error) {
    var node = qs("[data-content-batch-status]");
    if (!node) return;
    node.textContent = text || "";
    node.classList.toggle("ka-content-error-text", !!error);
  }

  async function loadProfile() {
    var status = qs("[data-content-profile-status]");
    try {
      var payload = await api("/api/content/llm/profile");
      state.llmProfile = payload.profile || null;
      var url = qs("[data-content-llm-url]");
      var model = qs("[data-content-llm-model]");
      var ref = qs("[data-content-llm-secret-ref]");
      if (url && state.llmProfile) url.value = state.llmProfile.base_url || "";
      if (model && state.llmProfile) model.value = state.llmProfile.model || "";
      if (ref && state.llmProfile) {
        ref.value = state.llmProfile.secret_ref || "";
      }
      if (state.llmProfile) {
        [["timeout", "timeout_seconds"], ["output", "max_output_tokens"],
          ["context", "context_window_tokens"], ["input", "input_token_bound"]].forEach(function (field) {
          var node = qs("[data-content-llm-" + field[0] + "]");
          if (node) node.value = state.llmProfile[field[1]] == null ? "" : String(state.llmProfile[field[1]]);
        });
        var loopback = qs("[data-content-llm-loopback]");
        if (loopback) loopback.checked = !!state.llmProfile.allow_loopback;
      }
      if (status) {
        status.textContent = payload.configured
          ? "Сохранён · " + (payload.profile.model || "") + " · " + (payload.profile.base_url || "")
          : "Не настроен";
      }
    } catch (err) {
      if (status) status.textContent = "Профиль недоступен: " + err.message;
    }
  }

  async function saveProfile() {
    if (readonly) return;
    var url = qs("[data-content-llm-url]");
    var model = qs("[data-content-llm-model]");
    var ref = qs("[data-content-llm-secret-ref]");
    var status = qs("[data-content-profile-status]");
    if (!url || !model || !ref) return;
    if (!url.value.trim() || !model.value.trim() || !ref.value.trim()) {
      if (status) status.textContent = "Заполните endpoint, модель и ссылку на ключ.";
      return;
    }
    try {
      await api("/api/content/llm/profile", {
        method: "POST",
        body: formData({
          base_url: url.value.trim(),
          model: model.value.trim(),
          secret_ref: ref.value.trim(),
          timeout_seconds: qs("[data-content-llm-timeout]").value,
          max_output_tokens: qs("[data-content-llm-output]").value,
          context_window_tokens: qs("[data-content-llm-context]").value,
          input_token_bound: qs("[data-content-llm-input]").value,
          allow_loopback: qs("[data-content-llm-loopback]").checked ? "1" : ""
        })
      });
      await loadProfile();
      setStatus("Профиль ИИ сохранён.");
    } catch (err) {
      if (status) status.textContent = "Профиль отклонён: " + err.message;
    }
  }

  function batchForm() {
    var goalSelect = qs("[data-content-goal]");
    var providerSelect = qs("[data-content-provider]");
    var commissionInput = qs("[data-content-commission]");
    var tokensInput = qs("[data-content-max-tokens]");
    return {
      page_ids: JSON.stringify(state.pages.map(function (page) { return page.pageId; })),
      goal: goalSelect ? goalSelect.value : "draft",
      provider: providerSelect ? providerSelect.value : "jina",
      commission: commissionInput && commissionInput.checked ? "1" : "",
      max_total_tokens: tokensInput ? String(parseInt(tokensInput.value, 10) || 0) : "0"
    };
  }

  function renderBatch(payload) {
    var start = qs("[data-content-batch-start]");
    var pauseButton = qs("[data-content-batch-pause]");
    var resumeButton = qs("[data-content-batch-resume]");
    var cancelButton = qs("[data-content-batch-cancel]");
    var terminal = ["succeeded", "failed", "cancelled"].indexOf(payload.state) >= 0;
    if (pauseButton) {
      pauseButton.hidden = terminal || payload.state === "paused"
        || payload.requestedState === "pause";
    }
    if (resumeButton) resumeButton.hidden = payload.state !== "paused";
    if (cancelButton) cancelButton.hidden = terminal;
    if (start) start.disabled = true;
    var progress = payload.progress || {};
    var ledger = payload.ledger || {};
    setBatchStatus(
      "Пакет " + String(payload.batchId).slice(0, 8)
        + " · " + payload.state
        + (payload.outcome ? " / " + payload.outcome : "")
        + " · готово " + (progress.succeeded || 0) + "/" + (progress.total || 0)
        + " · ошибка " + (progress.failed || 0)
        + " · пауза " + (progress.paused || 0)
        + " · токены " + (ledger.used || 0) + " исп., "
        + (ledger.held || 0) + " зарез."
        + (payload.pauseReason ? " · " + payload.pauseReason : ""),
      payload.outcome === "completed_with_limits"
    );
  }

  async function pollBatch() {
    if (!state.batchId) return;
    try {
      var payload = await api(
        "/api/content/batches/" + encodeURIComponent(state.batchId)
      );
      renderBatch(payload);
      if (["succeeded", "failed", "cancelled"].indexOf(payload.state) >= 0) {
        if (state.batchTimer) {
          clearInterval(state.batchTimer);
          state.batchTimer = null;
        }
      }
    } catch (err) {
      setBatchStatus("Статус пакета недоступен: " + err.message, true);
    }
  }

  async function loadBatches() {
    // Чтение списка пакетов: открытие экрана не запускает ни Start, ни LLM.
    try {
      var payload = await api("/api/content/batches");
      var latest = (payload.batches || [])[0];
      if (!latest) {
        setBatchStatus("Пакетов пока нет.");
        return;
      }
      state.batchId = latest.batchId;
      renderBatch(latest);
      if (["succeeded", "failed", "cancelled"].indexOf(latest.state) < 0 && !state.batchTimer) {
        state.batchTimer = setInterval(pollBatch, 1500);
      }
    } catch (err) {
      setBatchStatus("Список пакетов недоступен: " + err.message, true);
    }
  }

  async function prepareBatch() {
    if (readonly || !state.pages.length) return;
    var start = qs("[data-content-batch-start]");
    var values = batchForm();
    if (!(parseInt(values.max_total_tokens, 10) > 0)) {
      setBatchStatus("Укажите положительный лимит токенов для пакета.", true);
      return;
    }
    try {
      setBatchStatus("Подготовка пакета…");
      var preview = await api("/api/content/batches/prepare", {
        method: "POST",
        body: formData(values)
      });
      if (!preview.canStart) {
        setBatchStatus("Пакет не готов: " + (preview.blockedReason || "нет плана"), true);
        return;
      }
      state.batchPlan = preview.plan;
      setBatchStatus(
        "Готово к старту: " + preview.plan.pages.length + " страниц · лимит "
          + preview.plan.maxTotalTokens + " токенов · план "
          + String(preview.plan.planDigest).slice(0, 8)
      );
      if (start) start.disabled = false;
    } catch (err) {
      state.batchPlan = null;
      setBatchStatus("Ошибка подготовки пакета: " + err.message, true);
    }
  }

  async function startBatch() {
    if (readonly || !state.batchPlan) return;
    var values = batchForm();
    values.plan_digest = state.batchPlan.planDigest;
    try {
      var payload = await api("/api/content/batches", {
        method: "POST",
        body: formData(values)
      });
      state.batchId = payload.batchId;
      renderBatch(payload);
      if (state.batchTimer) clearInterval(state.batchTimer);
      state.batchTimer = setInterval(pollBatch, 1500);
    } catch (err) {
      setBatchStatus("Ошибка старта пакета: " + err.message, true);
    }
  }

  async function controlBatch(action) {
    if (readonly || !state.batchId) return;
    try {
      var payload = await api(
        "/api/content/batches/" + encodeURIComponent(state.batchId)
          + "/" + action,
        { method: "POST", body: formData({}) }
      );
      renderBatch(payload);
      if (action === "resume" && !state.batchTimer) {
        state.batchTimer = setInterval(pollBatch, 1500);
      }
    } catch (err) {
      setBatchStatus("Команда отклонена: " + err.message, true);
    }
  }


  function setTab(tab) {
    state.tab = tab;
    renderTabs();
    if (tab === "brief" && state.page) loadArtifacts();
  }

  function openDialog() {
    KA.openModal("content-pages");
    state.tab = "semantics";
    setCreateError("");
    setDetailError("");
    renderTabs();
    loadReaderCapabilities();
    loadProfile();
    loadPages(state.page ? state.page.pageId : "");
    if (state.batchId) pollBatch();
    else loadBatches();
  }

  function bind() {
    qsa("[data-content-new-toggle]").forEach(function (button) {
      button.addEventListener("click", function () {
        if (readonly) return;
        var form = qs("[data-content-create]");
        showCreateForm(!!(form && form.hidden));
      });
    });
    qsa("[data-content-create-cancel]").forEach(function (button) {
      button.addEventListener("click", function () { showCreateForm(false); });
    });
    var createButton = qs("[data-content-create-run]");
    if (createButton) createButton.addEventListener("click", createPage);
    var refresh = qs("[data-content-refresh]");
    if (refresh) {
      refresh.addEventListener("click", function () {
        loadPages(state.page ? state.page.pageId : "");
      });
    }
    var migration = qs("[data-content-migration]");
    if (migration) migration.addEventListener("click", toggleMigrationPreview);
    var migrationClose = qs("[data-content-migration-close]");
    if (migrationClose) {
      migrationClose.addEventListener("click", function () {
        var panel = qs("[data-content-migration-panel]");
        if (panel) panel.hidden = true;
      });
    }
    var pageSelect = qs("[data-content-page-select]");
    if (pageSelect) {
      pageSelect.addEventListener("change", function () {
        setDetailError("");
        loadPage(pageSelect.value);
      });
    }
    qsa("[data-content-tab]").forEach(function (button) {
      button.addEventListener("click", function () { setTab(button.dataset.contentTab); });
    });
    var assignButton = qs("[data-content-assign-run]");
    if (assignButton) assignButton.addEventListener("click", assignGroup);
    var snapshotButton = qs("[data-content-snapshot]");
    if (snapshotButton) snapshotButton.addEventListener("click", buildSnapshot);
    var prepareButton = qs("[data-content-task-prepare]");
    if (prepareButton) prepareButton.addEventListener("click", prepareTask);
    var startButton = qs("[data-content-task-start]");
    if (startButton) startButton.addEventListener("click", startTask);
    var providerSelect = qs("[data-content-provider]");
    if (providerSelect) {
      providerSelect.addEventListener("change", function () {
        state.taskPlan = null;
        state.taskKey = "";
        state.taskProvider = "";
        resetTaskPanel("Reader изменён. Подготовьте задачу заново.");
      });
    }
    var goalSelect = qs("[data-content-goal]");
    var commissionWrap = qs("[data-content-commission-wrap]");
    var modeSelect = qs("[data-content-mode]");
    var tokensWrap = qs("[data-content-tokens-wrap]");
    if (modeSelect) {
      modeSelect.addEventListener("change", function () {
        if (tokensWrap) tokensWrap.hidden = modeSelect.value !== "auto";
        state.taskPlan = null;
        state.taskKey = "";
        resetTaskPanel("Режим изменён. Подготовьте задачу заново.");
      });
    }
    var profileSave = qs("[data-content-llm-save]");
    if (profileSave) profileSave.addEventListener("click", saveProfile);
    var batchPrepare = qs("[data-content-batch-prepare]");
    if (batchPrepare) batchPrepare.addEventListener("click", prepareBatch);
    var batchStart = qs("[data-content-batch-start]");
    if (batchStart) batchStart.addEventListener("click", startBatch);
    var batchPause = qs("[data-content-batch-pause]");
    if (batchPause) {
      batchPause.addEventListener("click", function () { controlBatch("pause"); });
    }
    var batchResume = qs("[data-content-batch-resume]");
    if (batchResume) {
      batchResume.addEventListener("click", function () { controlBatch("resume"); });
    }
    var batchCancel = qs("[data-content-batch-cancel]");
    if (batchCancel) {
      batchCancel.addEventListener("click", function () { controlBatch("cancel"); });
    }
    if (goalSelect) {
      goalSelect.addEventListener("change", function () {
        if (commissionWrap) commissionWrap.hidden = goalSelect.value !== "draft";
        state.taskPlan = null;
        state.taskKey = "";
        resetTaskPanel("Цель изменена. Подготовьте задачу заново.");
      });
    }
    if (readonly) {
      if (prepareButton) prepareButton.disabled = true;
      if (startButton) startButton.disabled = true;
      if (profileSave) profileSave.disabled = true;
      if (batchPrepare) batchPrepare.disabled = true;
      if (batchStart) batchStart.disabled = true;
    }
    var assign = qs("[data-content-assign]");
    if (assign) assign.hidden = true;
  }

  KA.registerAction("content-pages", openDialog);
  bind();
})();
