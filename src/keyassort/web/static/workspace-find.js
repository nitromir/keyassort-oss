/* Find and replace window: two tabs, shared result table, F1/Enter keys.
 * Loaded after workspace.js and extends the `window.KA` namespace.
 */
(function () {
  "use strict";

  var KA = window.KA;
  if (!KA) return;

  var state = KA.state;
  var qs = KA.qs;
  var qsa = KA.qsa;
  var el = KA.el;
  var api = KA.api;
  var formData = KA.formData;
  var setStatus = KA.setStatus;

  var findState = {
    panel: "find",
    rows: [],
    current: -1,
    searched: false,
    changedIds: []
  };

  function findOverlay() { return qs('[data-modal="find"]'); }
  function reparseOverlay() { return qs('[data-modal="reparse"]'); }

  function controlsFor(panel) {
    var replace = panel === "replace";
    return {
      replace: replace,
      query: qs(replace ? "[data-find-query-replace]" : "[data-find-query]"),
      caseSensitive: qs(replace ? "[data-find-case-replace]" : "[data-find-case]"),
      area: qs(replace ? "[data-find-area-replace]" : "[data-find-area]"),
      tabs: qs(replace ? "[data-find-tabs-replace]" : "[data-find-tabs]"),
      mode: qs(replace ? "[data-find-mode-replace]" : "[data-find-mode]"),
      words: qs(replace ? "[data-find-words-replace]" : "[data-find-words]"),
      replacement: qs("[data-find-replace]"),
      count: qs(replace ? "[data-find-count-replace]" : "[data-find-count]"),
      message: qs(replace ? "[data-find-message-replace]" : "[data-find-message]")
    };
  }

  function setMessage(controls, text, isError) {
    if (!controls || !controls.message) return;
    controls.message.textContent = text || "";
    controls.message.style.color = isError ? "#9c3127" : "#145c33";
  }

  function requestData(controls) {
    var data = {
      query: controls.query.value.trim(),
      scope: "all",
      area: controls.area.value,
      tabs: controls.tabs.value,
      match: controls.words.value,
      case_sensitive: controls.caseSensitive.checked ? 1 : 0,
      regex: controls.mode.value === "regex" ? 1 : 0
    };
    if (controls.tabs.value === "current") {
      var left = state.tabs.clusters && state.tabs.clusters.tabId;
      var right = state.tabs.results && state.tabs.results.tabId;
      if (left) data.left_tab_id = left;
      if (right) data.right_tab_id = right;
    }
    return data;
  }

  function updateCount(count) {
    var text = "Найдено фраз: " + count;
    qs("[data-find-count]").textContent = text;
    qs("[data-find-count-replace]").textContent = text;
  }

  function switchPanel(name) {
    findState.panel = name;
    qsa("[data-find-tab]").forEach(function (button) {
      var active = button.dataset.findTab === name;
      button.classList.toggle("active", active);
      button.setAttribute("aria-selected", String(active));
    });
    qsa("[data-find-panel]").forEach(function (panel) {
      panel.hidden = panel.dataset.findPanel !== name;
    });
  }

  function markRow(index) {
    qsa("[data-find-rows] tr[data-index]").forEach(function (tr) {
      var selected = Number(tr.dataset.index) === index;
      tr.classList.toggle("selected", selected);
      var box = tr.querySelector("input[type=checkbox]");
      if (box) box.checked = selected;
    });
    findState.current = index;
  }

  function renderRows() {
    var body = qs("[data-find-rows]");
    body.textContent = "";
    findState.rows.forEach(function (row, index) {
      var tr = document.createElement("tr");
      tr.dataset.index = String(index);
      var cell = document.createElement("td");
      var box = document.createElement("input");
      box.type = "checkbox";
      cell.appendChild(box);
      tr.appendChild(cell);
      tr.appendChild(el("td", "", row.area === "left" ? "Слева" : "Справа"));
      tr.appendChild(el("td", "", row.tab_name || ""));
      tr.appendChild(el("td", "", row.group || ""));
      tr.appendChild(el("td", "ka-find-phrase", row.text || ""));
      tr.addEventListener("click", function (event) {
        if (event.target !== box) markRow(index);
      });
      box.addEventListener("change", function () {
        tr.classList.toggle("selected", box.checked);
        if (box.checked) findState.current = index;
      });
      body.appendChild(tr);
    });
    if (!findState.rows.length) {
      var empty = document.createElement("tr");
      var td = el("td", "ka-hint", findState.searched ? "Совпадений нет." : "");
      td.colSpan = 5;
      empty.appendChild(td);
      body.appendChild(empty);
      findState.current = -1;
    } else if (findState.current >= findState.rows.length) {
      findState.current = findState.rows.length - 1;
    }
    if (findState.current >= 0) markRow(findState.current);
  }

  async function runFind(panel) {
    var controls = controlsFor(panel || findState.panel);
    var query = controls.query.value.trim();
    if (!query) {
      setMessage(controls, "Введите фразу для поиска.", true);
      return;
    }
    setMessage(controls, "");
    try {
      var payload = await api("/api/workspace/find", {
        method: "POST",
        body: formData(requestData(controls))
      });
      findState.rows = payload.rows || [];
      findState.searched = true;
      findState.current = findState.rows.length ? 0 : -1;
      renderRows();
      updateCount(findState.rows.length);
      setStatus(payload.count_text || ("Найдено фраз: " + findState.rows.length));
    } catch (err) {
      setMessage(controls, "Ошибка: " + err.message, true);
      setStatus("Ошибка: " + err.message, true);
    }
  }

  function addChanged(ids) {
    (ids || []).forEach(function (item) {
      var value = Number(item);
      if (findState.changedIds.indexOf(value) === -1) findState.changedIds.push(value);
    });
  }

  function skippedText(skipped) {
    if (!skipped || !skipped.length) return "";
    var messages = skipped.map(function (item) { return item.message || item.reason || ""; });
    if (messages.length > 3) {
      messages = messages.slice(0, 3).concat(["ещё " + (skipped.length - 3)]);
    }
    return messages.join(" | ");
  }

  async function replaceCurrent() {
    if (KA.readonly) {
      setStatus("Проект открыт в режиме «только для чтения»", true);
      return;
    }
    var controls = controlsFor("replace");
    var query = controls.query.value.trim();
    if (!query) {
      setMessage(controls, "Введите фразу для замены.", true);
      return;
    }
    var index = findState.current;
    var row = findState.rows[index];
    if (!row) {
      setMessage(controls, "Нет выбранной строки: сначала найдите фразы.", true);
      return;
    }
    var data = requestData(controls);
    data.replacement = controls.replacement.value;
    data.ids = String(row.phrase_id);
    try {
      var payload = await api("/api/workspace/replace", {
        method: "POST",
        body: formData(data)
      });
      addChanged(payload.changed_ids);
      var warning = skippedText(payload.skipped);
      if (payload.replaced) {
        findState.rows.splice(index, 1);
        findState.current = findState.rows.length ? Math.min(index, findState.rows.length - 1) : -1;
        renderRows();
        updateCount(findState.rows.length);
      }
      setMessage(controls, payload.count_text + (warning ? " Пропущено: " + warning : ""), !!warning);
      setStatus(payload.count_text);
      if (payload.replaced) await KA.reloadBothTabs();
    } catch (err) {
      setMessage(controls, "Ошибка: " + err.message, true);
      setStatus("Ошибка: " + err.message, true);
    }
  }

  async function replaceAll() {
    if (KA.readonly) {
      setStatus("Проект открыт в режиме «только для чтения»", true);
      return;
    }
    var controls = controlsFor("replace");
    var query = controls.query.value.trim();
    if (!query) {
      setMessage(controls, "Введите фразу для замены.", true);
      return;
    }
    var ids = [];
    findState.rows.forEach(function (row) {
      if (ids.indexOf(row.phrase_id) === -1) ids.push(row.phrase_id);
    });
    if (!ids.length) {
      setMessage(controls, "Нет найденных фраз: сначала найдите фразы.", true);
      return;
    }
    var data = requestData(controls);
    data.replacement = controls.replacement.value;
    data.ids = ids.join(",");
    try {
      var payload = await api("/api/workspace/replace", {
        method: "POST",
        body: formData(data)
      });
      addChanged(payload.changed_ids);
      var warning = skippedText(payload.skipped);
      setStatus(payload.count_text);
      await KA.reloadBothTabs();
      await runFind("replace");
      setMessage(
        controls,
        payload.count_text + (warning ? " Пропущено: " + warning : ""),
        !!warning
      );
      setStatus(payload.count_text);
    } catch (err) {
      setMessage(controls, "Ошибка: " + err.message, true);
      setStatus("Ошибка: " + err.message, true);
    }
  }

  function openFind() {
    var selected = KA.selectedEntries("phrase")[0];
    var findQuery = qs("[data-find-query]");
    var replaceQuery = qs("[data-find-query-replace]");
    if (selected && selected.text) {
      if (!findQuery.value) findQuery.value = selected.text;
      if (!replaceQuery.value) replaceQuery.value = selected.text;
    }
    switchPanel("find");
    renderRows();
    KA.openModal("find");
    setTimeout(function () { findQuery.focus(); }, 0);
  }

  function openReparse() {
    if (!findState.changedIds.length) return;
    var overlay = reparseOverlay();
    if (!overlay || !overlay.hidden) return;
    qs("[data-reparse-status]").textContent = "";
    KA.openModal("reparse");
  }

  function maybeReparse() {
    if (!findState.changedIds.length) return;
    if (findOverlay().hidden) {
      // Allow the close handler to finish before stacking the question.
      setTimeout(openReparse, 0);
    }
  }

  function cancelReparse() {
    findState.changedIds = [];
    KA.closeModal(reparseOverlay());
  }

  async function runReparse() {
    var ids = findState.changedIds.slice();
    if (!ids.length) {
      KA.closeModal(reparseOverlay());
      return;
    }
    var checked = qs('input[name="ka-reparse-engine"]:checked');
    var choice = checked ? checked.value : "google";
    var engines = choice === "both" ? ["yandex", "google"] : [choice];
    var status = qs("[data-reparse-status]");
    status.textContent = "Пересбор выдачи…";
    try {
      var parts = [];
      for (var index = 0; index < engines.length; index += 1) {
        var payload = await api("/api/workspace/collect", {
          method: "POST",
          body: formData({
            kind: "serp",
            ids: ids.join(","),
            engine: engines[index],
            top_n: 10
          })
        });
        parts.push(engines[index] + ": " + (payload.phrases || 0));
      }
      findState.changedIds = [];
      status.textContent = "Пересбор завершён (" + parts.join(", ") + ")";
      setStatus("Выдача пересобрана");
      await KA.reloadBothTabs();
      setTimeout(function () { KA.closeModal(reparseOverlay()); }, 800);
    } catch (err) {
      status.textContent = "Ошибка: " + err.message;
    }
  }

  function handleKeys(event) {
    var overlay = findOverlay();
    if (!overlay || overlay.hidden) return;
    var reparse = reparseOverlay();
    if (event.key === "Escape") {
      // The global handler closes every overlay after this capture listener.
      if (reparse && !reparse.hidden) return;
      setTimeout(openReparse, 0);
      return;
    }
    if (event.key === "F1" && findState.panel === "replace") {
      event.preventDefault();
      replaceCurrent();
      return;
    }
    if (event.key === "Enter" && event.target && event.target.matches(
      "[data-find-query], [data-find-query-replace]"
    )) {
      event.preventDefault();
      runFind(event.target.matches("[data-find-query-replace]") ? "replace" : "find");
    }
  }

  function bind() {
    qsa("[data-find-tab]").forEach(function (button) {
      button.addEventListener("click", function () {
        switchPanel(button.dataset.findTab);
      });
    });
    qsa("[data-find-run]").forEach(function (button) {
      button.addEventListener("click", function () { runFind("find"); });
    });
    qsa("[data-find-run-replace]").forEach(function (button) {
      button.addEventListener("click", function () { runFind("replace"); });
    });
    qsa("[data-find-replace-one]").forEach(function (button) {
      button.addEventListener("click", replaceCurrent);
    });
    qsa("[data-find-replace-all]").forEach(function (button) {
      button.addEventListener("click", replaceAll);
    });
    qsa('[data-modal="find"] [data-close]').forEach(function (button) {
      button.addEventListener("click", maybeReparse);
    });
    var overlay = findOverlay();
    if (overlay) {
      overlay.addEventListener("mousedown", function (event) {
        if (event.target === overlay) maybeReparse();
      });
    }
    var reparse = reparseOverlay();
    if (reparse) {
      qsa("[data-close]", reparse).forEach(function (button) {
        button.addEventListener("click", cancelReparse);
      });
      reparse.addEventListener("mousedown", function (event) {
        if (event.target === reparse) cancelReparse();
      });
      qsa("[data-reparse-cancel]").forEach(function (button) {
        button.addEventListener("click", cancelReparse);
      });
      qsa("[data-reparse-run]").forEach(function (button) {
        button.addEventListener("click", runReparse);
      });
    }
    if (KA.readonly) {
      qsa("[data-find-replace-one], [data-find-replace-all], [data-find-replace]")
        .forEach(function (node) { node.disabled = true; });
    }
    document.addEventListener("keydown", handleKeys, true);
    KA.registerAction("find-replace", openFind);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bind);
  } else {
    bind();
  }
})();
