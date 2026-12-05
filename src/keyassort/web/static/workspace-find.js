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
    lastPanel: "find",
    rows: [],
    current: -1,
    selection: [],
    searched: false,
    changedIds: [],
    searchTabs: null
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
      // Вкладки фиксируются на старте поиска, а не на момент операции.
      var tabs = findState.searchTabs || {};
      var left = tabs.left || (state.tabs.clusters && state.tabs.clusters.tabId);
      var right = tabs.right || (state.tabs.results && state.tabs.results.tabId);
      if (left) data.left_tab_id = left;
      if (right) data.right_tab_id = right;
    }
    return data;
  }

  function snapshotTabs(controls) {
    findState.searchTabs = controls.tabs.value === "current"
      ? {
        left: state.tabs.clusters && state.tabs.clusters.tabId,
        right: state.tabs.results && state.tabs.results.tabId
      }
      : null;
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

  function selectedRows() {
    return findState.selection
      .map(function (index) { return findState.rows[index]; })
      .filter(Boolean);
  }

  function selectedPhraseIds() {
    var ids = [];
    selectedRows().forEach(function (row) {
      if (ids.indexOf(row.phrase_id) === -1) ids.push(row.phrase_id);
    });
    return ids;
  }

  function updateRowSelection() {
    qsa("[data-find-rows] tr[data-index]").forEach(function (tr) {
      var index = Number(tr.dataset.index);
      tr.classList.toggle("selected", findState.selection.indexOf(index) !== -1);
      tr.classList.toggle("current", index === findState.current);
    });
  }

  function selectRowAt(index, event) {
    if (event && event.shiftKey && findState.current >= 0) {
      var start = Math.min(findState.current, index);
      var end = Math.max(findState.current, index);
      findState.selection = [];
      for (var cursor = start; cursor <= end; cursor += 1) {
        findState.selection.push(cursor);
      }
    } else if (event && (event.ctrlKey || event.metaKey)) {
      var at = findState.selection.indexOf(index);
      if (at === -1) findState.selection.push(index);
      else findState.selection.splice(at, 1);
    } else {
      findState.selection = [index];
    }
    findState.current = index;
    updateRowSelection();
  }

  function navigateRow(row) {
    if (!row || !KA.revealPhrase) return;
    KA.revealPhrase(
      row.area, row.tab_id, row.group_id, row.phrase_id, row.record_id
    );
  }

  function renderRows() {
    var body = qs("[data-find-rows]");
    body.textContent = "";
    findState.rows.forEach(function (row, index) {
      var tr = document.createElement("tr");
      tr.dataset.index = String(index);
      tr.appendChild(el("td", "", row.area === "left" ? "Слева" : "Справа"));
      tr.appendChild(el("td", "", row.tab_name || ""));
      tr.appendChild(el("td", "", row.group || ""));
      tr.appendChild(el("td", "ka-find-phrase", row.text || ""));
      tr.addEventListener("click", function (event) {
        selectRowAt(index, event);
        // Modeless-навигация: клик подсвечивает строку главной панели.
        navigateRow(row);
      });
      tr.addEventListener("contextmenu", function (event) {
        event.preventDefault();
        if (findState.selection.indexOf(index) === -1) selectRowAt(index, event);
        openRowMenu(event.clientX, event.clientY);
      });
      body.appendChild(tr);
    });
    if (!findState.rows.length) {
      var empty = document.createElement("tr");
      var td = el("td", "ka-hint", findState.searched ? "Совпадений нет." : "");
      td.colSpan = 4;
      empty.appendChild(td);
      body.appendChild(empty);
      findState.current = -1;
      findState.selection = [];
    } else {
      findState.selection = findState.selection.filter(function (index) {
        return index < findState.rows.length;
      });
      if (findState.current >= findState.rows.length) {
        findState.current = findState.rows.length - 1;
      }
    }
    updateRowSelection();
  }

  function openRowMenu(x, y) {
    var rows = selectedRows();
    var count = rows.length || (findState.rows[findState.current] ? 1 : 0);
    if (!rows.length && count) rows = [findState.rows[findState.current]];
    KA.showMenu(x, y, [
      {
        label: count > 1 ? "Удалить выбранные (" + count + ")" : "Удалить фразу",
        disabled: KA.readonly,
        run: function () { deleteRows(rows); }
      },
      {
        label: "Показать в панели",
        run: function () { navigateRow(rows[0]); }
      }
    ]);
  }

  async function runFind(panel, options) {
    options = options || {};
    var controls = controlsFor(panel || findState.panel);
    var query = controls.query.value.trim();
    if (!query) {
      setMessage(controls, "Введите фразу для поиска.", true);
      return false;
    }
    setMessage(controls, "");
    if (!options.silent) snapshotTabs(controls);
    try {
      var payload = await api("/api/workspace/find", {
        method: "POST",
        body: formData(requestData(controls))
      });
      var keep = options.next ? findState.current + 1 : options.keepCurrent;
      findState.lastPanel = panel || findState.panel;
      findState.rows = payload.rows || [];
      findState.searched = true;
      if (findState.rows.length && typeof keep === "number") {
        findState.current = options.next
          ? keep % findState.rows.length
          : Math.min(keep, findState.rows.length - 1);
      } else {
        findState.current = findState.rows.length ? 0 : -1;
      }
      // Пустое выделение = вся найденная выборка; текущая строка лишь курсор.
      findState.selection = options.next && findState.current >= 0
        ? [findState.current] : [];
      renderRows();
      updateCount(findState.rows.length);
      if (options.next && findState.current >= 0) {
        navigateRow(findState.rows[findState.current]);
      }
      if (!options.silent) {
        setStatus(payload.count_text || ("Найдено фраз: " + findState.rows.length));
      }
      return true;
    } catch (err) {
      setMessage(controls, "Ошибка: " + err.message, true);
      setStatus("Ошибка: " + err.message, true);
      return false;
    }
  }

  async function findNext(panel) {
    panel = panel || findState.panel;
    var controls = controlsFor(panel);
    if (!controls.query.value.trim()) {
      setMessage(controls, "Введите фразу для поиска.", true);
      return;
    }
    // «Найти» — одиночный поиск: курсор на следующее совпадение.
    await runFind(panel, { next: true });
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

  async function applyReplace(ids, panel, nextIndex) {
    var controls = controlsFor(panel);
    var query = controls.query.value.trim();
    if (!query) {
      setMessage(controls, "Введите фразу для замены.", true);
      return;
    }
    if (!ids.length) {
      setMessage(controls, "Нет выбранных строк: сначала найдите фразы.", true);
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
      var text = payload.count_text + (warning ? " Пропущено: " + warning : "");
      // Деревья перечитываем сразу: результаты и счётчики не устаревают.
      await KA.reloadBothTabs();
      await runFind(panel, { silent: true, keepCurrent: nextIndex });
      setMessage(controls, text, !!warning);
      setStatus(text);
    } catch (err) {
      setMessage(controls, "Ошибка: " + err.message, true);
      setStatus("Ошибка: " + err.message, true);
    }
  }

  async function replaceCurrent() {
    if (KA.readonly) {
      setStatus("Проект открыт в режиме «только для чтения»", true);
      return;
    }
    var ids = selectedPhraseIds();
    if (!ids.length) {
      var row = findState.rows[findState.current];
      if (row) ids = [row.phrase_id];
    }
    await applyReplace(ids, "replace", findState.current);
  }

  async function replaceAll() {
    if (KA.readonly) {
      setStatus("Проект открыт в режиме «только для чтения»", true);
      return;
    }
    // Непустое выделение ограничивает замену; пустое — все найденные строки.
    var ids = selectedPhraseIds();
    if (!ids.length) {
      findState.rows.forEach(function (row) {
        if (ids.indexOf(row.phrase_id) === -1) ids.push(row.phrase_id);
      });
    }
    await applyReplace(ids, "replace", 0);
  }

  async function deleteRows(rows) {
    if (KA.readonly) {
      setStatus("Проект открыт в режиме «только для чтения»", true);
      return;
    }
    var ids = [];
    (rows || selectedRows()).forEach(function (row) {
      if (ids.indexOf(row.phrase_id) === -1) ids.push(row.phrase_id);
    });
    if (!ids.length) {
      setMessage(controlsFor(findState.panel), "Не выбраны фразы для удаления.", true);
      return;
    }
    var panel = findState.panel;
    var controls = controlsFor(panel);
    try {
      var payload = await api("/api/workspace/find/delete", {
        method: "POST",
        body: formData({ ids: ids.join(",") })
      });
      await KA.reloadBothTabs();
      var last = controlsFor(findState.lastPanel);
      if (last.query.value.trim()) {
        await runFind(findState.lastPanel, { silent: true });
      } else {
        findState.rows = findState.rows.filter(function (row) {
          return ids.indexOf(row.phrase_id) === -1;
        });
        findState.current = findState.rows.length ? 0 : -1;
        findState.selection = findState.current >= 0 ? [0] : [];
        renderRows();
        updateCount(findState.rows.length);
      }
      var text = payload.count_text || ("Удалено фраз: " + payload.deleted);
      if (payload.rows) text += ", строк: " + payload.rows;
      setMessage(controls, text, false);
      setStatus(text);
    } catch (err) {
      setMessage(controls, "Ошибка: " + err.message, true);
      setStatus("Ошибка: " + err.message, true);
    }
  }

  function openFind() {
    var findQuery = qs("[data-find-query]");
    var replaceQuery = qs("[data-find-query-replace]");
    findQuery.value = "";
    replaceQuery.value = "";
    qs("[data-find-replace]").value = "";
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
    if (event.key === "F2" && findState.panel === "replace") {
      event.preventDefault();
      replaceCurrent();
      return;
    }
    if (event.key === "F3") {
      event.preventDefault();
      findNext(findState.panel);
      return;
    }
    if (event.key === "F4") {
      event.preventDefault();
      runFind(findState.panel);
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
    qsa("[data-find-next]").forEach(function (button) {
      button.addEventListener("click", function () { findNext("find"); });
    });
    qsa("[data-find-next-replace]").forEach(function (button) {
      button.addEventListener("click", function () { findNext("replace"); });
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
