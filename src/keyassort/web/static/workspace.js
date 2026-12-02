/* KeyAssort-like dual-pane workspace for keyassort-oss. Vanilla JS, offline. */
(function () {
  "use strict";

  var app = document.querySelector("[data-workspace]");
  if (!app) return;

  var readonly = app.dataset.readonly === "true";
  var MUTATING = ["cluster", "new-group", "rename", "delete", "add-phrase"];

  var state = {
    engine: localStorage.getItem("ka.engine") === "yandex" ? "yandex" : "google",
    zoom: Number(localStorage.getItem("ka.zoom")) || 100,
    selected: null,
    prompt: null,
    deleteTarget: null,
    busy: false,
    tabs: {
      clusters: { nodes: [], stats: {}, expanded: new Set(), phrases: new Map(), filter: "", loading: false, error: "" },
      results: { nodes: [], stats: {}, expanded: new Set(), phrases: new Map(), filter: "", loading: false, error: "" }
    }
  };

  function qs(sel, root) { return (root || app).querySelector(sel); }
  function qsa(sel, root) { return Array.prototype.slice.call((root || app).querySelectorAll(sel)); }
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function fmt(value) {
    if (value === null || value === undefined || value === "") return "";
    var num = Number(value);
    if (!isFinite(num)) return String(value);
    return num.toLocaleString("ru-RU");
  }
  function fmtVolume(value) {
    var num = Number(value);
    if (!isFinite(num) || !num) return "";
    return num.toLocaleString("ru-RU", { maximumFractionDigits: 0 });
  }
  function formData(values) {
    var data = new FormData();
    Object.keys(values).forEach(function (key) { data.append(key, values[key]); });
    return data;
  }
  async function api(url, options) {
    var response = await fetch(url, Object.assign({ credentials: "same-origin" }, options || {}));
    var payload = null;
    try { payload = await response.json(); } catch (err) { payload = null; }
    if (!response.ok) {
      throw new Error((payload && payload.error) || ("HTTP " + response.status));
    }
    return payload || {};
  }
  function setStatus(text, isError) {
    var status = qs("[data-global-status]");
    var ready = qs("[data-ready]");
    if (status) status.textContent = text;
    if (ready) {
      ready.textContent = text;
      ready.classList.toggle("ka-ready", !isError);
    }
  }
  window.addEventListener("error", function (event) {
    setStatus("Ошибка интерфейса: " + (event.message || "неизвестно"), true);
  });
  window.addEventListener("unhandledrejection", function (event) {
    var reason = event.reason && event.reason.message ? event.reason.message : String(event.reason);
    setStatus("Ошибка интерфейса: " + reason, true);
  });
  function findNode(nodes, id) {
    for (var i = 0; i < nodes.length; i += 1) {
      if (Number(nodes[i].id) === Number(id)) return nodes[i];
      var found = findNode(nodes[i].children || [], id);
      if (found) return found;
    }
    return null;
  }
  function expandPath(tab, groupId) {
    var data = state.tabs[tab];
    function walk(nodes, path) {
      for (var i = 0; i < nodes.length; i += 1) {
        var node = nodes[i];
        if (Number(node.id) === Number(groupId)) {
          path.forEach(function (id) { data.expanded.add(Number(id)); });
          data.expanded.add(Number(groupId));
          return true;
        }
        if (walk(node.children || [], path.concat([node.id]))) return true;
      }
      return false;
    }
    return walk(data.nodes, []);
  }
  function currentTab() {
    if (state.selected && state.selected.tab) return state.selected.tab;
    return "results";
  }

  /* --- statistics and bottom bar -------------------------------------- */

  function updateStats(tab) {
    var data = state.tabs[tab];
    var stats = data.stats || {};
    var status = qs('[data-status="' + tab + '"]');
    var collected = qs('[data-collected="' + tab + '"]');
    if (status) {
      status.textContent = "Фраз/групп: " + fmt(stats.phrases || 0) + "/" + fmt(stats.groups || 0);
    }
    if (collected) {
      collected.textContent = "Собрано данных: " + fmt(stats.collected || 0) + " из " + fmt(stats.phrases || 0);
    }
  }
  function updateTotals() {
    var stats = state.tabs.clusters.stats || {};
    var total = qs("[data-total-collected]");
    if (total) {
      total.textContent = "Собрано всего: " + fmt(stats.collected || 0) + " из " + fmt(stats.phrases || 0);
    }
  }

  /* --- tree loading ---------------------------------------------------- */

  async function loadTree(tab, options) {
    var data = state.tabs[tab];
    data.loading = true;
    data.error = "";
    if (!options || !options.keepSelection) {
      data.expanded = new Set();
      data.phrases = new Map();
      if (state.selected && state.selected.tab === tab) clearSelection();
    }
    if (!options || !options.silent) renderTab(tab);
    try {
      var payload = await api("/api/workspace/tree?tab=" + encodeURIComponent(tab));
      data.nodes = payload.nodes || [];
      data.stats = payload.stats || {};
      data.loading = false;
      renderTab(tab);
      updateStats(tab);
      if (tab === "clusters") updateTotals();
      return payload;
    } catch (err) {
      data.loading = false;
      data.error = err.message;
      renderTab(tab);
      setStatus("Ошибка загрузки: " + err.message, true);
      return null;
    }
  }

  async function reloadBothTabs() {
    await Promise.all([loadTree("clusters"), loadTree("results")]);
  }

  /* --- rendering ------------------------------------------------------- */

  function filterNodes(nodes, needle, tab) {
    var out = [];
    nodes.forEach(function (node) {
      var children = filterNodes(node.children || [], needle, tab);
      var bucket = state.tabs[tab].phrases.get(Number(node.id));
      var phraseHits = bucket
        ? bucket.items.filter(function (phrase) { return (phrase.text || "").toLowerCase().indexOf(needle) !== -1; })
        : [];
      var self = (node.name || "").toLowerCase().indexOf(needle) !== -1;
      if (!self && !children.length && !phraseHits.length) return;
      var copy = Object.assign({}, node, { children: children });
      copy._auto = !self && (children.length > 0 || phraseHits.length > 0);
      out.push(copy);
    });
    return out;
  }

  function renderTab(tab) {
    var data = state.tabs[tab];
    var table = qs('[data-table="' + tab + '"]');
    if (!table) return;
    var scroll = table.scrollTop;
    table.textContent = "";
    if (data.loading && !data.nodes.length) {
      table.appendChild(el("div", "ka-loading", "Загрузка дерева…"));
      return;
    }
    if (data.error) {
      table.appendChild(el("div", "ka-empty", "Не удалось загрузить: " + data.error));
      return;
    }
    var needle = (data.filter || "").trim().toLowerCase();
    var nodes = needle ? filterNodes(data.nodes, needle, tab) : data.nodes;
    if (!nodes.length) {
      table.appendChild(el("div", "ka-empty", needle ? "Ничего не найдено." : "Нет данных."));
      return;
    }
    nodes.forEach(function (node) { renderGroup(table, tab, node, 0, needle); });
    table.scrollTop = scroll;
  }

  function buildGroupRow(tab, node, depth) {
    var row = el("div", "ka-row group ka-" + tab + (Number(node.id) === -1 ? " ungrouped" : ""));
    row.dataset.kind = "group";
    row.dataset.id = String(node.id);
    row.dataset.tab = tab;
    row.dataset.depth = String(depth);
    row.dataset.name = node.name || "";
    row.style.setProperty("--depth", depth);
    row.draggable = !readonly && Number(node.id) !== -1;

    var name = el("span", "ka-name");
    var toggle = el("button", "ka-toggle");
    toggle.type = "button";
    toggle.textContent = "+";
    toggle.setAttribute("aria-label", "Развернуть");
    name.appendChild(toggle);
    name.appendChild(el("span", "ka-ico"));
    var label = el("span", "ka-label", node.name || "(без названия)");
    label.title = node.name || "";
    name.appendChild(label);
    row.appendChild(name);

    row.appendChild(el("span", "ka-num", fmt(node.total || node.count || 0)));
    row.appendChild(el("span", "ka-num", fmtVolume(node.volume)));
    row.appendChild(el("span", "ka-num", node.min_volume ? fmtVolume(node.min_volume) : ""));
    if (tab === "clusters") {
      row.appendChild(el("span", "ka-num", node.strength ? fmt(node.strength) : ""));
    }
    row.appendChild(el("span", "ka-lang", node.language || ""));
    row.appendChild(el("span", "ka-vert", node.vertical || ""));

    row.addEventListener("click", function (event) {
      if (event.target.closest(".ka-toggle")) return;
      selectRow(row, tab, "group", node);
    });
    row.addEventListener("dblclick", function (event) {
      if (event.target.closest(".ka-toggle")) return;
      toggleGroup(tab, node, row);
    });
    row.addEventListener("contextmenu", function (event) {
      event.preventDefault();
      selectRow(row, tab, "group", node);
      showGroupMenu(event.clientX, event.clientY, tab, node);
    });
    toggle.addEventListener("click", function (event) {
      event.stopPropagation();
      toggleGroup(tab, node, row);
    });
    attachDropTarget(row, tab, node);
    return row;
  }

  function buildPhraseRow(tab, phrase, depth) {
    var row = el("div", "ka-row phrase ka-" + tab);
    row.dataset.kind = "phrase";
    row.dataset.id = String(phrase.row_id || phrase.phrase_id || 0);
    row.dataset.rowId = String(phrase.row_id || 0);
    row.dataset.phraseId = String(phrase.phrase_id || 0);
    row.dataset.tab = tab;
    row.dataset.depth = String(depth);
    row.dataset.name = phrase.text || "";
    row.style.setProperty("--depth", depth);
    row.draggable = !readonly && tab === "results";

    var name = el("span", "ka-name");
    var spacer = el("button", "ka-toggle empty");
    spacer.type = "button";
    spacer.tabIndex = -1;
    name.appendChild(spacer);
    name.appendChild(el("span", "ka-ico"));
    var label = el("span", "ka-label", phrase.text || "");
    label.title = phrase.text || "";
    name.appendChild(label);
    row.appendChild(name);

    row.appendChild(el("span", "ka-num", ""));
    row.appendChild(el("span", "ka-num", fmtVolume(phrase.volume)));
    row.appendChild(el("span", "ka-num", ""));
    if (tab === "clusters") row.appendChild(el("span", "ka-num", ""));
    row.appendChild(el("span", "ka-lang", phrase.language || ""));
    row.appendChild(el("span", "ka-vert", phrase.vertical || ""));

    row.addEventListener("click", function () { selectRow(row, tab, "phrase", phrase); });
    row.addEventListener("contextmenu", function (event) {
      event.preventDefault();
      selectRow(row, tab, "phrase", phrase);
      showPhraseMenu(event.clientX, event.clientY, tab, phrase);
    });
    if (row.draggable) {
      row.addEventListener("dragstart", function (event) {
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData("application/x-keyassort", JSON.stringify({
          kind: "phrase", tab: tab, rowId: Number(phrase.row_id), id: Number(phrase.row_id)
        }));
        event.dataTransfer.setData("text/plain", phrase.text || "");
      });
    }
    return row;
  }

  function renderGroup(container, tab, node, depth, filter) {
    var wrap = el("div", "ka-node");
    wrap.dataset.groupKey = tab + ":" + node.id;
    var row = buildGroupRow(tab, node, depth);
    wrap.appendChild(row);
    var subtree = el("div", "ka-subtree");
    wrap.appendChild(subtree);
    container.appendChild(wrap);

    var expanded = state.tabs[tab].expanded.has(Number(node.id)) || (filter && node._auto);
    if (expanded) {
      row.querySelector(".ka-toggle").textContent = "−";
      subtree.hidden = false;
      fillSubtree(subtree, tab, node, depth, filter);
    } else {
      subtree.hidden = true;
    }
  }

  function fillSubtree(subtree, tab, node, depth, filter) {
    subtree.textContent = "";
    (node.children || []).forEach(function (child) {
      renderGroup(subtree, tab, child, depth + 1, filter);
    });
    var bucket = state.tabs[tab].phrases.get(Number(node.id));
    if (bucket && bucket.loading) {
      subtree.appendChild(el("div", "ka-loading", "Загрузка фраз…"));
      return;
    }
    if (bucket && bucket.error) {
      subtree.appendChild(el("div", "ka-empty", bucket.error));
      return;
    }
    if (!bucket || !bucket.items.length) return;
    var items = bucket.items;
    if (filter) {
      items = items.filter(function (phrase) {
        return (phrase.text || "").toLowerCase().indexOf(filter) !== -1;
      });
    }
    items.forEach(function (phrase) { subtree.appendChild(buildPhraseRow(tab, phrase, depth + 1)); });
    if (!filter && bucket.total && bucket.total > bucket.items.length) {
      var more = el("div", "ka-loadmore",
        "Показать ещё — загружено " + fmt(bucket.items.length) + " из " + fmt(bucket.total));
      more.addEventListener("click", function () { loadPhrases(tab, Number(node.id), bucket.items.length); });
      subtree.appendChild(more);
    }
  }

  async function loadPhrases(tab, groupId, offset) {
    var data = state.tabs[tab];
    var bucket = data.phrases.get(Number(groupId));
    if (bucket && bucket.loading) return;
    if (!bucket) {
      bucket = { items: [], total: null, loading: true, error: "", offset: 0 };
      data.phrases.set(Number(groupId), bucket);
    } else {
      bucket.loading = true;
      bucket.error = "";
    }
    var wrap = qs('.ka-node[data-group-key="' + tab + ":" + groupId + '"]', qs('[data-table="' + tab + '"]'));
    if (wrap) {
      var node = findNode(data.nodes, groupId);
      var row = wrap.querySelector(".ka-row");
      var depth = row ? Number(row.dataset.depth || 0) : 0;
      fillSubtree(wrap.querySelector(".ka-subtree"), tab, node, depth, data.filter.trim().toLowerCase());
    }
    try {
      var payload = await api(
        "/api/workspace/phrases?tab=" + encodeURIComponent(tab) +
        "&group_id=" + encodeURIComponent(groupId) +
        "&limit=500&offset=" + encodeURIComponent(offset || 0)
      );
      bucket.items = offset ? bucket.items.concat(payload.phrases || []) : (payload.phrases || []);
      bucket.total = payload.total;
      bucket.loading = false;
      bucket.offset = bucket.items.length;
      refreshGroup(tab, groupId);
    } catch (err) {
      bucket.loading = false;
      bucket.error = "Фразы не загрузились: " + err.message;
      refreshGroup(tab, groupId);
      setStatus("Ошибка: " + err.message, true);
    }
  }

  function refreshGroup(tab, groupId) {
    var wrap = qs('.ka-node[data-group-key="' + tab + ":" + groupId + '"]', qs('[data-table="' + tab + '"]'));
    if (!wrap) return;
    var row = wrap.querySelector(".ka-row");
    var node = findNode(state.tabs[tab].nodes, groupId);
    if (!row || !node) return;
    fillSubtree(wrap.querySelector(".ka-subtree"), tab, node, Number(row.dataset.depth),
      state.tabs[tab].filter.trim().toLowerCase());
  }

  function toggleGroup(tab, node, row) {
    var data = state.tabs[tab];
    var wrap = row.closest(".ka-node");
    var subtree = wrap ? wrap.querySelector(".ka-subtree") : null;
    var toggle = row.querySelector(".ka-toggle");
    if (!subtree) return;
    if (data.expanded.has(Number(node.id))) {
      data.expanded.delete(Number(node.id));
      subtree.hidden = true;
      if (toggle) toggle.textContent = "+";
      return;
    }
    data.expanded.add(Number(node.id));
    subtree.hidden = false;
    if (toggle) toggle.textContent = "−";
    var depth = Number(row.dataset.depth || 0);
    fillSubtree(subtree, tab, node, depth, data.filter.trim().toLowerCase());
    var bucket = data.phrases.get(Number(node.id));
    if (!bucket && Number(node.count || 0) > 0) loadPhrases(tab, Number(node.id), 0);
  }

  function selectRow(row, tab, kind, payload) {
    qsa(".ka-row.selected", app).forEach(function (item) { item.classList.remove("selected"); });
    row.classList.add("selected");
    state.selected = { tab: tab, kind: kind, id: Number(payload.id || payload.row_id || 0), payload: payload };
    if (kind === "group") {
      setStatus("Выбрано: " + (payload.name || "(без названия)"));
    } else {
      setStatus("Фраза: " + (payload.text || ""));
    }
    updateButtons();
  }

  function clearSelection() {
    qsa(".ka-row.selected", app).forEach(function (item) { item.classList.remove("selected"); });
    state.selected = null;
    updateButtons();
  }

  /* --- drag and drop --------------------------------------------------- */

  function attachDropTarget(row, tab, node) {
    row.addEventListener("dragover", function (event) {
      var payload = dragPayload(event);
      if (!payload) return;
      if (payload.kind === "group" && (payload.tab !== tab || Number(payload.id) === Number(node.id))) return;
      if (payload.kind === "phrase" && tab !== "results") return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "move";
      row.classList.add("drop-hover");
    });
    row.addEventListener("dragleave", function () { row.classList.remove("drop-hover"); });
    row.addEventListener("drop", async function (event) {
      var payload = dragPayload(event);
      row.classList.remove("drop-hover");
      if (!payload) return;
      event.preventDefault();
      try {
        if (payload.kind === "group") {
          if (payload.tab !== tab || Number(payload.id) === Number(node.id)) return;
          await api("/api/workspace/groups/" + payload.id + "/move", {
            method: "POST", body: formData({ tab: tab, parent_id: node.id })
          });
          setStatus("Группа перемещена в «" + (node.name || "") + "»");
          await loadTree(tab);
        } else if (tab === "results") {
          await api("/api/workspace/phrases/" + payload.rowId + "/move", {
            method: "POST", body: formData({ group_id: node.id })
          });
          setStatus("Фраза перемещена в «" + (node.name || "") + "»");
          await loadTree("results");
        }
      } catch (err) {
        setStatus("Ошибка: " + err.message, true);
      }
    });
  }

  function dragPayload(event) {
    try {
      var raw = event.dataTransfer.getData("application/x-keyassort");
      return raw ? JSON.parse(raw) : null;
    } catch (err) {
      return null;
    }
  }

  /* --- context menus --------------------------------------------------- */

  function showMenu(x, y, items) {
    var menu = qs("[data-context]");
    menu.textContent = "";
    items.forEach(function (item) {
      if (item.sep) { menu.appendChild(el("span", "ka-menu-sep")); return; }
      var button = el("button", "", item.label);
      button.type = "button";
      button.disabled = !!item.disabled;
      button.addEventListener("click", function () {
        hideMenu();
        item.run();
      });
      menu.appendChild(button);
    });
    menu.hidden = false;
    var width = menu.offsetWidth || 220;
    var height = menu.offsetHeight || 140;
    menu.style.left = Math.min(x, window.innerWidth - width - 8) + "px";
    menu.style.top = Math.min(y, window.innerHeight - height - 8) + "px";
  }

  function hideMenu() { qs("[data-context]").hidden = true; }

  function showGroupMenu(x, y, tab, node) {
    var sentinel = Number(node.id) === -1;
    var items = [
      { label: "Новая подгруппа…", disabled: readonly || sentinel, run: function () { openNewGroup(tab, sentinel ? 0 : Number(node.id)); } },
      { label: "Переименовать…", disabled: readonly || sentinel, run: function () { openRename(tab, node); } },
      { label: "Удалить…", disabled: readonly || sentinel, run: function () { openDeleteGroup(tab, node); } },
      { sep: true },
      { label: "Развернуть всё", run: function () { expandAll(tab); } },
      { label: "Свернуть всё", run: function () { collapseAll(tab); } }
    ];
    if (tab === "results") {
      items.splice(3, 0, { label: "Добавить фразу…", disabled: readonly, run: function () { openAddPhrase(tab, Number(node.id)); } });
    }
    showMenu(x, y, items);
  }

  function showPhraseMenu(x, y, tab, phrase) {
    var items = [
      { label: "Копировать фразу", run: function () { copyText(phrase.text || ""); } }
    ];
    if (tab === "results") {
      items.push({ sep: true });
      items.push({
        label: "Удалить фразу…",
        disabled: readonly,
        run: function () { openDeletePhrase(tab, phrase); }
      });
    }
    showMenu(x, y, items);
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { setStatus("Скопировано: " + text); });
    } else {
      setStatus("Фраза: " + text);
    }
  }

  /* --- dialogs --------------------------------------------------------- */

  function openModal(name) {
    var overlay = qs('[data-modal="' + name + '"]');
    if (!overlay) return null;
    overlay.hidden = false;
    var focus = overlay.querySelector("input, select, button");
    if (focus) setTimeout(function () { focus.focus(); }, 0);
    return overlay;
  }

  function closeModal(overlay) {
    if (overlay) overlay.hidden = true;
    state.prompt = null;
  }

  function closeAllModals() {
    qsa(".ka-overlay").forEach(function (overlay) { overlay.hidden = true; });
    state.prompt = null;
  }

  function openPrompt(options) {
    var overlay = qs('[data-modal="prompt"]');
    qs("[data-prompt-title]", overlay).textContent = options.title || "Ввод";
    qs("[data-prompt-label]", overlay).firstChild.nodeValue = (options.label || "Название") + "\n";
    var input = qs("[data-prompt-input]", overlay);
    input.value = options.value || "";
    var hint = qs("[data-prompt-hint]", overlay);
    hint.textContent = options.hint || "";
    hint.style.color = "";
    state.prompt = options.onConfirm;
    openModal("prompt");
    input.focus();
    input.select();
  }

  function openNewGroup(tab, parentId) {
    openPrompt({
      title: "Новая группа",
      label: "Название группы",
      hint: parentId ? "Группа будет вложена в выбранную." : "Группа верхнего уровня.",
      onConfirm: async function (value) {
        var created = await api("/api/workspace/groups", {
          method: "POST",
          body: formData({ tab: tab, name: value, parent_id: parentId || 0 })
        });
        setStatus("Группа «" + value + "» создана");
        await loadTree(tab);
        if (parentId) expandPath(tab, parentId);
        renderTab(tab);
        return created;
      }
    });
  }

  function openRename(tab, node) {
    openPrompt({
      title: "Переименование",
      label: "Новое название",
      value: node.name || "",
      onConfirm: async function (value) {
        await api("/api/workspace/groups/" + node.id + "/rename", {
          method: "POST",
          body: formData({ tab: tab, name: value })
        });
        setStatus("Группа переименована в «" + value + "»");
        await loadTree(tab);
        return value;
      }
    });
  }

  function openDeleteGroup(tab, node) {
    state.deleteTarget = { kind: "group", tab: tab, node: node };
    qs("[data-delete-text]").textContent = "Удалить группу «" + (node.name || "") + "»?";
    var check = qs("[data-delete-recursive]");
    check.checked = false;
    check.parentElement.hidden = false;
    openModal("delete");
  }

  function openDeletePhrase(tab, phrase) {
    state.deleteTarget = { kind: "phrase", tab: tab, phrase: phrase };
    qs("[data-delete-text]").textContent = "Удалить фразу «" + (phrase.text || "") + "»?";
    qs("[data-delete-recursive]").parentElement.hidden = true;
    openModal("delete");
  }

  function openAddPhrase(tab, groupId) {
    openPrompt({
      title: "Новая фраза",
      label: "Ключевая фраза",
      hint: "Фраза будет добавлена в выбранную группу.",
      onConfirm: async function (value) {
        await api("/api/workspace/phrases", {
          method: "POST",
          body: formData({ group_id: groupId, text: value })
        });
        setStatus("Фраза добавлена: " + value);
        await loadTree(tab);
        expandPath(tab, groupId);
        renderTab(tab);
        loadPhrases(tab, Number(groupId), 0);
        return value;
      }
    });
  }

  function openClusterDialog() {
    var overlay = qs('[data-modal="cluster"]');
    var engine = qs('select[name="engine"]', overlay);
    if (engine) engine.value = state.engine;
    var mode = localStorage.getItem("ka.clusterMode") || "middle";
    var strength = localStorage.getItem("ka.clusterStrength") || "3";
    var topN = localStorage.getItem("ka.clusterTopN") || "10";
    qs('select[name="mode"]', overlay).value = mode;
    qs('input[name="strength"]', overlay).value = strength;
    qs('input[name="top_n"]', overlay).value = topN;
    openModal("cluster");
  }

  async function runCluster() {
    if (state.busy) return;
    var overlay = qs('[data-modal="cluster"]');
    var mode = qs('select[name="mode"]', overlay).value;
    var strength = qs('input[name="strength"]', overlay).value;
    var topN = qs('input[name="top_n"]', overlay).value;
    var engine = qs('select[name="engine"]', overlay).value;
    var button = qs('[data-confirm="cluster"]', overlay);
    state.busy = true;
    button.disabled = true;
    button.textContent = "Кластеризация…";
    setStatus("Кластеризация выполняется…");
    try {
      var result = await api("/api/workspace/cluster", {
        method: "POST",
        body: formData({ mode: mode, strength: strength, top_n: topN, engine: engine })
      });
      localStorage.setItem("ka.clusterMode", mode);
      localStorage.setItem("ka.clusterStrength", strength);
      localStorage.setItem("ka.clusterTopN", topN);
      overlay.hidden = true;
      setStatus("Готово: кластеров " + fmt(result.clusters || 0) + ", фраз " + fmt(result.phrases || 0));
      await loadTree("clusters");
    } catch (err) {
      setStatus("Ошибка кластеризации: " + err.message, true);
    } finally {
      state.busy = false;
      button.disabled = false;
      button.textContent = "Кластеризовать";
    }
  }

  async function runPrompt() {
    var overlay = qs('[data-modal="prompt"]');
    var input = qs("[data-prompt-input]", overlay);
    var hint = qs("[data-prompt-hint]", overlay);
    var value = input.value.trim();
    if (!value) {
      hint.textContent = "Введите значение.";
      hint.style.color = "#a5342a";
      input.focus();
      return;
    }
    if (!state.prompt) return;
    var button = qs('[data-confirm="prompt"]', overlay);
    button.disabled = true;
    try {
      await state.prompt(value);
      overlay.hidden = true;
      state.prompt = null;
    } catch (err) {
      hint.textContent = err.message;
      hint.style.color = "#a5342a";
    } finally {
      button.disabled = false;
    }
  }

  async function runDelete() {
    var target = state.deleteTarget;
    if (!target) return;
    var overlay = qs('[data-modal="delete"]');
    var button = qs('[data-confirm="delete"]', overlay);
    button.disabled = true;
    try {
      if (target.kind === "group") {
        var recursive = qs("[data-delete-recursive]").checked ? 1 : 0;
        await api("/api/workspace/groups/" + target.node.id + "/delete", {
          method: "POST", body: formData({ tab: target.tab, recursive: recursive })
        });
        setStatus("Группа удалена");
        clearSelection();
        await loadTree(target.tab);
      } else {
        await api("/api/workspace/phrases/" + target.phrase.row_id + "/delete", { method: "POST" });
        setStatus("Фраза удалена");
        clearSelection();
        await loadTree(target.tab);
      }
      overlay.hidden = true;
    } catch (err) {
      setStatus("Ошибка: " + err.message, true);
    } finally {
      button.disabled = false;
    }
  }

  /* --- toolbar actions ------------------------------------------------- */

  function updateButtons() {
    var selected = state.selected;
    var hasGroup = !!selected && selected.kind === "group" && Number(selected.id) !== -1;
    var hasPhrase = !!selected && selected.kind === "phrase";
    qsa('[data-action="rename"]').forEach(function (button) { button.disabled = readonly || !hasGroup; });
    qsa('[data-action="delete"]').forEach(function (button) {
      button.disabled = readonly || (!hasGroup && !(hasPhrase && selected.tab === "results"));
    });
    qsa('[data-action="add-phrase"]').forEach(function (button) {
      button.disabled = readonly || !(selected && selected.kind === "group" && selected.tab === "results");
    });
    qsa('[data-action="new-group"]').forEach(function (button) {
      if (readonly) { button.disabled = true; return; }
      var tab = button.dataset.tab;
      var group = selected && selected.kind === "group" && selected.tab === tab ? selected : null;
      button.disabled = !!(group && Number(group.id) === -1);
    });
  }

  function expandAll(tab) {
    var data = state.tabs[tab];
    // ponytail: expand the group hierarchy only; loading every leaf's phrases
    // would fire one request per group (1615 clusters in the sample project).
    (function walk(nodes) {
      nodes.forEach(function (node) {
        if (node.children && node.children.length) {
          data.expanded.add(Number(node.id));
          walk(node.children);
        }
      });
    })(data.nodes);
    renderTab(tab);
  }

  function collapseAll(tab) {
    state.tabs[tab].expanded.clear();
    renderTab(tab);
  }

  function applyFilter(tab) {
    var input = qs('[data-filter="' + tab + '"]');
    state.tabs[tab].filter = input ? input.value : "";
    renderTab(tab);
  }

  function setZoom(delta) {
    state.zoom = Math.max(70, Math.min(160, state.zoom + delta));
    localStorage.setItem("ka.zoom", String(state.zoom));
    applyZoom();
  }

  function applyZoom() {
    app.style.setProperty("--ka-row-size", (12 * state.zoom / 100).toFixed(1) + "px");
    qsa("[data-zoom-value]").forEach(function (item) { item.textContent = state.zoom + "%"; });
  }

  function setEngine(engine) {
    state.engine = engine;
    localStorage.setItem("ka.engine", engine);
    qsa(".ka-engine").forEach(function (button) {
      button.classList.toggle("active", button.dataset.engine === engine);
    });
    var select = qs('select[name="engine"]', qs('[data-modal="cluster"]'));
    if (select) select.value = engine;
  }

  /* --- splitter -------------------------------------------------------- */

  function initSplitter() {
    var splitter = qs(".ka-splitter");
    var workspace = qs(".ka-workspace");
    if (!splitter || !workspace) return;
    splitter.addEventListener("pointerdown", function (event) {
      event.preventDefault();
      var rect = workspace.getBoundingClientRect();
      function move(moveEvent) {
        var left = Math.max(280, Math.min(rect.width - 300, moveEvent.clientX - rect.left));
        workspace.style.gridTemplateColumns = left + "px 6px minmax(280px, 1fr)";
      }
      function up() {
        document.removeEventListener("pointermove", move);
        document.removeEventListener("pointerup", up);
      }
      document.addEventListener("pointermove", move);
      document.addEventListener("pointerup", up);
    });
  }

  /* --- events ---------------------------------------------------------- */

  function bindEvents() {
    qsa(".ka-menu-btn").forEach(function (button) {
      button.addEventListener("click", function (event) {
        event.stopPropagation();
        var menu = button.closest(".ka-menu");
        var open = menu.classList.contains("open");
        qsa(".ka-menu").forEach(function (item) { item.classList.remove("open"); });
        if (!open) menu.classList.add("open");
        button.setAttribute("aria-expanded", String(!open));
      });
    });

    qsa('[data-action="cluster"]').forEach(function (button) {
      button.addEventListener("click", openClusterDialog);
    });
    qsa('[data-action="refresh"]').forEach(function (button) {
      button.addEventListener("click", function () { reloadBothTabs(); setStatus("Обновлено."); });
    });
    qsa('[data-action="about"]').forEach(function (button) {
      button.addEventListener("click", function () { openModal("about"); });
    });
    qsa('[data-action="expand-all"]').forEach(function (button) {
      button.addEventListener("click", function () { expandAll(button.dataset.tab || currentTab()); });
    });
    qsa('[data-action="collapse-all"]').forEach(function (button) {
      button.addEventListener("click", function () { collapseAll(button.dataset.tab || currentTab()); });
    });
    qsa('[data-action="filter"]').forEach(function (button) {
      button.addEventListener("click", function () { applyFilter(button.dataset.tab); });
    });
    qsa('[data-action="new-group"]').forEach(function (button) {
      button.addEventListener("click", function () {
        var tab = button.dataset.tab;
        var selected = state.selected;
        var parent = selected && selected.kind === "group" && selected.tab === tab && Number(selected.id) > 0
          ? Number(selected.id) : 0;
        openNewGroup(tab, parent);
      });
    });
    qsa('[data-action="rename"]').forEach(function (button) {
      button.addEventListener("click", function () {
        var selected = state.selected;
        if (!selected || selected.kind !== "group") return;
        openRename(selected.tab, selected.payload);
      });
    });
    qsa('[data-action="delete"]').forEach(function (button) {
      button.addEventListener("click", function () {
        var selected = state.selected;
        if (!selected) return;
        if (selected.kind === "group") openDeleteGroup(selected.tab, selected.payload);
        else if (selected.tab === "results") openDeletePhrase(selected.tab, selected.payload);
      });
    });
    qsa('[data-action="add-phrase"]').forEach(function (button) {
      button.addEventListener("click", function () {
        var selected = state.selected;
        if (!selected || selected.kind !== "group") return;
        openAddPhrase(selected.tab, Number(selected.id));
      });
    });
    qsa('[data-action="show-results"]').forEach(function (button) {
      button.addEventListener("click", function () {
        qs('[data-pane="results"]').scrollIntoView({ behavior: "smooth", block: "nearest" });
        var input = qs('[data-filter="results"]');
        if (input) input.focus();
      });
    });

    qsa("[data-filter]").forEach(function (input) {
      var timer = null;
      input.addEventListener("input", function () {
        clearTimeout(timer);
        timer = setTimeout(function () { applyFilter(input.dataset.filter); }, 220);
      });
      input.addEventListener("keydown", function (event) {
        if (event.key === "Escape") { input.value = ""; applyFilter(input.dataset.filter); }
      });
    });

    qsa("[data-zoom]").forEach(function (button) {
      button.addEventListener("click", function () { setZoom(Number(button.dataset.zoom) * 10); });
    });
    qsa(".ka-engine").forEach(function (button) {
      button.addEventListener("click", function () { setEngine(button.dataset.engine); });
    });

    qsa("[data-close]").forEach(function (button) {
      button.addEventListener("click", function () { closeModal(button.closest(".ka-overlay")); });
    });
    qsa(".ka-overlay").forEach(function (overlay) {
      overlay.addEventListener("mousedown", function (event) {
        if (event.target === overlay) closeModal(overlay);
      });
    });
    qsa('[data-confirm="cluster"]').forEach(function (button) {
      button.addEventListener("click", runCluster);
    });
    qsa('[data-confirm="prompt"]').forEach(function (button) {
      button.addEventListener("click", runPrompt);
    });
    qsa('[data-confirm="delete"]').forEach(function (button) {
      button.addEventListener("click", runDelete);
    });
    var promptInput = qs("[data-prompt-input]");
    if (promptInput) {
      promptInput.addEventListener("keydown", function (event) {
        if (event.key === "Enter") { event.preventDefault(); runPrompt(); }
      });
    }

    document.addEventListener("click", function (event) {
      if (!event.target.closest(".ka-menu")) {
        qsa(".ka-menu").forEach(function (menu) { menu.classList.remove("open"); });
      }
      if (!event.target.closest("[data-context]")) hideMenu();
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        closeAllModals();
        hideMenu();
        qsa(".ka-menu").forEach(function (menu) { menu.classList.remove("open"); });
      }
      if (event.key === "F2" && state.selected && state.selected.kind === "group" && !readonly) {
        event.preventDefault();
        openRename(state.selected.tab, state.selected.payload);
      }
      if (event.key === "Delete" && state.selected && !readonly) {
        var target = event.target;
        if (target && (target.tagName === "INPUT" || target.tagName === "SELECT" || target.tagName === "TEXTAREA")) return;
        event.preventDefault();
        if (state.selected.kind === "group") openDeleteGroup(state.selected.tab, state.selected.payload);
        else if (state.selected.tab === "results") openDeletePhrase(state.selected.tab, state.selected.payload);
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "f") {
        event.preventDefault();
        var input = qs('[data-filter="' + currentTab() + '"]');
        if (input) input.focus();
      }
    });
    qsa(".ka-table").forEach(function (table) {
      table.addEventListener("click", function (event) {
        if (event.target === table) clearSelection();
      });
    });
  }

  /* --- init ------------------------------------------------------------ */

  function init() {
    qsa(".ka-table").forEach(function (table) {
      table.style.setProperty("--ka-row-size", "12px");
    });
    if (readonly) {
      qs("[data-readonly-pill]").hidden = false;
      qsa("button[data-action]").forEach(function (button) {
        if (MUTATING.indexOf(button.dataset.action) !== -1) button.disabled = true;
      });
    }
    setEngine(state.engine);
    applyZoom();
    bindEvents();
    initSplitter();
    updateButtons();
    loadTree("clusters");
    loadTree("results");
  }

  init();
})();
