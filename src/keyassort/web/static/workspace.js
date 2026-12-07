/* KeyAssort-like dual-pane workspace for keyassort-oss. Vanilla JS, offline.
 *
 * Core module: state, API, tree/phrase rendering, selection, drag and drop,
 * dialogs and the action dispatcher.  Workspace tools (tabs, columns, palette,
 * export list, flyouts, settings) live in workspace-tools.js and extend the
 * `window.KA` namespace defined here.
 */
(function () {
  "use strict";

  var app = document.querySelector("[data-workspace]");
  if (!app) return;

  var readonly = app.dataset.readonly === "true";
  var MUTATING = [
    "cluster", "new-group", "rename", "delete", "remove", "add-phrase",
    "visibility", "color", "move", "save-columns", "settings", "clear-urls",
    "collect", "replace", "export-list", "autocheck-run", "new-project",
    "open-project", "import-phrases", "undo", "redo"
  ];
  var PALETTE = [
    "#fde2e2", "#fcefd2", "#fbf7c9", "#ddf3d8",
    "#d6f0f0", "#dbe6fb", "#e8dcf7", "#f6dcec"
  ];
  var DEFAULT_SETTINGS = {
    tooltips: true,
    filterGroups: true,
    askCluster: true,
    relevantPage: "",
    sortLeft: "both",
    sortRight: "both",
    exportTop: 100,
    xmlriverUrl: "",
    xmlriverYandexUrl: "",
    xmlriverWordstatUrl: "",
    collectTop: 20,
    collectDomain: "www.google.com",
    collectRegion: "-1",
    collectDevice: "desktop",
    collectLanguage: "ru",
    collectYandexRegion: "-1",
    collectYandexDevice: "desktop",
    collectYandexTop: 20,
    collectWordstatRegion: "-1",
    collectWordstatDevice: "desktop",
    serpLength: 200,
    serpLanguage: "com",
    serpRetries: 2,
    serpDelay: 0,
    clusterStrength: 2,
    // Оракул: диалог кластеризации открывается на Soft, миграция снята.
    clusterMode: "soft",
    clusterTop: 20,
    clusterMigration: false,
    clusterSite: false,
    clusterExtendSemantic: false,
    clusterMarkers: false,
    excludeYandexServices: false,
    excludeMainPages: false,
    excludeNps: false,
    excludeSpectr: false,
    excludeNewResults: false,
    excludeListUrls: false,
    customUrls: "",
    autoCollect: false,
    autoCollectTime: "00:00",
    weekdays: []
  };

  function loadSettings() {
    try {
      return Object.assign({}, DEFAULT_SETTINGS, JSON.parse(localStorage.getItem("ka.settings") || "{}"));
    } catch (err) {
      return Object.assign({}, DEFAULT_SETTINGS);
    }
  }
  function loadPalette() {
    try {
      var stored = JSON.parse(localStorage.getItem("ka.palette") || "[]");
      if (Array.isArray(stored) && stored.length === PALETTE.length) return stored;
    } catch (err) { /* ignore */ }
    return PALETTE.slice();
  }

  function emptyData(tab) {
    return {
      nodes: [],
      stats: {},
      expanded: new Set(),
      phrases: new Map(),
      filter: "",
      op: "contains",
      words: 0,
      loading: false,
      error: "",
      tabId: null,
      tabs: [],
      index: 0,
      columns: [],
      widths: {},
      colFilters: {}
    };
  }

  var state = {
    engine: localStorage.getItem("ka.engine") === "yandex" ? "yandex" : "google",
    zoom: Number(localStorage.getItem("ka.zoom")) || 100,
    selected: null,
    multi: [],
    activePosition: "",
    advancedPosition: "",
    anchorKey: null,
    range: [],
    rangeKeys: [],
    clipboard: [],
    clipboardHidden: [],
    prompt: null,
    deleteTarget: null,
    moveTarget: null,
    busy: false,
    controllers: {},
    hidden: localStorage.getItem("ka.hidden") === "1",
    importKind: "text",
    importClear: false,
    exportList: [],
    palette: loadPalette(),
    settings: loadSettings(),
    tabs: { clusters: emptyData("clusters"), results: emptyData("results") }
  };
  try {
    state.exportList = JSON.parse(localStorage.getItem("ka.exportList") || "[]");
    if (!Array.isArray(state.exportList)) state.exportList = [];
  } catch (err) { state.exportList = []; }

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
  function fmtNumber(value) {
    if (value === null || value === undefined || value === "") return "";
    var num = Number(value);
    if (!isFinite(num)) return String(value);
    return num.toLocaleString("ru-RU", { maximumFractionDigits: 2 });
  }
  // frmTop оракула печатает счётчики и среднюю позицию целыми без разрядов.
  function fmtOracleInt(value) {
    if (value === null || value === undefined || value === "") return "";
    var num = Number(value);
    if (!isFinite(num)) return String(value);
    return String(Math.round(num));
  }
  function geoValue(value) {
    if (value === null || value === undefined || value === "") return "";
    var num = Number(value);
    if (!isFinite(num) || num === 255) return "";
    return fmt(num);
  }
  function formData(values) {
    var data = new FormData();
    Object.keys(values).forEach(function (key) { data.append(key, values[key]); });
    return data;
  }
  function writeToken() {
    var match = document.cookie.match(/(?:^|;\s*)ka_write_token=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }
  async function api(url, options) {
    var settings = Object.assign({ credentials: "same-origin" }, options || {});
    var method = String(settings.method || "GET").toUpperCase();
    if (method !== "GET" && method !== "HEAD") {
      var headers = new Headers(settings.headers || {});
      var token = writeToken();
      if (token) headers.set("X-KeyAssort-CSRF", token);
      settings.headers = headers;
    }
    var response = await fetch(url, settings);
    var payload = null;
    try { payload = await response.json(); } catch (err) { payload = null; }
    if (!response.ok) {
      throw new Error((payload && payload.error) || ("HTTP " + response.status));
    }
    return payload || {};
  }

  /* --- notifications and status --------------------------------------- */

  var notifications = [];
  var notices = [];
  var noticesAvailable = true;
  var dismissedNotices = {};

  // The vendor stores HTML in SettingsDB.Notice and renders it in a WebBrowser
  // control.  This small allow-list sanitizer keeps links/formatting but drops
  // scripts, frames, forms and event handlers before innerHTML.
  function sanitizeNoticeHtml(raw) {
    var template = document.createElement("template");
    template.innerHTML = String(raw || "");
    var blocked = ["SCRIPT", "STYLE", "IFRAME", "OBJECT", "EMBED", "FORM", "LINK", "META"];
    Array.prototype.slice.call(template.content.querySelectorAll("*")).forEach(function (node) {
      if (blocked.indexOf(node.tagName) !== -1) {
        node.remove();
        return;
      }
      Array.prototype.slice.call(node.attributes).forEach(function (attr) {
        var name = attr.name.toLowerCase();
        var value = String(attr.value || "").trim().toLowerCase();
        if (name.indexOf("on") === 0 ||
            ((name === "href" || name === "src") && value.indexOf("javascript:") === 0)) {
          node.removeAttribute(attr.name);
        }
      });
      if (node.tagName === "A") {
        node.setAttribute("target", "_blank");
        node.setAttribute("rel", "noopener noreferrer");
      }
    });
    return template.innerHTML;
  }

  function dismissNotice(item) {
    dismissedNotices[String(item.id)] = true;
    if (!item.viewed) {
      item.viewed = true;
      api("/api/workspace/notifications/" + encodeURIComponent(item.id) + "/viewed", {
        method: "POST",
        body: formData({})
      }).catch(function (err) {
        setStatus("Ошибка уведомления: " + err.message, true);
      });
    }
    renderNotifications();
  }

  function renderNotifications() {
    var list = qs("[data-notifications-list]");
    if (!list) return;
    list.textContent = "";
    var visible = notices.filter(function (item) {
      return !dismissedNotices[String(item.id)];
    });
    visible.slice(0, 30).forEach(function (item) {
      var card = el("div", "ka-notification notice" +
        (!item.viewed ? " unread" : "") + (!item.active ? " expired" : ""));
      var head = el("div", "ka-notice-head");
      head.appendChild(el("span", "ka-notice-date", item.start || "Без даты"));
      var close = el("button", "ka-icon-btn ka-notice-close", "×");
      close.type = "button";
      close.title = "Прочитано";
      close.addEventListener("click", function (event) {
        event.stopPropagation();
        dismissNotice(item);
      });
      head.appendChild(close);
      card.appendChild(head);
      var body = el("div", "ka-notice-body");
      body.innerHTML = sanitizeNoticeHtml(item.html);
      card.appendChild(body);
      list.appendChild(card);
    });
    notifications.slice(0, 30).forEach(function (item) {
      var card = el("div", "ka-notification" + (item.kind === "error" ? " error" : ""));
      card.appendChild(el("span", "", item.message));
      card.appendChild(el("span", "ka-notification-time", item.time));
      list.appendChild(card);
    });
    if (!visible.length && !notifications.length) {
      list.appendChild(el("div", "ka-hint", noticesAvailable
        ? "Пока пусто."
        : "Глобальная SettingsDB KeyAssort не найдена — архив уведомлений недоступен."));
    }
  }

  async function loadNotices() {
    try {
      var payload = await api("/api/workspace/notifications");
      noticesAvailable = payload.available !== false;
      notices = (payload.notices || []).slice();
      notices.sort(function (left, right) {
        if (!!left.viewed !== !!right.viewed) return left.viewed ? 1 : -1;
        if (!!left.active !== !!right.active) return left.active ? -1 : 1;
        return String(right.start).localeCompare(String(left.start));
      });
    } catch (err) {
      notices = [];
      noticesAvailable = false;
    }
    renderNotifications();
  }

  function notify(message, kind) {
    notifications.unshift({
      message: String(message),
      kind: kind === "error" ? "error" : "info",
      time: new Date().toLocaleTimeString("ru-RU")
    });
    renderNotifications();
  }

  function setStatus(text, isError) {
    var status = qs("[data-global-status]");
    var ready = qs("[data-ready]");
    if (status) status.textContent = text;
    if (ready) {
      ready.textContent = text;
      ready.classList.toggle("ka-ready", !isError);
    }
    if (isError) notify(text, "error");
  }
  window.addEventListener("error", function (event) {
    setStatus("Ошибка интерфейса: " + (event.message || "неизвестно"), true);
  });
  window.addEventListener("unhandledrejection", function (event) {
    var reason = event.reason && event.reason.message ? event.reason.message : String(event.reason);
    setStatus("Ошибка интерфейса: " + reason, true);
  });

  /* --- tree helpers ---------------------------------------------------- */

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
  function currentData() { return state.tabs[currentTab()]; }

  /* --- columns --------------------------------------------------------- */

  function widthFor(key) {
    if (/^HIST_/.test(key)) return "96px";
    switch (key) {
      case "select": return "26px";
      case "CountItems": return "62px";
      case "P_N1": case "P_N2": return "82px";
      case "P_S1": return "78px";
      case "P_N3": return "82px";
      case "P_N4": return "70px";
      case "P_S2": return "70px";
      case "P_S3": return "60px";
      case "P_S4": return "80px";
      case "GeoMatchesYandex": case "GeoMatchesGoogle": return "58px";
      case "CntMainPage": return "84px";
      case "RelevantPage": case "Comment": return "150px";
      default: return "72px";
    }
  }
  function isNumericColumn(key) {
    if (/^HIST_/.test(key)) return true;
    // Data-type override из диалога параметров сильнее дефолтного списка.
    var override = null;
    ["clusters", "results"].some(function (tab) {
      var found = (state.tabs[tab].columns || []).filter(function (column) {
        return column.key === key && column.param_type;
      })[0];
      if (found) {
        override = found.param_type;
        return true;
      }
      return false;
    });
    if (override) return override === "числовое";
    return ["CountItems", "P_N1", "P_N2", "P_N3", "P_N4", "GeoMatchesYandex",
      "GeoMatchesGoogle", "CntMainPage", "strength"].indexOf(key) !== -1;
  }
  function columnLayout(tab) {
    var data = state.tabs[tab];
    var keys = [];
    if (tab === "clusters") keys.push({ key: "strength", label: "Сила" });
    keys.push({ key: "select", label: "" });
    keys.push({ key: "name", label: tab === "clusters" ? "Кластер/Фраза" : "Группа/Фраза" });
    var visible = (data.columns || []).filter(function (col) { return col.visible; })
      .sort(function (a, b) { return a.position - b.position; });
    visible.forEach(function (col) {
      // Живой оракул: Σ и воронка есть на метрических столбцах ОБЕИХ
      // панелей (проверено на скриншоте главного окна 3.2.5).
      // Заголовок профиля позиций — короткий `G(Moscow)`/`Y(Москва)`;
      // полная подпись остаётся в менеджере столбцов и меню режима.
      var label = col.label;
      if (col.position_column && KA.positionShortLabel) {
        label = KA.positionShortLabel(col);
      }
      keys.push({
        key: col.key,
        label: label,
        full_label: col.label,
        parsing_type: col.parsing_type,
        region_id: col.region_id,
        aggregate: !!col.aggregate,
        filterable: !!col.filterable,
        operation: col.operation || "",
        target_url: col.target_url || "",
        history: !!col.history,
        date: col.date || "",
        profile_key: col.profile_key || "",
        position_column: !!col.position_column
      });
    });
    var widths = data.widths || {};
    keys.forEach(function (item) {
      // Дефолт «имени» — вендорский WidthLeft/Right_Phrase (302/320), не 1fr:
      // гибкая колонка считалась от ширины контейнера и шапка уезжала.
      item.width = widths[item.key] ||
        (item.key === "name" ? (tab === "clusters" ? "302px" : "320px") : widthFor(item.key));
    });
    return { keys: keys, template: keys.map(function (item) { return item.width; }).join(" ") };
  }

  function isColumnMovable(key) {
    // Служебные ячейки (галочка, имя/дерево, «Сила») остаются на месте.
    if (/^HIST_/.test(key)) return false;
    return key !== "select" && key !== "name" && key !== "strength";
  }

  var columnDrag = null;

  // Перетаскивание заголовков: как в оракуле, порядок столбцов вкладки
  // хранится в ColumnsSettingsByTabs.Position и переживает перезапуск.
  function moveColumn(tab, fromKey, toKey, after) {
    var data = state.tabs[tab];
    if (!data || !data.columns) return;
    var visible = data.columns
      .filter(function (col) { return col.visible; })
      .sort(function (a, b) { return a.position - b.position; });
    var keys = visible.map(function (col) { return col.key; });
    var fromIndex = keys.indexOf(fromKey);
    if (fromIndex === -1) return;
    var toIndex = keys.indexOf(toKey);
    if (toIndex === fromIndex + 1) after = true;
    else if (toIndex === fromIndex - 1) after = false;
    keys.splice(fromIndex, 1);
    var targetIndex = keys.indexOf(toKey);
    if (targetIndex === -1) return;
    keys.splice(after ? targetIndex + 1 : targetIndex, 0, fromKey);
    // Позиции: сначала видимые в новом порядке, затем скрытые как были.
    var byKey = {};
    data.columns.forEach(function (col) { byKey[col.key] = col; });
    keys.forEach(function (key, index) {
      if (byKey[key]) byKey[key].position = index;
    });
    var hidden = data.columns
      .filter(function (col) { return !col.visible; })
      .sort(function (a, b) { return a.position - b.position; });
    hidden.forEach(function (col, index) { col.position = keys.length + index; });
    renderHead(tab);
    renderTab(tab);
    if (readonly) return;
    var tabId = data.tabId;
    api("/api/workspace/column-order", {
      method: "POST",
      body: formData({ tab: tab, tab_id: tabId || "", order: keys.join(",") })
    }).catch(function (err) {
      setStatus("Ошибка сохранения порядка столбцов: " + err.message, true);
    });
  }

  function renderHead(tab) {
    var head = qs('[data-grid-head="' + tab + '"]');
    if (!head) return;
    var layout = columnLayout(tab);
    head.style.gridTemplateColumns = layout.template;
    head.textContent = "";
    layout.keys.forEach(function (col) {
      var span = el("span", col.key === "name" ? "ka-col-name" : (isNumericColumn(col.key) ? "ka-col-num" : ""));
      span.dataset.colKey = col.key;
      // Оракул: заголовок параметрического столбца тащат влево/вправо.
      // Служебные (галочка/имя/сила) и вкладки только для чтения — нет.
      if (!readonly && isColumnMovable(col.key)) {
        span.draggable = true;
        span.classList.add("ka-col-draggable");
        span.title = "Перетащите, чтобы изменить порядок столбцов";
        span.addEventListener("dragstart", function (event) {
          // Кнопки Σ/воронки и ручка ширины перенос не начинают.
          if (event.target.closest(".ka-col-btn, .ka-col-resize")) {
            event.preventDefault();
            return;
          }
          columnDrag = { tab: tab, key: col.key };
          if (event.dataTransfer) {
            event.dataTransfer.effectAllowed = "move";
            event.dataTransfer.setData("text/plain", col.key);
          }
          span.classList.add("ka-col-dragging");
        });
        span.addEventListener("dragend", function () {
          columnDrag = null;
          qsa('[data-grid-head="' + tab + '"] span').forEach(function (cell) {
            cell.classList.remove("ka-col-dragging", "ka-col-drop-before", "ka-col-drop-after");
          });
        });
        span.addEventListener("dragover", function (event) {
          if (!columnDrag || columnDrag.tab !== tab || columnDrag.key === col.key) return;
          event.preventDefault();
          if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
          var rect = span.getBoundingClientRect();
          var after = event.clientX > rect.left + rect.width / 2;
          qsa('[data-grid-head="' + tab + '"] span').forEach(function (cell) {
            cell.classList.remove("ka-col-drop-before", "ka-col-drop-after");
          });
          span.classList.add(after ? "ka-col-drop-after" : "ka-col-drop-before");
        });
        span.addEventListener("dragleave", function () {
          span.classList.remove("ka-col-drop-before", "ka-col-drop-after");
        });
        span.addEventListener("drop", function (event) {
          if (!columnDrag || columnDrag.tab !== tab || columnDrag.key === col.key) return;
          event.preventDefault();
          var rect = span.getBoundingClientRect();
          var after = event.clientX > rect.left + rect.width / 2;
          var from = columnDrag.key;
          columnDrag = null;
          qsa('[data-grid-head="' + tab + '"] span').forEach(function (cell) {
            cell.classList.remove("ka-col-dragging", "ka-col-drop-before", "ka-col-drop-after");
          });
          moveColumn(tab, from, col.key, after);
        });
      }
      if (col.aggregate || col.filterable) {
        if (col.aggregate) {
          var sigma = el("button", "ka-col-btn" + (col.operation ? " active" : ""), "Σ");
          sigma.type = "button";
          sigma.title = "Групповая операция";
          sigma.dataset.colKey = col.key;
          sigma.dataset.colOp = "sigma";
          sigma.addEventListener("click", function (event) {
            event.stopPropagation();
            openColumnOperation(tab, col.key, sigma);
          });
          span.appendChild(sigma);
        }
        if (col.filterable) {
          var funnel = el("button", "ka-col-btn" + (state.tabs[tab].colFilters[col.key] ? " active" : ""), "▽");
          funnel.type = "button";
          funnel.title = "Фильтр по столбцу";
          funnel.dataset.colKey = col.key;
          funnel.dataset.colOp = "filter";
          funnel.addEventListener("click", function (event) {
            event.stopPropagation();
            openColumnFilter(tab, col.key, funnel);
          });
          span.appendChild(funnel);
        }
        span.appendChild(document.createTextNode(col.label));
      } else {
        span.textContent = col.label;
      }
      var resize = el("span", "ka-col-resize");
      resize.title = "Изменить ширину столбца";
      resize.addEventListener("pointerdown", function (event) {
        startColumnResize(event, tab, col.key, span);
      });
      span.appendChild(resize);
      head.appendChild(span);
    });
  }
  function applyWidths(tab) {
    var template = columnLayout(tab).template;
    var head = qs('[data-grid-head="' + tab + '"]');
    if (head) head.style.gridTemplateColumns = template;
    qsa('[data-table="' + tab + '"] .ka-row').forEach(function (row) {
      row.style.gridTemplateColumns = template;
    });
  }

  // Widths live in the project like the vendor: WidthLeft_*/WidthRight_* in
  // Properties.  The drag is session-local until pointerup, then one POST
  // stores the value; read-only projects only get the local resize.
  function startColumnResize(event, tab, key, cell) {
    event.preventDefault();
    event.stopPropagation();
    var startX = event.clientX;
    var startWidth = Math.round(cell.getBoundingClientRect().width) || 80;
    document.body.classList.add("ka-resizing");
    function move(moveEvent) {
      var width = Math.max(40, Math.min(1200, Math.round(
        startWidth + moveEvent.clientX - startX
      )));
      state.tabs[tab].widths[key] = width + "px";
      applyWidths(tab);
    }
    function finish() {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", finish);
      document.body.classList.remove("ka-resizing");
      if (readonly) return;
      var width = parseInt(state.tabs[tab].widths[key], 10) || startWidth;
      api("/api/workspace/column-width", {
        method: "POST",
        body: formData({ tab: tab, key: key, width: width })
      }).catch(function (err) {
        setStatus("Ошибка сохранения ширины: " + err.message, true);
      });
    }
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", finish);
  }

  async function loadColumns(tab) {
    var data = state.tabs[tab];
    try {
      var payload = await api(
        "/api/workspace/columns?tab=" + encodeURIComponent(tab) +
        (data.tabId ? "&tab_id=" + encodeURIComponent(data.tabId) : "")
      );
      data.allColumns = payload.columns || [];
      data.columns = data.allColumns;
      data.widths = {};
      Object.keys(payload.widths || {}).forEach(function (key) {
        data.widths[key] = String(payload.widths[key]) + "px";
      });
      if (payload.tab_id) data.tabId = payload.tab_id;
    } catch (err) {
      data.allColumns = [];
      data.columns = [];
      data.widths = {};
    }
    if (tab === "results") applyAdvancedPositionMode(tab);
    renderHead(tab);
  }

  function applyAdvancedPositionMode(tab) {
    var data = state.tabs[tab];
    var profile = (data.allColumns || []).filter(function (column) {
      return column.position_column && column.key === state.advancedPosition;
    })[0];
    if (!state.advancedPosition || !profile) {
      state.advancedPosition = "";
      renderAdvancedPositionMenu();
      return;
    }
    var dates = data.positionDates || [];
    data.columns = dates.map(function (date, index) {
      var parts = String(date).split("-");
      // Оракул 3.2.5: даты расширенного режима — `01.09.2022`, точки.
      var label = parts.length === 3 ? parts[2] + "." + parts[1] + "." + parts[0] : date;
      return {
        key: "HIST_" + date,
        label: label,
        visible: true,
        position: index,
        aggregate: false,
        filterable: false,
        history: true,
        date: date,
        profile_key: profile.key,
        target_url: profile.target_url || ""
      };
    });
    data.widths = {};
    state.activePosition = profile.key;
    renderAdvancedPositionMenu();
  }

  function renderAdvancedPositionMenu() {
    var host = qs("[data-advanced-positions]");
    if (!host) return;
    host.textContent = "";
    var all = el("button", "", (state.advancedPosition ? "" : "✓ ") + "Все");
    all.type = "button";
    all.setAttribute("role", "menuitem");
    all.dataset.positionMode = "all";
    all.addEventListener("click", function () { setAdvancedPosition(""); });
    host.appendChild(all);
    var columns = (state.tabs.results.allColumns || []).filter(function (column) {
      return column.position_column;
    });
    columns.forEach(function (column) {
      var button = el("button", "", (state.advancedPosition === column.key ? "✓ " : "") + column.label);
      button.type = "button";
      button.setAttribute("role", "menuitem");
      button.dataset.positionMode = column.key;
      button.title = column.label;
      button.addEventListener("click", function () { setAdvancedPosition(column.key); });
      host.appendChild(button);
    });
  }

  function setAdvancedPosition(key) {
    state.advancedPosition = key || "";
    state.activePosition = state.advancedPosition || state.activePosition;
    // Loaded phrase buckets belong to the previous column mode.
    state.tabs.results.phrases = new Map();
    qsa(".ka-menu").forEach(function (menu) { menu.classList.remove("open"); });
    loadTree("results", { keepSelection: true });
  }
  /* --- per-column Σ / funnel popups ------------------------------------ */

  var columnPopup = null;

  function closeColumnPopup() {
    if (columnPopup) { columnPopup.remove(); columnPopup = null; }
  }

  function columnMeta(tab, key) {
    var columns = state.tabs[tab].columns || [];
    for (var i = 0; i < columns.length; i += 1) {
      if (columns[i].key === key) return columns[i];
    }
    var all = state.tabs[tab].allColumns || [];
    for (var j = 0; j < all.length; j += 1) {
      if (all[j].key === key) return all[j];
    }
    return null;
  }

  function openColumnPopup(anchor, build) {
    closeColumnPopup();
    var box = el("div", "ka-context ka-colop");
    build(box);
    document.body.appendChild(box);
    var rect = anchor.getBoundingClientRect();
    var width = box.offsetWidth || 210;
    box.style.left = Math.min(rect.left, window.innerWidth - width - 8) + "px";
    box.style.top = (rect.bottom + 2) + "px";
    columnPopup = box;
    return box;
  }

  // The reference dialog (frmColumnGroupOperations) offers four mutually
  // exclusive operations and OK/Cancel; "" means "no aggregate".
  function openColumnOperation(tab, key, anchor) {
    var meta = columnMeta(tab, key);
    if (!meta) return;
    openColumnPopup(anchor, function (box) {
      box.appendChild(el("div", "ka-colop-title", meta.label));
      var inputs = [];
      [["sum", "Сумма"], ["avg", "Среднее"], ["min", "Минимум"], ["max", "Максимум"]]
        .forEach(function (pair) {
          var label = el("label", "ka-colop-row");
          var input = document.createElement("input");
          input.type = "checkbox";
          input.value = pair[0];
          input.checked = meta.operation === pair[0];
          input.addEventListener("change", function () {
            if (!input.checked) return;
            inputs.forEach(function (other) { if (other !== input) other.checked = false; });
          });
          label.appendChild(input);
          label.appendChild(document.createTextNode(pair[1]));
          box.appendChild(label);
          inputs.push(input);
        });
      var actions = el("div", "ka-colop-actions");
      var ok = el("button", "ka-btn ka-btn-primary", "OK");
      ok.type = "button";
      var cancel = el("button", "ka-btn", "Cancel");
      cancel.type = "button";
      cancel.addEventListener("click", closeColumnPopup);
      ok.addEventListener("click", async function () {
        var chosen = inputs.filter(function (input) { return input.checked; })[0];
        var operation = chosen ? chosen.value : "";
        try {
          await api("/api/workspace/column-operation", {
            method: "POST",
            body: formData({ key: key, operation: operation })
          });
          meta.operation = operation;
          closeColumnPopup();
          renderHead(tab);
          await loadTree(tab, { keepSelection: true });
          setStatus("Операция столбца «" + meta.label + "»: " +
            (chosen ? chosen.nextSibling.textContent : "нет"));
        } catch (err) {
          setStatus("Ошибка: " + err.message, true);
        }
      });
      actions.appendChild(ok);
      actions.appendChild(cancel);
      box.appendChild(actions);
    });
  }

  // The funnel dialog of the reference was not fully driven during the
  // oracle session; this is a practical operator+value filter kept in session
  // state (not persisted).
  function openColumnFilter(tab, key, anchor) {
    var meta = columnMeta(tab, key);
    if (!meta) return;
    var current = state.tabs[tab].colFilters[key] || { op: "contains", value: "" };
    openColumnPopup(anchor, function (box) {
      box.appendChild(el("div", "ka-colop-title", meta.label));
      var select = document.createElement("select");
      select.className = "ka-colop-select";
      [["contains", "содержит"], ["equals", "равно"], ["gt", "больше"],
        ["gte", "больше или равно"], ["lt", "меньше"], ["lte", "меньше или равно"]]
        .forEach(function (pair) {
          var option = document.createElement("option");
          option.value = pair[0];
          option.textContent = pair[1];
          select.appendChild(option);
        });
      select.value = current.op || "contains";
      var input = document.createElement("input");
      input.className = "ka-colop-input";
      input.type = "text";
      input.placeholder = "Значение";
      input.value = current.value || "";
      box.appendChild(select);
      box.appendChild(input);
      var actions = el("div", "ka-colop-actions");
      var ok = el("button", "ka-btn ka-btn-primary", "OK");
      ok.type = "button";
      var reset = el("button", "ka-btn", "Сброс");
      reset.type = "button";
      reset.addEventListener("click", function () {
        delete state.tabs[tab].colFilters[key];
        closeColumnPopup();
        saveFilterState(tab);
        renderHead(tab);
        renderTab(tab);
      });
      ok.addEventListener("click", function () {
        if (input.value.trim()) {
          state.tabs[tab].colFilters[key] = { op: select.value, value: input.value.trim() };
        } else {
          delete state.tabs[tab].colFilters[key];
        }
        closeColumnPopup();
        saveFilterState(tab);
        renderHead(tab);
        renderTab(tab);
        setStatus(input.value.trim()
          ? "Фильтр столбца «" + meta.label + "» применён"
          : "Фильтр столбца «" + meta.label + "» снят");
      });
      actions.appendChild(ok);
      actions.appendChild(reset);
      box.appendChild(actions);
    });
  }

  function paletteColor(index) {
    var num = Number(index);
    if (!isFinite(num) || num < 1 || num > state.palette.length) return "";
    return state.palette[num - 1];
  }
  function applyRowColor(row, index) {
    var color = paletteColor(index);
    if (color) row.style.backgroundColor = color;
  }
  function cellText(tab, kind, row, key) {
    if (kind === "group") {
      switch (key) {
        case "strength": return row.strength ? fmt(row.strength) : "";
        case "CountItems": {
          // Oracle: a group with nested groups shows «nested groups/phrases»
          // (e.g. 214/6930); a leaf group shows only its phrase count.
          var nested = Number(row.child_count || 0);
          return nested
            ? fmt(nested) + "/" + fmt(row.total || 0)
            : fmt(row.total || row.count || 0);
        }
        case "P_N1": case "P_N2": case "P_N3": case "P_N4": {
          // Group cells show the Σ-dialog aggregate only; the reference leaves
          // them empty until an operation is chosen.
          var agg = (row.agg || {})[key];
          return agg === undefined || agg === null ? "" : fmtNumber(agg);
        }
        case "P_S3": return row.language || "";
        case "P_S4": return row.vertical || "";
        default: return "";
      }
    }
    switch (key) {
      case "P_N1": return fmtVolume(row.volume);
      case "P_N2": return fmtVolume(row.p_n2);
      case "P_S1": return row.competition || "";
      case "P_N3": return fmtNumber(row.p_n3);
      case "P_N4": return fmtNumber(row.p_n4);
      case "P_S2": return row.market || "";
      case "P_S3": return row.language || "";
      case "P_S4": return row.vertical || "";
      case "P_S5": return row.url || "";
      case "GeoMatchesYandex": return geoValue(row.geo_y);
      case "GeoMatchesGoogle": return geoValue(row.geo_g);
      case "CntMainPage": return fmtNumber(row.cnt_main_page);
      case "RelevantPage": return row.relevant_page || "";
      case "Comment": return row.comment || "";
      default: return "";
    }
  }

  function normalizedUrl(value) {
    return String(value || "").trim().toLowerCase()
      .replace(/^https?:\/\//, "").replace(/^www\./, "").replace(/\/+$/, "");
  }
  function positionCell(phrase, col) {
    var cell = el("span", "ka-pos-cell");
    cell.title = col.label || col.key;
    cell.dataset.posColumn = col.key;
    cell.dataset.phraseId = String(phrase.phrase_id || "");
    var data = (phrase.positions || {})[col.key];
    if (!data) return cell;
    var value = Number(data.value) || 0;
    var previous = data.previous;
    if (value > 0) cell.appendChild(document.createTextNode(String(value)));
    else cell.appendChild(el("span", "ka-pos-missing", "-"));
    var up = false;
    var delta = 0;
    var showArrow = false;
    if (previous !== null && previous !== undefined) {
      var prev = Number(previous) || 0;
      if (value > 0 && prev === 0) {
        up = true;
        showArrow = true;
      } else if (value === 0 && prev > 0) {
        showArrow = true;
      } else if (value > 0 && prev > 0) {
        delta = Math.abs(prev - value);
        if (delta !== 0) {
          up = value < prev;
          showArrow = true;
        }
      }
      if (showArrow) {
        var arrow = el("span", "ka-pos-arrow " + (up ? "up" : "down"),
          (up ? "↑" : "↓") + (delta ? " " + delta : ""));
        cell.appendChild(arrow);
      }
    }
    var target = phrase.target_url || phrase.url || col.target_url;
    if (data.url && target && normalizedUrl(data.url) !== normalizedUrl(target)) {
      cell.classList.add("ka-pos-mismatch");
    }
    return cell;
  }

  function historyPositionCell(phrase, col) {
    var cell = el("span", "ka-pos-cell");
    var history = phrase.history || [];
    var index = -1;
    for (var i = 0; i < history.length; i += 1) {
      if (history[i].date === col.date) { index = i; break; }
    }
    cell.dataset.posColumn = col.profile_key || "";
    cell.dataset.phraseId = String(phrase.phrase_id || "");
    cell.title = (col.profile_key || "") + " · " + col.date;
    if (index < 0) return cell;
    var item = history[index];
    var value = Number(item.value) || 0;
    if (value > 0) cell.appendChild(document.createTextNode(String(value)));
    else cell.appendChild(el("span", "ka-pos-missing", "-"));
    if (index > 0) {
      var previous = Number(history[index - 1].value) || 0;
      var up = false;
      var delta = 0;
      var show = false;
      if (value > 0 && previous === 0) {
        up = true;
        show = true;
      } else if (value === 0 && previous > 0) {
        show = true;
      } else if (value > 0 && previous > 0) {
        delta = Math.abs(previous - value);
        if (delta !== 0) {
          up = value < previous;
          show = true;
        }
      }
      if (show) {
        cell.appendChild(el("span", "ka-pos-arrow " + (up ? "up" : "down"),
          (up ? "↑" : "↓") + (delta ? " " + delta : "")));
      }
    }
    var target = phrase.target_url || phrase.url || col.target_url;
    if (item.url && target && normalizedUrl(item.url) !== normalizedUrl(target)) {
      cell.classList.add("ka-pos-mismatch");
    }
    return cell;
  }

  function renderPositionHistoryTable(history) {
    var host = qs("[data-position-history-table]");
    if (!host) return;
    host.textContent = "";
    if (!history.length) {
      host.appendChild(el("p", "ka-hint", "Измерений пока нет."));
      return;
    }
    var table = document.createElement("table");
    var head = document.createElement("tr");
    ["Дата", "Позиция", "Найденный URL"].forEach(function (label) {
      head.appendChild(el("th", "", label));
    });
    table.appendChild(head);
    history.forEach(function (item) {
      var row = document.createElement("tr");
      row.appendChild(el("td", "", item.date || "—"));
      row.appendChild(el("td", "num", item.value > 0 ? String(item.value) : "-"));
      row.appendChild(el("td", "", item.url || ""));
      table.appendChild(row);
    });
    host.appendChild(table);
  }

  function renderPositionHistoryChart(history) {
    var host = qs("[data-position-history-chart]");
    if (!host) return;
    host.textContent = "";
    if (!history.length) return;
    var ns = "http://www.w3.org/2000/svg";
    var width = 680;
    var height = 190;
    var pad = 30;
    var svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 " + width + " " + height);
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", "График истории позиций");
    var maxRank = 1;
    history.forEach(function (item) {
      if (item.value > maxRank) maxRank = item.value;
    });
    var step = history.length > 1 ? (width - pad * 2) / (history.length - 1) : 0;
    function point(item, index) {
      var x = pad + step * index;
      var y = pad + (height - pad * 2) * (item.value - 1) / Math.max(1, maxRank - 1);
      return { x: x, y: y };
    }
    var axis = document.createElementNS(ns, "path");
    axis.setAttribute("d", "M" + pad + " " + pad + "V" + (height - pad) +
      "H" + (width - pad));
    axis.setAttribute("fill", "none");
    axis.setAttribute("stroke", "#d2d2d2");
    svg.appendChild(axis);
    var segment = [];
    function flush() {
      if (segment.length < 2) {
        segment = [];
        return;
      }
      var line = document.createElementNS(ns, "polyline");
      line.setAttribute("points", segment.map(function (item) {
        return item.x + "," + item.y;
      }).join(" "));
      line.setAttribute("fill", "none");
      line.setAttribute("stroke", "#1a8a3c");
      line.setAttribute("stroke-width", "2");
      svg.appendChild(line);
      segment = [];
    }
    history.forEach(function (item, index) {
      if (item.value <= 0) {
        flush();
        return;
      }
      var coord = point(item, index);
      segment.push(coord);
      var dot = document.createElementNS(ns, "circle");
      dot.setAttribute("cx", String(coord.x));
      dot.setAttribute("cy", String(coord.y));
      dot.setAttribute("r", "3");
      dot.setAttribute("fill", "#1a8a3c");
      var title = document.createElementNS(ns, "title");
      title.textContent = item.date + ": " + item.value + (item.url ? " — " + item.url : "");
      dot.appendChild(title);
      svg.appendChild(dot);
    });
    flush();
    host.appendChild(svg);
  }

  async function openPositionHistory(phraseId, columnKey) {
    // Профиль может быть не виден в текущей раскладке правой панели;
    // история всё равно читается по сохранённому NameIn.
    var meta = columnMeta("results", columnKey) || { label: columnKey };
    var overlay = qs('[data-modal="position-history"]');
    if (!overlay) return;
    qs("[data-position-history-profile]", overlay).textContent = meta.label || columnKey;
    qs("[data-position-history-table]", overlay).textContent = "";
    qs("[data-position-history-chart]", overlay).textContent = "";
    openModal("position-history");
    try {
      var payload = await api(
        "/api/workspace/positions/history?phrase_id=" + encodeURIComponent(phraseId) +
        "&column=" + encodeURIComponent(columnKey)
      );
      renderPositionHistoryTable(payload.history || []);
      renderPositionHistoryChart(payload.history || []);
    } catch (err) {
      var host = qs("[data-position-history-table]", overlay);
      host.textContent = "Ошибка: " + err.message;
    }
  }

  /* --- statistics and bottom bar -------------------------------------- */

  function counterPair(stats) {
    // Левая панель = фразы проекта (листья ResTable): эталон 12 246 из
    // 12 246. Числитель и знаменатель из одного набора, X не больше Y.
    var pair = stats.project_phrases
      ? { collected: stats.project_collected, phrases: stats.project_phrases }
      : { collected: stats.collected, phrases: stats.phrases };
    var phrases = Math.max(0, Number(pair.phrases) || 0);
    var collected = Math.min(Math.max(0, Number(pair.collected) || 0), phrases);
    return { collected: collected, phrases: phrases };
  }

  function updateStats(tab) {
    var data = state.tabs[tab];
    var stats = data.stats || {};
    var status = qs('[data-status="' + tab + '"]');
    var collected = qs('[data-collected="' + tab + '"]');
    var progress = qs('[data-progress="' + tab + '"]');
    var pair = counterPair(stats);
    if (status) {
      status.textContent = "Фраз/групп: " + fmt(stats.phrases || 0) + "/" + fmt(stats.groups || 0);
    }
    if (collected) {
      // Оракул 3.1/3.2: «Собрано данных по Yandex: 0 из 15» — движок в подписи.
      collected.textContent = "Собрано данных по " + engineLabel(state.engine) +
        ": " + fmt(pair.collected) + " из " + fmt(pair.phrases);
    }
    if (progress) {
      var percent = pair.phrases ? Math.round(pair.collected * 100 / pair.phrases) : 0;
      progress.textContent = percent + "%";
    }
  }
  var positionStatsToken = 0;

  function positionColumns() {
    return (state.tabs.results.allColumns || state.tabs.results.columns || [])
      .filter(function (column) { return column.position_column; });
  }

  function activePositionColumn() {
    var columns = positionColumns();
    if (!columns.length) return null;
    var active = columns.filter(function (column) {
      return column.key === state.activePosition;
    })[0];
    if (!active) active = columns.filter(function (column) { return column.visible; })[0] || columns[0];
    state.activePosition = active.key;
    return active;
  }

  function setPositionStat(name, value) {
    var node = qs('[data-pos-stat="' + name + '"]');
    if (!node) return;
    var prefix = name === "up" ? "↑ " : (name === "down" ? "↓ " : "");
    var labels = {
      top1_3: "В топ1-3: ", top4_10: "В топ4-10: ",
      top11_30: "В топ11-30: ", up: "", down: ""
    };
    node.textContent = (labels[name] || "") + prefix + fmt(value || 0);
  }

  async function refreshPositionStats() {
    var host = qs("[data-position-stats]");
    if (!host) return;
    var column = activePositionColumn();
    // оракул 3.1.0: нижние счётчики суммируют все столбцы активной вкладки
    var columns = positionColumns();
    host.hidden = !columns.length;
    if (!columns.length) return;
    host.title = "Все столбцы позиций активной вкладки" +
      (column ? " · активный: " + column.label : "");
    var token = ++positionStatsToken;
    var data = state.tabs.results;
    try {
      var payload = await api(
        "/api/workspace/position-stats?column=" + encodeURIComponent(column ? column.key : "") +
        (data.tabId ? "&tab_id=" + encodeURIComponent(data.tabId) : "")
      );
      if (token !== positionStatsToken) return;
      ["top1_3", "top4_10", "top11_30", "up", "down"].forEach(function (name) {
        setPositionStat(name, payload[name]);
      });
    } catch (err) {
      /* counters stay at their previous values */
    }
  }

  function updateTotals() {
    var stats = state.tabs.clusters.stats || {};
    var total = qs("[data-total-collected]");
    if (total) {
      total.textContent = "Собрано всего: " + fmt(stats.total_collected || 0) + " из " + fmt(stats.total || 0);
    }
  }

  /* --- tab strip ------------------------------------------------------- */

  function renderTabStrip(tab) {
    var host = qs('[data-tabs="' + tab + '"]');
    if (!host) return;
    var data = state.tabs[tab];
    host.textContent = "";
    (data.tabs || []).forEach(function (item) {
      var button = el("button", "ka-tab" + (Number(item.id) === Number(data.tabId) ? " active" : ""), item.name || "Вкладка");
      button.type = "button";
      button.dataset.tabId = String(item.id);
      button.dataset.pane = tab;
      button.title = "ПКМ: переименовать или удалить";
      host.appendChild(button);
    });
  }

  /* --- tree loading ---------------------------------------------------- */

  async function loadTree(tab, options) {
    var data = state.tabs[tab];
    if (state.controllers[tab]) state.controllers[tab].abort();
    var controller = new AbortController();
    state.controllers[tab] = controller;
    data.loading = true;
    data.error = "";
    clearRange();
    if (!options || !options.keepSelection) {
      data.expanded = new Set();
      data.phrases = new Map();
      if (state.selected && state.selected.tab === tab) clearSelection();
    }
    if (!options || !options.silent) renderTab(tab);
    try {
      var textFilter = (data.filter || "").trim() || data.words;
      var query = "/api/workspace/tree?tab=" + encodeURIComponent(tab) +
        (data.tabId ? "&tab_id=" + encodeURIComponent(data.tabId) : "") +
        "&engine=" + encodeURIComponent(state.engine) +
        (tab === "results" && state.advancedPosition
          ? "&history_column=" + encodeURIComponent(state.advancedPosition)
          : "") +
        (state.hidden ? "&hidden=1" : "") +
        (textFilter
          ? "&filter=" + encodeURIComponent(data.filter || "") +
            "&op=" + encodeURIComponent(data.op || "contains") +
            "&words=" + encodeURIComponent(data.words || 0) +
            "&groups=" + (state.settings.filterGroups !== false ? "1" : "0")
          : "");
      var payload = await api(query, { signal: controller.signal });
      data.nodes = payload.nodes || [];
      data.serverFilter = !!payload.filtered;
      data.stats = payload.stats || {};
      data.positionDates = payload.position_dates || [];
      if (payload.tab_id) data.tabId = payload.tab_id;
      if (payload.tabs) data.tabs = payload.tabs[tab] || [];
      data.loading = false;
      renderTabStrip(tab);
      await loadColumns(tab);
      renderTab(tab);
      updateStats(tab);
      if (tab === "results") refreshPositionStats();
      if (tab === "clusters") updateTotals();
      return payload;
    } catch (err) {
      if (err.name === "AbortError") return null;
      data.loading = false;
      data.error = err.message;
      renderTab(tab);
      setStatus("Ошибка загрузки: " + err.message, true);
      return null;
    }
  }

  async function reloadBothTabs(options) {
    await Promise.all([loadTree("clusters", options), loadTree("results", options)]);
  }

  /* --- filtering ------------------------------------------------------- */

  function wordCount(text) {
    return String(text || "").trim().split(/\s+/).filter(Boolean).length;
  }
  function matchesFilter(tab, text) {
    var data = state.tabs[tab];
    var needle = (data.filter || "").trim().toLowerCase();
    var words = Number(data.words) || 0;
    if (!needle && !words) return true;
    var haystack = String(text || "").toLowerCase();
    var ok = true;
    if (needle) {
      if (data.op === "not-contains") ok = haystack.indexOf(needle) === -1;
      else if (data.op === "equals") ok = haystack === needle;
      else ok = haystack.indexOf(needle) !== -1;
    }
    if (ok && words > 0) ok = wordCount(text) >= words;
    return ok;
  }
  function matchColumnValue(text, op, needle) {
    var left = String(text === null || text === undefined ? "" : text).trim();
    var right = String(needle || "").trim();
    if (!right) return true;
    if (op === "contains") return left.toLowerCase().indexOf(right.toLowerCase()) !== -1;
    if (op === "equals") return left.toLowerCase() === right.toLowerCase();
    var a = Number(left.replace(/\s/g, "").replace(",", "."));
    var b = Number(right.replace(/\s/g, "").replace(",", "."));
    if (!isFinite(a) || !isFinite(b)) return false;
    if (op === "gt") return a > b;
    if (op === "gte") return a >= b;
    if (op === "lt") return a < b;
    if (op === "lte") return a <= b;
    return true;
  }
  function hasColumnFilters(tab) {
    var filters = state.tabs[tab].colFilters || {};
    return Object.keys(filters).some(function (key) { return filters[key].value; });
  }
  function filterActive(tab) {
    var data = state.tabs[tab];
    return !!((data.filter || "").trim() || data.words || hasColumnFilters(tab));
  }
  // Сервер уже отфильтровал дерево и фразы по тексту/словам; клиент
  // досылает только столбцовые фильтры (они живут в браузере).
  function serverFiltering(tab) {
    var data = state.tabs[tab];
    return !!data.serverFilter && !!((data.filter || "").trim() || data.words);
  }
  function columnFilterHit(tab, kind, row) {
    var filters = state.tabs[tab].colFilters || {};
    return Object.keys(filters).every(function (key) {
      var filter = filters[key];
      if (!filter || !filter.value) return true;
      return matchColumnValue(cellText(tab, kind, row, key), filter.op, filter.value);
    });
  }
  function filterNodes(nodes, tab, skipText) {
    var out = [];
    var active = (state.tabs[tab].filter || "").trim() || state.tabs[tab].words;
    var matchGroupNames = state.settings.filterGroups !== false;
    nodes.forEach(function (node) {
      var children = filterNodes(node.children || [], tab, skipText);
      var bucket = state.tabs[tab].phrases.get(Number(node.id));
      var phraseHits = bucket
        ? bucket.items.filter(function (phrase) {
            return (skipText || matchesFilter(tab, phrase.text)) &&
              columnFilterHit(tab, "phrase", phrase);
          })
        : [];
      var nameHit = state.tabs[tab].op !== "not-contains" &&
        matchesFilter(tab, node.name || "");
      var self = (skipText || nameHit) && columnFilterHit(tab, "group", node);
      if (!skipText && active && !matchGroupNames) self = false;
      if (!self && !children.length && !phraseHits.length) return;
      var copy = Object.assign({}, node, { children: children });
      copy._auto = !self && (children.length > 0 || phraseHits.length > 0);
      out.push(copy);
    });
    return out;
  }
  // The vendor does not persist text/funnel filters in the project; only
  // column visibility and widths are project state.  Keeping the filter in
  // localStorage per project makes a reload survivable without writing
  // session UI state into the .kap file.
  var filterStoreKey = "ka.filters:" + (app.dataset.project || location.pathname);

  function saveFilterState(tab) {
    var data = state.tabs[tab];
    try {
      var all = JSON.parse(localStorage.getItem(filterStoreKey) || "{}");
      all[tab] = {
        filter: data.filter,
        op: data.op,
        words: data.words,
        colFilters: data.colFilters || {}
      };
      localStorage.setItem(filterStoreKey, JSON.stringify(all));
    } catch (err) { /* ignore quota/parse errors */ }
  }

  function restoreFilters() {
    var stored = null;
    try {
      stored = JSON.parse(localStorage.getItem(filterStoreKey) || "null");
    } catch (err) {
      stored = null;
    }
    if (!stored) return;
    ["clusters", "results"].forEach(function (tab) {
      var saved = stored[tab];
      if (!saved) return;
      var data = state.tabs[tab];
      data.filter = String(saved.filter || "");
      data.op = saved.op || "contains";
      data.words = Math.max(0, Number(saved.words) || 0);
      data.colFilters = saved.colFilters || {};
      var input = qs('[data-filter="' + tab + '"]');
      var op = qs('[data-filter-op="' + tab + '"]');
      var words = qs('[data-words="' + tab + '"]');
      var chip = qs('[data-filter-count="' + tab + '"]');
      if (input) input.value = data.filter;
      if (op) op.value = data.op;
      if (words) words.value = data.words ? String(data.words) : "";
      if (chip) {
        chip.textContent = String(
          (data.filter.trim() ? 1 : 0) + (data.words ? 1 : 0)
        );
        // Оракул не рисует бейдж, пока фильтров нет.
        chip.hidden = chip.textContent === "0";
      }
    });
  }

  function applyFilter(tab) {
    var input = qs('[data-filter="' + tab + '"]');
    var op = qs('[data-filter-op="' + tab + '"]');
    var words = qs('[data-words="' + tab + '"]');
    var data = state.tabs[tab];
    data.filter = input ? input.value : "";
    data.op = op ? op.value : "contains";
    data.words = words ? Math.max(0, Number(words.value) || 0) : 0;
    var chip = qs('[data-filter-count="' + tab + '"]');
    if (chip) {
      chip.textContent = String((data.filter.trim() ? 1 : 0) + (data.words ? 1 : 0));
      chip.hidden = chip.textContent === "0";
    }
    saveFilterState(tab);
    loadTree(tab);
  }
  function resetFilter(tab) {
    var data = state.tabs[tab];
    data.filter = "";
    data.op = "contains";
    data.words = 0;
    var input = qs('[data-filter="' + tab + '"]');
    var op = qs('[data-filter-op="' + tab + '"]');
    var words = qs('[data-words="' + tab + '"]');
    var chip = qs('[data-filter-count="' + tab + '"]');
    if (input) input.value = "";
    if (op) op.value = "contains";
    if (words) words.value = "";
    if (chip) { chip.textContent = "0"; chip.hidden = true; }
    saveFilterState(tab);
    loadTree(tab);
  }

  /* --- rendering ------------------------------------------------------- */

  function renderTab(tab) {
    var data = state.tabs[tab];
    var table = qs('[data-table="' + tab + '"]');
    if (!table) return;
    var scroll = table.scrollTop;
    var head = qs('[data-grid-head="' + tab + '"]');
    table.textContent = "";
    // Шапка — первый ребёнок скроллера: переживает пересборку строк.
    if (head) table.appendChild(head);
    if (data.loading && !data.nodes.length) {
      table.appendChild(el("div", "ka-loading", "Загрузка дерева…"));
      return;
    }
    if (data.error) {
      table.appendChild(el("div", "ka-empty", "Не удалось загрузить: " + data.error));
      return;
    }
    var needle = (data.filter || "").trim().toLowerCase();
    var textFiltered = !!(needle || data.words);
    var serverFiltered = textFiltered && !!data.serverFilter;
    var filtered = textFiltered || hasColumnFilters(tab);
    var nodes = filtered ? filterNodes(data.nodes, tab, serverFiltered) : data.nodes;
    if (tab === "clusters") {
      // The oracle pins the virtual «НЕ СГРУППИРОВАНО» bucket above all
      // clusters; the stored SortOrder of the sentinel is not authoritative.
      var bucket = nodes.filter(function (node) { return Number(node.id) === -1; });
      nodes = bucket.concat(nodes.filter(function (node) { return Number(node.id) !== -1; }));
    }
    if (!nodes.length) {
      table.appendChild(el("div", "ka-empty", filtered ? "Ничего не найдено." : "Нет данных."));
      return;
    }
    nodes.forEach(function (node) { renderGroup(table, tab, node, 0, !!filtered); });
    table.scrollTop = scroll;
    // Пересборка строк не должна терять отметки и Shift-диапазон.
    updateSelectionUI();
  }

  function buildGroupRow(tab, node, depth) {
    var row = el("div", "ka-row group ka-" + tab + (Number(node.id) === -1 ? " ungrouped" : "") +
      (node.visible === false ? " hidden-row" : ""));
    row.dataset.kind = "group";
    row.dataset.id = String(node.id);
    row.dataset.tab = tab;
    row.dataset.depth = String(depth);
    row.dataset.key = tab + ":group:" + node.id;
    row._kaEntry = selectionEntry(tab, "group", node);
    row.dataset.name = node.name || "";
    row.style.setProperty("--depth", depth);
    row.style.gridTemplateColumns = columnLayout(tab).template;
    row.draggable = !readonly && tab === "results" && Number(node.id) !== -1;
    applyRowColor(row, node.back_color);

    var name = el("span", "ka-name");
    var toggle = el("button", "ka-toggle");
    toggle.type = "button";
    toggle.textContent = "+";
    toggle.setAttribute("aria-label", "Развернуть");
    name.appendChild(toggle);
    var icon = el("span", "ka-ico");
    attachRowTopsIcon(icon, tab, "group", node);
    name.appendChild(icon);
    var label = el("span", "ka-label", node.name || "(без названия)");
    label.title = node.name || "";
    name.appendChild(label);

    columnLayout(tab).keys.forEach(function (col) {
      if (col.key === "select") {
        row.appendChild(buildSelectCell(tab, "group", node));
        return;
      }
      if (col.key === "name") { row.appendChild(name); return; }
      row.appendChild(el("span", isNumericColumn(col.key) ? "ka-num" : (col.key === "P_S3" ? "ka-lang" : (col.key === "P_S4" ? "ka-vert" : "")), cellText(tab, "group", node, col.key)));
    });

    row.addEventListener("click", function (event) {
      if (event.target.closest(".ka-toggle")) return;
      selectRow(row, tab, "group", node, event.ctrlKey || event.metaKey, event.shiftKey);
    });
    row.addEventListener("dblclick", function (event) {
      if (event.target.closest(".ka-toggle")) return;
      toggleGroup(tab, node, row);
    });
    row.addEventListener("contextmenu", function (event) {
      event.preventDefault();
      // Marks (checkboxes) are independent of the focused row: a right-click
      // must not drop the marked set the group operations act on.
      if (!state.multi.length) selectRow(row, tab, "group", node, false);
      showGroupMenu(event.clientX, event.clientY, tab, node);
    });
    toggle.addEventListener("click", function (event) {
      event.stopPropagation();
      toggleGroup(tab, node, row);
    });
    if (row.draggable) {
      row.addEventListener("dragstart", function (event) {
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData("application/x-keyassort", JSON.stringify({
          kind: "group", tab: tab, id: Number(node.id), text: node.name || ""
        }));
        event.dataTransfer.setData("text/plain", node.name || "");
        row.classList.add("ka-dragging");
      });
      row.addEventListener("dragend", function () {
        row.classList.remove("ka-dragging");
      });
    }
    attachDropTarget(row, tab, node);
    return row;
  }

  async function toggleMarker(phrase, input) {
    try {
      var result = await api("/api/workspace/marker", {
        method: "POST",
        body: formData({
          phrase_id: phrase.phrase_id,
          value: input.checked ? "1" : "0"
        })
      });
      phrase.marker = !!result.marker;
      input.checked = phrase.marker;
    } catch (err) {
      input.checked = !input.checked;
      setStatus("Ошибка: " + err.message, true);
    }
  }

  function buildPhraseRow(tab, phrase, depth) {
    var row = el("div", "ka-row phrase ka-" + tab + (phrase.visible === false ? " hidden-row" : ""));
    row.dataset.kind = "phrase";
    row.dataset.id = String(phrase.row_id || phrase.phrase_id || 0);
    row.dataset.rowId = String(phrase.row_id || 0);
    row.dataset.phraseId = String(phrase.phrase_id || 0);
    row.dataset.tab = tab;
    row.dataset.depth = String(depth);
    row.dataset.key = tab + ":phrase:" + (phrase.row_id || phrase.phrase_id || 0);
    row._kaEntry = selectionEntry(tab, "phrase", phrase);
    row.dataset.name = phrase.text || "";
    row.style.setProperty("--depth", depth);
    row.style.gridTemplateColumns = columnLayout(tab).template;
    row.draggable = !readonly;
    applyRowColor(row, phrase.back_color);

    var name = el("span", "ka-name");
    var spacer = el("button", "ka-toggle empty");
    spacer.type = "button";
    spacer.tabIndex = -1;
    name.appendChild(spacer);
    var icon = el("span", "ka-ico");
    attachRowTopsIcon(icon, tab, "phrase", phrase);
    name.appendChild(icon);
    if (tab === "clusters" && state.settings.clusterMarkers && phrase.phrase_id) {
      var marker = document.createElement("input");
      marker.type = "checkbox";
      marker.className = "ka-marker";
      marker.checked = !!phrase.marker;
      marker.title = "Маркерная фраза (верх группы)";
      marker.addEventListener("click", function (event) {
        event.stopPropagation();
        toggleMarker(phrase, marker);
      });
      name.appendChild(marker);
    }
    var label = el("span", "ka-label", phrase.text || "");
    label.title = phrase.text || "";
    name.appendChild(label);

    columnLayout(tab).keys.forEach(function (col) {
      if (col.key === "select") {
        row.appendChild(buildSelectCell(tab, "phrase", phrase));
        return;
      }
      if (col.key === "name") { row.appendChild(name); return; }
      if (col.history) { row.appendChild(historyPositionCell(phrase, col)); return; }
      if (col.position_column || /^CPS_/.test(col.key)) {
        row.appendChild(positionCell(phrase, col));
        return;
      }
      row.appendChild(el("span", isNumericColumn(col.key) ? "ka-num" : (col.key === "P_S3" ? "ka-lang" : (col.key === "P_S4" ? "ka-vert" : "")), cellText(tab, "phrase", phrase, col.key)));
    });

    row.addEventListener("click", function (event) {
      if (event.altKey) {
        event.preventDefault();
        searchGoogle(phrase.text || "");
        return;
      }
      selectRow(row, tab, "phrase", phrase, event.ctrlKey || event.metaKey, event.shiftKey);
    });
    row.addEventListener("contextmenu", function (event) {
      event.preventDefault();
      if (!state.multi.length) selectRow(row, tab, "phrase", phrase, false);
      showPhraseMenu(event.clientX, event.clientY, tab, phrase);
    });
    if (row.draggable) {
      row.addEventListener("dragstart", function (event) {
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData("application/x-keyassort", JSON.stringify({
          kind: "phrase", tab: tab, rowId: Number(phrase.row_id), id: Number(phrase.row_id),
          phraseId: Number(phrase.phrase_id), text: phrase.text || ""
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
    var skipText = serverFiltering(tab);
    if (filter || hasColumnFilters(tab)) {
      items = items.filter(function (phrase) {
        return (skipText || matchesFilter(tab, phrase.text)) &&
          columnFilterHit(tab, "phrase", phrase);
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
      fillSubtree(wrap.querySelector(".ka-subtree"), tab, node, depth, filterActive(tab));
    }
    try {
      var payload = await api(
        "/api/workspace/phrases?tab=" + encodeURIComponent(tab) +
        "&group_id=" + encodeURIComponent(groupId) +
        (data.tabId ? "&tab_id=" + encodeURIComponent(data.tabId) : "") +
        "&engine=" + encodeURIComponent(state.engine) +
        (tab === "results" && state.advancedPosition
          ? "&history_column=" + encodeURIComponent(state.advancedPosition)
          : "") +
        (state.hidden ? "&hidden=1" : "") +
        ((data.filter || "").trim() || data.words
          ? "&filter=" + encodeURIComponent(data.filter || "") +
            "&op=" + encodeURIComponent(data.op || "contains") +
            "&words=" + encodeURIComponent(data.words || 0)
          : "") +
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
      filterActive(tab));
    updateSelectionUI();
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
    fillSubtree(subtree, tab, node, depth, filterActive(tab));
    updateSelectionUI();
    var bucket = data.phrases.get(Number(node.id));
    if (!bucket && Number(node.count || 0) > 0) loadPhrases(tab, Number(node.id), 0);
  }

  /* Найденная фраза — раскрыть вкладку/группу, подсветить строку, прокрутить. */
  async function revealPhrase(area, tabId, groupId, phraseId, rowId) {
    var tab = area === "left" ? "clusters" : "results";
    var data = state.tabs[tab];
    if (tabId && Number(data.tabId) !== Number(tabId)) {
      data.tabId = Number(tabId);
      renderTabStrip(tab);
      await loadTree(tab);
    }
    if (groupId && Number(groupId) !== 0) {
      expandPath(tab, groupId);
      renderTab(tab);
      if (!data.phrases.get(Number(groupId))) await loadPhrases(tab, Number(groupId), 0);
    }
    var root = qs('[data-table="' + tab + '"]');
    if (!root) return false;
    var selector = '.ka-row.phrase[data-phrase-id="' + Number(phraseId) + '"]';
    var row = null;
    if (tab === "results" && rowId) {
      row = qs('.ka-row.phrase[data-row-id="' + Number(rowId) + '"]', root);
    }
    if (!row) row = qs(selector, root);
    if (!row) return false;
    row.classList.add("ka-found");
    row.scrollIntoView({ block: "center", behavior: "smooth" });
    setTimeout(function () { row.classList.remove("ka-found"); }, 2600);
    return true;
  }

  /* --- selection ------------------------------------------------------- */

  function selectionEntry(tab, kind, payload) {
    return {
      tab: tab,
      kind: kind,
      id: Number(kind === "group" ? payload.id : (payload.row_id || payload.id || 0)),
      phraseId: Number(payload.phrase_id || 0),
      text: payload.text || payload.name || "",
      payload: payload
    };
  }
  function entryKey(entry) {
    return entry.tab + ":" + entry.kind + ":" + entry.id;
  }
  function isMarked(entry) {
    return state.multi.some(function (item) {
      return item.tab === entry.tab && item.kind === entry.kind && item.id === entry.id;
    });
  }
  function visibleRows(tab) {
    return qsa('[data-table="' + tab + '"] .ka-row').filter(function (row) {
      return row.offsetParent !== null;
    });
  }
  function clearRange() {
    state.range = [];
    state.rangeKeys = [];
    qsa(".ka-row.range", app).forEach(function (row) { row.classList.remove("range"); });
  }
  function setMark(entry, checked) {
    var index = state.multi.findIndex(function (item) {
      return item.tab === entry.tab && item.kind === entry.kind && item.id === entry.id;
    });
    if (checked && index === -1) state.multi.push(entry);
    else if (!checked && index !== -1) state.multi.splice(index, 1);
  }
  // Отметка группы идёт вниз по всей ветке. Обратно — нет: отметка
  // подгруппы не отмечает родителя.
  function groupCascade(entry) {
    if (entry.kind !== "group" || Number(entry.id) === -1) return [entry];
    var node = findNode(state.tabs[entry.tab].nodes, entry.id);
    if (!node) return [entry];
    var entries = [];
    (function walk(item) {
      entries.push(selectionEntry(entry.tab, "group", item));
      (item.children || []).forEach(walk);
    })(node);
    return entries;
  }
  function setMarks(entries, checked, focus) {
    entries.forEach(function (entry) {
      groupCascade(entry).forEach(function (item) { setMark(item, checked); });
    });
    if (focus) state.selected = focus;
    else if (entries.length) state.selected = entries[entries.length - 1];
    updateSelectionUI();
    updateButtons();
    setStatus("Отмечено: " + state.multi.length);
  }
  function buildSelectCell(tab, kind, payload) {
    var entry = selectionEntry(tab, kind, payload);
    var cell = el("span", "ka-select");
    var box = document.createElement("input");
    box.type = "checkbox";
    box.className = "ka-select-box";
    box.dataset.select = entryKey(entry);
    box.checked = isMarked(entry);
    box.setAttribute("aria-label", "Отметить строку для групповой операции");
    box.title = "Отметка для групповой операции";
    box.addEventListener("click", function (event) {
      event.stopPropagation();
      var row = cell.closest(".ka-row");
      // Клик по отметке внутри Shift-диапазона отмечает/снимает весь диапазон.
      if (row && state.rangeKeys.indexOf(row.dataset.key) !== -1) {
        setMarks(state.range.slice(), box.checked, entry);
      } else {
        setMarks([entry], box.checked, entry);
      }
    });
    cell.appendChild(box);
    return cell;
  }
  function toggleMark(entry) {
    setMarks([entry], !isMarked(entry), entry);
  }
  function selectRow(row, tab, kind, payload, additive, shift) {
    var entry = selectionEntry(tab, kind, payload);
    if (shift) {
      var anchorKey = state.anchorKey;
      if (!anchorKey && state.selected && state.selected.tab === tab) {
        anchorKey = entryKey(state.selected);
      }
      var rows = visibleRows(tab);
      var anchorIndex = -1;
      rows.forEach(function (item, index) {
        if (item.dataset.key === anchorKey) anchorIndex = index;
      });
      var targetIndex = rows.indexOf(row);
      if (anchorIndex !== -1 && targetIndex !== -1) {
        var from = Math.min(anchorIndex, targetIndex);
        var to = Math.max(anchorIndex, targetIndex);
        state.range = rows.slice(from, to + 1).map(function (item) { return item._kaEntry; });
        state.rangeKeys = rows.slice(from, to + 1).map(function (item) { return item.dataset.key; });
        state.selected = entry;
        updateSelectionUI();
        updateButtons();
        setStatus("Выделено: " + state.range.length);
        return;
      }
    }
    state.anchorKey = row.dataset.key;
    clearRange();
    if (additive) {
      var nextMark = !isMarked(entry);
      groupCascade(entry).forEach(function (item) { setMark(item, nextMark); });
    } else {
      // A plain click focuses a row; it must not drop the checkbox marks the
      // group operations act on (the oracle keeps focus and marks separate).
      if (!state.multi.length) {
        groupCascade(entry).forEach(function (item) { setMark(item, true); });
      }
    }
    state.selected = entry;
    updateSelectionUI();
    if (state.selected) {
      if (state.selected.kind === "group") setStatus("Выбрано: " + (state.selected.text || "(без названия)"));
      else setStatus("Фраза: " + (state.selected.text || ""));
    } else {
      setStatus("Готово.");
    }
    updateButtons();
  }
  function updateSelectionUI() {
    qsa(".ka-row", app).forEach(function (row) {
      var marked = state.multi.some(function (entry) {
        return row.dataset.key === entryKey(entry);
      });
      row.classList.toggle("selected", marked);
      row.classList.toggle("range", state.rangeKeys.indexOf(row.dataset.key) !== -1);
      var box = row.querySelector("input[data-select]");
      if (box) box.checked = marked;
    });
  }
  function clearSelection() {
    clearRange();
    qsa(".ka-row.selected", app).forEach(function (item) { item.classList.remove("selected"); });
    qsa("input[data-select]", app).forEach(function (box) { box.checked = false; });
    state.multi = [];
    state.selected = null;
    state.anchorKey = null;
    updateButtons();
  }
  function selectedEntries(kind) {
    return state.multi.filter(function (entry) { return !kind || entry.kind === kind; });
  }
  function groupParentId(tab, groupId) {
    var node = findNode(state.tabs[tab].nodes, Number(groupId));
    return node ? Number(node.parent_id || 0) : 0;
  }
  function hasMarkedAncestor(entry) {
    var current = entry.kind === "group"
      ? groupParentId(entry.tab, entry.id)
      : Number(entryGroupId(entry) || 0);
    var guard = 0;
    while (current && guard < 512) {
      if (state.multi.some(function (item) {
        return item.kind === "group" && item.tab === entry.tab &&
          Number(item.id) === Number(current);
      })) return true;
      current = groupParentId(entry.tab, current);
      guard += 1;
    }
    return false;
  }
  // Родитель уже покрывает всю ветку: не шлём операции по детям дважды.
  function outermostMarks(entries) {
    return entries.filter(function (entry) { return !hasMarkedAncestor(entry); });
  }

  /* --- групповые операции (батч 4) ------------------------------------ */

  var GOOGLE_SEARCH = "https://www.google.com/search?q=";

  function operationEntries(kind) {
    var entries = outermostMarks(selectedEntries(kind));
    if (entries.length) return entries;
    return state.selected ? [state.selected] : [];
  }

  function entryPhraseId(entry) {
    return Number(entry.phraseId || (entry.payload && entry.payload.phrase_id) || 0);
  }

  function entryGroupId(entry) {
    if (entry.kind === "group") return Number(entry.id || 0);
    return Number((entry.payload && entry.payload.group_id) || 0);
  }

  function searchGoogle(text) {
    var value = String(text || "").trim();
    if (!value) {
      setStatus("Нет фразы для поиска.", true);
      return;
    }
    window.open(GOOGLE_SEARCH + encodeURIComponent(value), "_blank", "noopener");
    setStatus("Поиск в Google: " + value);
  }

  /* --- eager cut/paste ------------------------------------------------ *
   * «Вырезать» прячет строки сразу (Visible=0 / Disabled=1 — штатные флаги
   * глаза). «Вставить» возвращает видимость и переносит через transfer_nodes.
   * ponytail: cut = флаг скрытия + буфер в JS, не DELETE; серверный
   * clipboard-endpoint — если понадобится переживать перезагрузку/undo cut.
   */
  function entryVisibilityTarget(entry) {
    if (entry.tab === "results") {
      // Правая панель: ResTable.Disabled.
      return { kind: "result", id: Number(entry.id) };
    }
    if (entry.kind === "group") return { kind: "cluster", id: Number(entry.id) };
    return { kind: "phrase", id: entryPhraseId(entry) || Number(entry.id) };
  }

  function clusterSubtreeTargets(node, sink) {
    sink.push({ kind: "cluster", id: Number(node.id) });
    (node.children || []).forEach(function (child) {
      clusterSubtreeTargets(child, sink);
    });
  }

  function cutHiddenTargets(entries) {
    var targets = [];
    var seen = {};
    function add(target) {
      if (!target.id) return;
      var key = target.kind + ":" + target.id;
      if (seen[key]) return;
      seen[key] = true;
      targets.push(target);
    }
    entries.forEach(function (entry) {
      if (entry.tab === "clusters" && entry.kind === "group") {
        // Скрытая левая группа не тянет детей — те всплывут корнями,
        // поэтому прячем всё поддерево (как один узел на экране).
        clusterSubtreeTargets(entry.payload || { id: entry.id }, []).forEach(add);
      } else {
        add(entryVisibilityTarget(entry));
      }
    });
    return targets;
  }

  async function applyVisibility(targets, visible) {
    for (var i = 0; i < targets.length; i += 1) {
      await api("/api/workspace/visibility", {
        method: "POST",
        body: formData({
          kind: targets[i].kind,
          id: targets[i].id,
          value: visible ? "1" : "0"
        })
      });
    }
  }

  async function cutSelection() {
    var entries = operationEntries();
    if (!entries.length) {
      setStatus("Отметьте строки для вырезания.", true);
      return;
    }
    if (readonly) return;
    try {
      // Повторный cut заменяет буфер: старые строки возвращаем в дерево.
      if (state.clipboardHidden.length) {
        await applyVisibility(state.clipboardHidden, true);
        state.clipboardHidden = [];
      }
      state.clipboard = entries.map(function (entry) {
        return {
          tab: entry.tab,
          kind: entry.kind,
          id: Number(entry.id),
          phrase_id: entryPhraseId(entry),
          cluster_id: entry.kind === "group" ? Number(entry.id) : entryGroupId(entry)
        };
      });
      state.clipboardHidden = cutHiddenTargets(entries);
      // Eager: строки уходят из дерева сейчас, paste только переносит.
      await applyVisibility(state.clipboardHidden, false);
      setStatus("Вырезано: " + state.clipboard.length + " (Ctrl+V — вставить)");
      await reloadBothTabs();
    } catch (err) {
      try { await applyVisibility(state.clipboardHidden, true); } catch (ignored) { /* ignore */ }
      state.clipboard = [];
      state.clipboardHidden = [];
      setStatus("Ошибка вырезания: " + err.message, true);
    }
  }

  async function pasteSelection(tab, targetId) {
    if (!state.clipboard.length) {
      setStatus("Буфер пуст.", true);
      return;
    }
    try {
      // Сначала показать вырезанное, иначе перенос оставит флаги скрытия.
      await applyVisibility(state.clipboardHidden, true);
      var payload = await api("/api/workspace/group-ops", {
        method: "POST",
        body: formData({
          action: "transfer",
          entries: JSON.stringify(state.clipboard),
          target: tab,
          target_id: Number(targetId || 0)
        })
      });
      setStatus("Вставлено: " + Number(payload.moved || 0));
      state.clipboard = [];
      state.clipboardHidden = [];
      clearSelection();
      await reloadBothTabs();
    } catch (err) {
      setStatus("Ошибка вставки: " + err.message, true);
    }
  }

  async function moveLeftSelection() {
    var entries = operationEntries().filter(function (entry) {
      return entry.tab === "results";
    });
    if (!entries.length) {
      setStatus("Отметьте группы или фразы правой панели.", true);
      return;
    }
    try {
      var payload = await api("/api/workspace/group-ops", {
        method: "POST",
        body: formData({
          action: "move-left",
          entries: JSON.stringify(entries.map(function (entry) {
            return {
              tab: entry.tab, kind: entry.kind, id: Number(entry.id),
              phrase_id: entryPhraseId(entry)
            };
          }))
        })
      });
      setStatus("Перенесено влево: " + Number(payload.moved || 0));
      clearSelection();
      await reloadBothTabs();
    } catch (err) {
      setStatus("Ошибка переноса: " + err.message, true);
    }
  }

  function openTargetUrlPrompt(node) {
    var entries = operationEntries().filter(function (entry) {
      return entry.tab === "results";
    });
    if (!entries.length) {
      var phraseId = Number((node && (node.phrase_id || node.id)) || 0);
      entries = [{
        tab: "results", kind: "phrase", id: phraseId,
        phraseId: phraseId, payload: node
      }];
    }
    var serialized = entries.map(function (entry) {
      if (entry.kind === "group") {
        return { tab: "results", kind: "group", id: Number(entry.id || 0) };
      }
      var phraseId = entryPhraseId(entry) || Number(entry.id || 0);
      return {
        tab: "results", kind: "phrase", id: phraseId, phrase_id: phraseId
      };
    }).filter(function (entry) { return entry.id > 0; });
    openPrompt({
      title: "Целевой URL",
      label: "Целевой URL",
      value: (node && (node.target_url || node.url)) || "",
      hint: "Enter сохранит цель для отмеченных строк правой панели.",
      onConfirm: async function (value) {
        var url = String(value || "").trim();
        if (!url) throw new Error("Укажите целевой URL");
        var payload = await api("/api/workspace/group-ops", {
          method: "POST",
          body: formData({
            action: "target-url",
            entries: JSON.stringify(serialized),
            url: url
          })
        });
        setStatus("Целевой URL сохранён: " + Number(payload.updated || 0));
        await loadTree("results", { keepSelection: true });
      }
    });
  }

  async function resetTargetUrls() {
    var ids = operationEntries("phrase").filter(function (entry) {
      return entry.tab === "results";
    }).map(entryPhraseId).filter(function (id) { return id > 0; });
    if (!ids.length) {
      setStatus("Нет отмеченных фраз правой панели.", true);
      return;
    }
    try {
      var payload = await api("/api/workspace/group-ops", {
        method: "POST",
        body: formData({ action: "reset-url", entries: JSON.stringify(ids.map(function (id) {
          return { tab: "results", kind: "phrase", id: id, phrase_id: id };
        })) })
      });
      setStatus("Сброшен целевой URL: " + Number(payload.updated || 0));
      await loadTree("results", { keepSelection: true });
    } catch (err) {
      setStatus("Ошибка сброса URL: " + err.message, true);
    }
  }

  async function resetClustersSelection() {
    var entries = operationEntries().filter(function (entry) {
      return entry.tab === "clusters";
    });
    var ids = [];
    entries.forEach(function (entry) {
      var id = entry.kind === "group" ? Number(entry.id) : entryGroupId(entry);
      if (id > 0 && ids.indexOf(id) === -1) ids.push(id);
    });
    if (!ids.length) {
      setStatus("Отметьте кластеры или фразы левой панели.", true);
      return;
    }
    try {
      var payload = await api("/api/workspace/group-ops", {
        method: "POST",
        body: formData({ action: "reset-clusters", entries: JSON.stringify(ids.map(function (id) {
          return { tab: "clusters", kind: "group", id: id };
        })) })
      });
      setStatus("Кластеризация сброшена: " + Number(payload.clusters || 0) +
        " кластеров, фраз " + Number(payload.phrases || 0));
      clearSelection();
      await reloadBothTabs();
    } catch (err) {
      setStatus("Ошибка сброса кластеризации: " + err.message, true);
    }
  }

  /* --- drag and drop --------------------------------------------------- */

  function attachDropTarget(row, tab, node) {
    row.addEventListener("dragover", function (event) {
      var payload = dragPayload(event);
      if (!payload) return;
      if (payload.kind === "group" && (payload.tab !== tab || Number(payload.id) === Number(node.id))) return;
      if (payload.kind === "phrase" && tab !== "results" && payload.tab !== "clusters") return;
      event.preventDefault();
      event.stopPropagation();
      event.dataTransfer.dropEffect = "move";
      var table = row.closest(".ka-table");
      if (table) table.classList.remove("drop-target");
      row.classList.add("drop-hover");
    });
    row.addEventListener("dragleave", function () { row.classList.remove("drop-hover"); });
    row.addEventListener("drop", async function (event) {
      var payload = dragPayload(event);
      row.classList.remove("drop-hover");
      if (!payload) return;
      event.preventDefault();
      event.stopPropagation();
      try {
        if (payload.kind === "group") {
          if (payload.tab !== tab || Number(payload.id) === Number(node.id)) return;
          await moveGroupTo(payload, Number(node.id), tab, node.name || "");
        } else if (payload.tab === "clusters" && tab === "results") {
          await api("/api/workspace/phrases", {
            method: "POST",
            body: formData({
              group_id: node.id, text: payload.text || "",
              tab_id: state.tabs.results.tabId || ""
            })
          });
          setStatus("Фраза «" + (payload.text || "") + "» перенесена в «" + (node.name || "") + "»");
          await loadTree("clusters");
          await loadTree("results");
        } else if (tab === "results") {
          await api("/api/workspace/phrases/" + payload.rowId + "/move", {
            method: "POST", body: formData({ group_id: node.id, tab: "results" })
          });
          setStatus("Фраза перемещена в «" + (node.name || "") + "»");
          await loadTree("results");
        } else if (tab === "clusters" && payload.tab === "clusters") {
          await api("/api/workspace/phrases/" + payload.phraseId + "/move", {
            method: "POST", body: formData({ group_id: node.id, tab: "clusters" })
          });
          setStatus("Фраза перемещена в кластер «" + (node.name || "") + "»");
          await loadTree("clusters");
        }
      } catch (err) {
        setStatus("Ошибка: " + err.message, true);
      }
    });
  }

  async function moveGroupTo(payload, parentId, tab, parentName) {
    if (Number(payload.id) === Number(parentId)) return;
    try {
      await api("/api/workspace/groups/" + payload.id + "/move", {
        method: "POST",
        body: formData({ tab: tab, parent_id: parentId })
      });
      if (parentId) state.tabs[tab].expanded.add(Number(parentId));
      setStatus(parentId
        ? "Группа перемещена в «" + parentName + "»"
        : "Группа перемещена на верхний уровень");
      await loadTree(tab, { keepSelection: true });
    } catch (err) {
      setStatus("Ошибка: " + err.message, true);
    }
  }

  // Пустое место или шапка таблицы — перенос на верхний уровень.
  function attachRootDrop(table, tab) {
    table.addEventListener("dragover", function (event) {
      var payload = dragPayload(event);
      if (!payload || payload.kind !== "group" || payload.tab !== tab) return;
      if (event.target.closest(".ka-row")) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "move";
      if (!table.classList.contains("drop-target")) {
        setStatus("Отпустите, чтобы перенести группу на верхний уровень");
      }
      table.classList.add("drop-target");
    });
    table.addEventListener("dragleave", function (event) {
      if (!event.relatedTarget || !table.contains(event.relatedTarget)) {
        table.classList.remove("drop-target");
      }
    });
    table.addEventListener("drop", async function (event) {
      if (event.target.closest(".ka-row")) return;
      var payload = dragPayload(event);
      table.classList.remove("drop-target");
      if (!payload || payload.kind !== "group" || payload.tab !== tab) return;
      event.preventDefault();
      await moveGroupTo(payload, 0, tab, "");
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
      if (item.swatches) {
        var strip = el("div", "ka-context-swatches");
        item.swatches.forEach(function (swatch) {
          var button = el("button", "ka-swatch" + (swatch.active ? " active" : ""), "");
          button.type = "button";
          button.style.background = swatch.color || "#fff";
          button.title = swatch.title || "";
          button.addEventListener("click", function () { hideMenu(); swatch.run(); });
          strip.appendChild(button);
        });
        menu.appendChild(strip);
        return;
      }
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

  function hideMenu() { var menu = qs("[data-context]"); if (menu) menu.hidden = true; }

  function colorMenuItems(kind, id, tab) {
    var payloadKind = kind === "group" ? (tab === "clusters" ? "cluster" : "result") : (tab === "clusters" ? "phrase" : "result");
    var items = [{ swatches: [{ color: "", title: "Без заливки", run: function () { setColor(payloadKind, id, -1); } }] }];
    state.palette.forEach(function (color, index) {
      items[0].swatches.push({
        color: color,
        title: "Цвет " + (index + 1),
        run: function () { setColor(payloadKind, id, index + 1); }
      });
    });
    return items;
  }

  async function setColor(kind, id, color) {
    var entries = state.multi.length ? state.multi.slice() : [{ tab: currentTab(), kind: kind === "result" ? "group" : "phrase", id: id }];
    try {
      for (var i = 0; i < entries.length; i += 1) {
        var entry = entries[i];
        var payloadKind = entry.kind === "group"
          ? (entry.tab === "clusters" ? "cluster" : "result")
          : (entry.tab === "clusters" ? "phrase" : "result");
        var rowId = entry.kind === "phrase" && entry.tab === "results" ? entry.id : (entry.payload && entry.payload.phrase_id) || entry.id;
        await api("/api/workspace/color", {
          method: "POST",
          body: formData({ kind: payloadKind, id: rowId, color: color })
        });
      }
      setStatus(color < 0 ? "Заливка снята" : "Цвет заливки применён");
      await Promise.all([loadTree("clusters", { keepSelection: true }), loadTree("results", { keepSelection: true })]);
    } catch (err) {
      setStatus("Ошибка: " + err.message, true);
    }
  }

  function copySelectedText() {
    var texts = state.multi.map(function (entry) { return entry.text; })
      .filter(function (text) { return text; });
    copyText(texts.join("\r\n"));
  }

  function invertMarks(tab) {
    var rows = qsa('[data-table="' + tab + '"] .ka-row');
    var next = [];
    rows.forEach(function (row) {
      if (row._kaEntry && !isMarked(row._kaEntry)) next.push(row._kaEntry);
    });
    state.multi = next;
    state.selected = next.length ? next[next.length - 1] : null;
    updateSelectionUI();
    updateButtons();
    setStatus("Отмечено: " + next.length);
  }

  async function createGroupsFromMarks() {
    var entries = selectedEntries("phrase");
    if (!entries.length) {
      setStatus("Отметьте фразы, чтобы создать группы.", true);
      return;
    }
    var created = 0;
    try {
      for (var i = 0; i < entries.length; i += 1) {
        var entry = entries[i];
        var parentId = Number((entry.payload && entry.payload.group_id) || 0);
        var group = await api("/api/workspace/groups", {
          method: "POST",
          body: formData({ name: entry.text, tab: entry.tab, parent_id: parentId })
        });
        var phraseId = entry.tab === "clusters" ? entry.phraseId : entry.id;
        await api("/api/workspace/phrases/" + phraseId + "/move", {
          method: "POST",
          body: formData({ group_id: group.id, tab: entry.tab })
        });
        created += 1;
      }
      setStatus("Создано групп: " + created);
      clearSelection();
      await reloadBothTabs();
    } catch (err) {
      setStatus("Ошибка: " + err.message, true);
      if (created) await reloadBothTabs();
    }
  }

  /* Пункты меню — точные подписи оракула (FALSIFICATION.md, раздел G). */
  function leftMenuItems(tab, node, isGroup) {
    var sentinel = isGroup && Number(node.id) === -1;
    var targetId = isGroup ? Number(node.id) : Number(node.group_id || 0);
    var phraseText = isGroup ? (node.name || "") : (node.text || "");
    var items = [
      { label: "Показать фразы без URL-ов", disabled: true },
      { label: "Редактировать F2", disabled: readonly || sentinel || !isGroup,
        run: function () { openRename(tab, node); } },
      { label: "Удалить", disabled: readonly || sentinel, run: openDeleteSelection },
      { sep: true },
      { label: "Копировать текст Ctrl+C", run: copySelectedText },
      { label: "Вырезать Ctrl+X", disabled: readonly, run: cutSelection },
      { label: "Вставить Ctrl+V", disabled: readonly || !state.clipboard.length,
        run: function () { pasteSelection(tab, targetId); } },
      { label: "Инвертировать отметку Ctrl+Q", run: function () { invertMarks(tab); } },
      { label: "Снять отметку по всем фразам Ctrl+W", run: clearSelection },
      { label: "Создать группы по каждой отмеченной фразе", disabled: readonly, run: createGroupsFromMarks },
      { label: "Сбросить кластеризацию", disabled: readonly || sentinel, run: resetClustersSelection },
      { label: "Искать фразу в Google Alt+Click", run: function () { searchGoogle(phraseText); } },
      { sep: true },
      { label: "Переместить в…", disabled: readonly || sentinel, run: function () { openMove(); } },
      { label: "Показ/скрыть", disabled: readonly, run: function () { toggleVisibility(); } }
    ];
    if (isGroup) {
      items.unshift({ label: "Новая подгруппа…", disabled: readonly || sentinel,
        run: function () { openNewGroup(tab, sentinel ? 0 : Number(node.id)); } });
    }
    items.push({ sep: true });
    colorMenuItems(isGroup ? "group" : "phrase",
      isGroup ? Number(node.id) : Number(node.phrase_id || node.row_id), tab)
      .forEach(function (item) { items.push(item); });
    items.push({ sep: true });
    items.push({ label: "Развернуть всё", run: function () { expandAll(tab); } });
    items.push({ label: "Свернуть всё", run: function () { collapseAll(tab); } });
    return items;
  }

  function rightMenuItems(tab, node, isGroup) {
    var targetId = isGroup ? Number(node.id) : Number(node.group_id || 0);
    var parentId = isGroup ? Number(node.id) : Number(node.group_id || 0);
    var phraseText = isGroup ? (node.name || "") : (node.text || "");
    var activeProfile = activePositionColumn();
    var foundUrl = !isGroup && activeProfile && node.positions
      ? ((node.positions[activeProfile.key] || {}).url || "")
      : "";
    var items = [
      { label: "Создать группу/подкатегорию", disabled: readonly || (isGroup && Number(node.id) === -1),
        run: function () { openNewGroup(tab, parentId); } },
      { label: "Редактировать", disabled: readonly || !isGroup,
        run: function () { openRename(tab, node); } },
      { label: "Перенести влево", disabled: readonly, run: moveLeftSelection },
      { label: "Удалить", disabled: readonly, run: openDeleteSelection },
      { sep: true },
      { label: "Копировать текст", run: copySelectedText },
      { label: "Вырезать", disabled: readonly, run: cutSelection },
      { label: "Вставить", disabled: readonly || !state.clipboard.length,
        run: function () { pasteSelection(tab, targetId); } },
      { label: "Инвертировать отметку", run: function () { invertMarks(tab); } },
      { label: "Снять отметку по всем фразам", run: clearSelection },
      { label: "Искать фразу в Google", run: function () { searchGoogle(phraseText); } },
      { label: "Копировать найденный URL", disabled: !foundUrl,
        run: function () { copyText(foundUrl); } },
      { label: "Задать целевой URL…", disabled: readonly,
        run: function () { openTargetUrlPrompt(node); } },
      { label: "Сбросить целевой URL", disabled: readonly, run: resetTargetUrls },
      { sep: true },
      { label: "Добавить фразу (в левую панель)…", disabled: readonly,
        run: function () { openAddPhrase(); } },
      { label: "Переместить в…", disabled: readonly, run: function () { openMove(); } },
      { label: "Показ/скрыть", disabled: readonly, run: function () { toggleVisibility(); } }
    ];
    items.push({ sep: true });
    colorMenuItems(isGroup ? "group" : "phrase",
      isGroup ? Number(node.id) : Number(node.phrase_id || node.row_id), tab)
      .forEach(function (item) { items.push(item); });
    return items;
  }

  function showGroupMenu(x, y, tab, node) {
    showMenu(x, y, tab === "clusters" ? leftMenuItems(tab, node, true) : rightMenuItems(tab, node, true));
  }

  function showPhraseMenu(x, y, tab, phrase) {
    showMenu(x, y, tab === "clusters" ? leftMenuItems(tab, phrase, false) : rightMenuItems(tab, phrase, false));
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

  /* --- row tops popup -------------------------------------------------- */

  var rowTops = { context: null, engine: "google", rows: [], childCache: {} };

  function rowTopsContext(tab, kind, payload) {
    if (kind === "group") {
      return {
        kind: tab === "clusters" ? "cluster" : "group",
        id: Number(payload.id || 0),
        name: payload.name || ""
      };
    }
    var phraseId = Number(payload.phrase_id || payload.id || 0);
    if (!phraseId) return null;
    return { kind: "phrase", id: phraseId, name: payload.text || "" };
  }

  function rowTopsFromSelection() {
    var entry = state.selected;
    if (!entry && state.multi.length) entry = state.multi[state.multi.length - 1];
    if (!entry) return null;
    if (entry.kind === "group") {
      return {
        kind: entry.tab === "clusters" ? "cluster" : "group",
        id: Number(entry.id),
        name: entry.text || ""
      };
    }
    if (entry.kind === "phrase" && entry.phraseId) {
      return { kind: "phrase", id: Number(entry.phraseId), name: entry.text || "" };
    }
    return null;
  }

  function attachRowTopsIcon(icon, tab, kind, payload) {
    icon.setAttribute("role", "button");
    icon.tabIndex = 0;
    icon.title = "Топы по строке";
    icon.style.cursor = "pointer";
    function open(event) {
      if (event) {
        event.preventDefault();
        event.stopPropagation();
      }
      openRowTops(rowTopsContext(tab, kind, payload));
    }
    icon.addEventListener("click", open);
    icon.addEventListener("dblclick", function (event) { event.stopPropagation(); });
    icon.addEventListener("keydown", function (event) {
      if (event.key === "Enter" || event.key === " ") open(event);
    });
  }

  function updateRowTopsEngines() {
    qsa("[data-row-tops-engine]").forEach(function (button) {
      button.classList.toggle("active", button.dataset.rowTopsEngine === rowTops.engine);
    });
  }

  function openRowTops(context) {
    if (!context) return;
    var title = qs("[data-row-tops-title]");
    var name = context.name ? " «" + context.name + "»" : "";
    if (context.kind === "phrase") title.textContent = "Таблица URL от этой фразы" + name;
    else if (context.kind === "cluster") title.textContent = "Таблица со всеми URL по этому кластеру" + name;
    else title.textContent = "Таблица со всеми URL по этой группе" + name;
    rowTops.context = context;
    rowTops.engine = state.engine === "yandex" ? "yandex" : "google";
    rowTops.rows = [];
    rowTops.childCache = {};
    updateRowTopsEngines();
    openModal("row-tops");
    loadRowTops();
  }

  async function loadRowTops() {
    var context = rowTops.context;
    var host = qs("[data-row-tops-result]");
    var summary = qs("[data-row-tops-summary]");
    if (!context || !host) return;
    host.textContent = "Загрузка…";
    summary.textContent = "";
    rowTops.childCache = {};
    var params = new URLSearchParams();
    params.set("kind", context.kind);
    params.set("id", String(context.id));
    params.set("engine", rowTops.engine);
    try {
      var payload = await api("/api/workspace/row-tops?" + params.toString());
      rowTops.rows = payload.rows || [];
      var scopeLabel = context.kind === "phrase" ? "фраза" : (context.kind === "cluster" ? "кластер" : "группа");
      summary.textContent = (payload.engine === "yandex" ? "Yandex" : "Google") +
        " · " + scopeLabel + " · URL: " + fmt(rowTops.rows.length);
      renderRowTops();
    } catch (err) {
      rowTops.rows = [];
      host.textContent = "Ошибка: " + err.message;
    }
  }

  function renderRowTops() {
    var host = qs("[data-row-tops-result]");
    if (!host) return;
    var rows = rowTops.rows;
    var grouped = rowTops.context && rowTops.context.kind !== "phrase";
    host.textContent = "";
    if (!rows.length) {
      host.appendChild(el("p", "ka-hint", "Нет URL."));
      return;
    }
    var table = el("table", "ka-row-tops-table" + (grouped ? " ka-row-tops-grouped" : ""));
    var head = el("thead", "");
    var headRow = el("tr", "");
    headRow.appendChild(el("th", "", "№"));
    // URL справа: числовые колонки слева, адрес не выталкивает их из виду.
    var labels = grouped
      ? ["Кол-во фраз", "Сред. позиц.", "URL"]
      : ["Позиция", "URL"];
    labels.forEach(function (label) {
      var th = el("th", "", label);
      if (label !== "URL") th.classList.add("ka-topics-num");
      headRow.appendChild(th);
    });
    head.appendChild(headRow);
    table.appendChild(head);
    var body = el("tbody", "");
    rows.forEach(function (row, index) {
      var tr = el("tr", "ka-row-tops-url");
      tr.dataset.url = row.url || "";
      var indexCell = el("td", "ka-row-tops-index");
      if (grouped) {
        var toggle = el("button", "ka-row-tops-toggle", "+");
        toggle.type = "button";
        toggle.title = "Показать фразы";
        toggle.addEventListener("click", function () { toggleRowTops(tr, row); });
        indexCell.appendChild(toggle);
      } else {
        indexCell.appendChild(el("span", "ka-row-tops-spacer", ""));
      }
      var box = document.createElement("input");
      box.type = "checkbox";
      box.dataset.rowTopsCheck = "1";
      box.value = row.url || "";
      box.addEventListener("change", function () {
        qsa("[data-row-tops-child-check]", tr).forEach(function (child) {
          child.checked = box.checked;
        });
      });
      indexCell.appendChild(box);
      indexCell.appendChild(el("span", "ka-row-tops-num", String(index + 1)));
      tr.appendChild(indexCell);
      if (grouped) {
        tr.appendChild(el("td", "ka-topics-num", fmtOracleInt(row.phrases != null ? row.phrases : 1)));
        tr.appendChild(el("td", "ka-topics-num", fmtOracleInt(row.avg_position != null ? row.avg_position : row.position)));
      } else {
        tr.appendChild(el("td", "ka-topics-num", fmtOracleInt(row.position != null ? row.position : row.npp)));
      }
      var urlCell = el("td", "");
      var link = el("a", "", row.url || "");
      link.href = row.url || "#";
      link.target = "_blank";
      link.rel = "noopener";
      link.title = row.url || "";
      urlCell.appendChild(link);
      tr.appendChild(urlCell);
      body.appendChild(tr);
    });
    table.appendChild(body);
    host.appendChild(table);
  }

  function removeRowTopsChildren(tr) {
    var next = tr.nextElementSibling;
    while (next && next.dataset.rowTopsChild === "1") {
      var victim = next;
      next = next.nextElementSibling;
      victim.remove();
    }
  }

  function insertRowTopsChildren(tr, phrases) {
    removeRowTopsChildren(tr);
    var grouped = rowTops.context && rowTops.context.kind !== "phrase";
    var anchor = tr;
    if (!phrases.length) {
      var empty = el("tr", "ka-row-tops-child");
      empty.dataset.rowTopsChild = "1";
      var cell = el("td", "ka-hint", "Нет фраз.");
      cell.colSpan = grouped ? 4 : 3;
      empty.appendChild(cell);
      anchor.after(empty);
      return;
    }
    phrases.forEach(function (item) {
      var child = el("tr", "ka-row-tops-child");
      child.dataset.rowTopsChild = "1";
      var first = el("td", "ka-row-tops-index");
      first.appendChild(el("span", "ka-row-tops-spacer", ""));
      var box = document.createElement("input");
      box.type = "checkbox";
      box.dataset.rowTopsCheck = "1";
      box.dataset.rowTopsChildCheck = "1";
      box.value = item.phrase || "";
      first.appendChild(box);
      child.appendChild(first);
      child.appendChild(el("td", "ka-topics-num", ""));
      if (grouped) child.appendChild(el("td", "ka-topics-num", ""));
      var phraseCell = el("td", "ka-row-tops-phrase");
      phraseCell.appendChild(document.createTextNode(
        (item.phrase || "") + " (" + fmtOracleInt(item.position) + ")"
      ));
      phraseCell.title = item.phrase || "";
      child.appendChild(phraseCell);
      anchor.after(child);
      anchor = child;
    });
  }

  async function toggleRowTops(tr, row) {
    if (tr.dataset.open === "1") {
      tr.dataset.open = "0";
      tr.querySelector(".ka-row-tops-toggle").textContent = "+";
      removeRowTopsChildren(tr);
      return;
    }
    if (tr.dataset.loading === "1") return;
    tr.dataset.open = "1";
    tr.querySelector(".ka-row-tops-toggle").textContent = "−";
    var cached = rowTops.childCache[row.url];
    if (cached) {
      insertRowTopsChildren(tr, cached);
      return;
    }
    tr.dataset.loading = "1";
    var loading = el("tr", "ka-row-tops-child");
    loading.dataset.rowTopsChild = "1";
    var cell = el("td", "ka-hint", "Загрузка…");
    cell.colSpan = 4;
    loading.appendChild(cell);
    tr.after(loading);
    var context = rowTops.context;
    var params = new URLSearchParams();
    params.set("kind", context.kind);
    params.set("id", String(context.id));
    params.set("engine", rowTops.engine);
    params.set("url", row.url || "");
    try {
      var payload = await api("/api/workspace/row-tops/phrases?" + params.toString());
      var phrases = payload.phrases || [];
      rowTops.childCache[row.url] = phrases;
      loading.remove();
      if (tr.dataset.open === "1") insertRowTopsChildren(tr, phrases);
    } catch (err) {
      loading.firstChild.textContent = "Ошибка: " + err.message;
    } finally {
      tr.dataset.loading = "0";
    }
  }

  function copyRowTops() {
    var host = qs("[data-row-tops-result]");
    var boxes = host ? qsa("[data-row-tops-check]:checked", host) : [];
    var urls = boxes.length
      ? boxes.map(function (box) { return box.value; })
      : rowTops.rows.map(function (row) { return row.url; });
    urls = urls.filter(function (url) { return !!url; });
    if (!urls.length) return;
    var text = urls.join("\n");
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () {
        setStatus("Скопировано URL: " + urls.length);
      });
    } else {
      var area = document.createElement("textarea");
      area.value = text;
      document.body.appendChild(area);
      area.select();
      try { document.execCommand("copy"); } catch (err) { /* нет доступа к буферу */ }
      document.body.removeChild(area);
      setStatus("Скопировано URL: " + urls.length);
    }
  }

  function bindRowTops() {
    qsa("[data-row-tops-engine]").forEach(function (button) {
      button.addEventListener("click", function () {
        rowTops.engine = button.dataset.rowTopsEngine;
        updateRowTopsEngines();
        loadRowTops();
      });
    });
    qsa("[data-row-tops-copy]").forEach(function (button) {
      button.addEventListener("click", copyRowTops);
    });
    // «Топ тематики» ленты: при выделении открывает тот же попап; без
    // выделения уступает штатному проектому списку.
    document.addEventListener("click", function (event) {
      if (!event.target || !event.target.closest) return;
      var button = event.target.closest('[data-action="topics"]');
      if (!button) return;
      var context = rowTopsFromSelection();
      if (!context) return;
      event.preventDefault();
      event.stopPropagation();
      openRowTops(context);
    }, true);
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

  function openDeleteSelection() {
    var entries = outermostMarks(state.multi.slice());
    if (!entries.length) return;
    state.deleteTarget = { entries: entries };
    var text = entries.length === 1
      ? (entries[0].kind === "group"
        ? "Удалить группу «" + entries[0].text + "»?"
        : "Удалить фразу «" + entries[0].text + "»?")
      : "Удалить выбранные строки (" + entries.length + ")?";
    qs("[data-delete-text]").textContent = text;
    var check = qs("[data-delete-recursive]");
    check.checked = false;
    check.parentElement.hidden = entries.every(function (entry) { return entry.kind !== "group"; });
    openModal("delete");
  }

  function groupOptions(tab) {
    var groups = [];
    (function walk(nodes, depth) {
      nodes.forEach(function (node) {
        if (Number(node.id) !== -1) groups.push({ id: Number(node.id), name: node.name || "(без названия)", depth: depth });
        walk(node.children || [], depth + 1);
      });
    })(state.tabs[tab].nodes, 0);
    return groups;
  }

  function startImport(kind) {
    state.importKind = kind;
    state.importClear = false;
    var overlay = qs('[data-modal="import-mode"]');
    var text = kind === "phrases"
      ? "При нажатии «да» все фразы на вкладке будут безвозвратно удалены из проекта и заменены новыми. При нажатии «нет» новые фразы будут добавлены к существующим."
      : "При нажатии «да» все фразы на вкладке будут безвозвратно удалены из проекта и заменены новыми. При нажатии «нет» новые фразы будут добавлены к существующим.";
    qs("[data-import-mode-text]", overlay).textContent = text;
    openModal("import-mode");
  }

  function chooseImportMode(mode) {
    state.importClear = mode === "replace";
    var overlay = qs('[data-modal="import-mode"]');
    overlay.hidden = true;
    if (state.importKind === "phrases") {
      var file = qs('[data-modal="import-phrases-file"]');
      qs("[data-import-phrases-path]", file).value = "";
      qs("[data-import-phrases-result]", file).textContent = "";
      openModal("import-phrases-file");
      setTimeout(function () { qs("[data-import-phrases-path]", file).focus(); }, 0);
    } else {
      var text = qs('[data-modal="import-text"]');
      qs("[data-import-text]", text).value = "";
      qs("[data-import-text-hint]", text).textContent = "";
      openModal("import-text");
      setTimeout(function () { qs("[data-import-text]", text).focus(); }, 0);
    }
  }

  async function runImportText() {
    var overlay = qs('[data-modal="import-text"]');
    var area = qs("[data-import-text]", overlay);
    var hint = qs("[data-import-text-hint]", overlay);
    var lines = area.value.split(/\r?\n/).map(function (line) { return line.trim(); })
      .filter(function (line) { return line; });
    if (!lines.length) {
      hint.textContent = "Список фраз пуст.";
      hint.style.color = "#a5342a";
      area.focus();
      return;
    }
    var button = qs('[data-confirm="import-text"]', overlay);
    button.disabled = true;
    try {
      var payload = await api("/api/workspace/import/text", {
        method: "POST",
        body: formData({ text: lines.join("\n"), clear: state.importClear ? "1" : "0" })
      });
      overlay.hidden = true;
      setStatus("Добавлено фраз: " + payload.added +
        (payload.skipped ? ", пропущено: " + payload.skipped : ""));
      await loadTree("clusters");
      renderTab("clusters");
    } catch (err) {
      hint.textContent = err.message;
      hint.style.color = "#a5342a";
    } finally {
      button.disabled = false;
    }
  }

  async function runImportPhrases() {
    var overlay = qs('[data-modal="import-phrases-file"]');
    var input = qs("[data-import-phrases-path]", overlay);
    var hint = qs("[data-import-phrases-result]", overlay);
    var path = input.value.trim();
    if (!path) {
      hint.textContent = "Укажите путь к файлу.";
      hint.style.color = "#a5342a";
      input.focus();
      return;
    }
    var button = qs('[data-confirm="import-phrases"]', overlay);
    button.disabled = true;
    try {
      var payload = await api("/api/workspace/import/phrases", {
        method: "POST",
        body: formData({
          path: path,
          encoding: qs("[data-import-phrases-encoding]", overlay).value,
          clear: state.importClear ? "1" : "0"
        })
      });
      overlay.hidden = true;
      setStatus("Добавлено фраз: " + payload.added +
        (payload.skipped ? ", пропущено: " + payload.skipped : ""));
      await loadTree("clusters");
      renderTab("clusters");
    } catch (err) {
      hint.textContent = err.message;
      hint.style.color = "#a5342a";
    } finally {
      button.disabled = false;
    }
  }

  function openAddPhrase() {
    var overlay = qs('[data-modal="add-phrase"]');
    var input = qs("[data-add-phrase-text]", overlay);
    var hint = qs("[data-add-phrase-hint]", overlay);
    input.value = "";
    hint.textContent = "";
    hint.style.color = "";
    openModal("add-phrase");
    setTimeout(function () { input.focus(); }, 0);
  }

  async function runAddPhraseDialog() {
    var overlay = qs('[data-modal="add-phrase"]');
    var input = qs("[data-add-phrase-text]", overlay);
    var hint = qs("[data-add-phrase-hint]", overlay);
    var lines = input.value.split(/\r?\n/).map(function (line) { return line.trim(); })
      .filter(function (line) { return line; });
    if (!lines.length) {
      hint.textContent = "Введите фразы.";
      hint.style.color = "#a5342a";
      input.focus();
      return;
    }
    var button = qs('[data-confirm="add-phrase"]', overlay);
    button.disabled = true;
    try {
      // Ручное добавление — только левая панель («НЕ СГРУППИРОВАНО»).
      var payload = await api("/api/workspace/import/text", {
        method: "POST",
        body: formData({ text: lines.join("\n"), clear: "0" })
      });
      overlay.hidden = true;
      setStatus("Добавлено фраз: " + payload.added +
        (payload.skipped ? ", пропущено: " + payload.skipped : ""));
      await loadTree("clusters");
      expandPath("clusters", -1);
      renderTab("clusters");
      loadPhrases("clusters", -1, 0);
    } catch (err) {
      hint.textContent = err.message;
      hint.style.color = "#a5342a";
    } finally {
      button.disabled = false;
    }
  }

  /* --- недавние проекты ------------------------------------------------ */

  var RECENT_LIMIT = 10;

  function loadRecentProjects() {
    try {
      var list = JSON.parse(localStorage.getItem("ka.recentProjects") || "[]");
      if (!Array.isArray(list)) return [];
      return list.filter(function (item) {
        return item && typeof item.path === "string" && item.path;
      }).slice(0, RECENT_LIMIT);
    } catch (err) {
      return [];
    }
  }
  function saveRecentProjects(list) {
    try {
      localStorage.setItem("ka.recentProjects", JSON.stringify(list.slice(0, RECENT_LIMIT)));
    } catch (err) {
      /* приватный режим — список только на сессию */
    }
  }
  function renderRecentProjects() {
    var host = qs("[data-recent-projects]");
    if (!host) return;
    var list = loadRecentProjects();
    host.textContent = "";
    if (!list.length) {
      var empty = el("button", "", "Нет недавних проектов");
      empty.type = "button";
      empty.disabled = true;
      host.appendChild(empty);
      return;
    }
    list.forEach(function (item) {
      var button = el("button", "", item.name || item.path.split(/[\\/]/).pop() || item.path);
      button.type = "button";
      button.setAttribute("role", "menuitem");
      button.title = item.path;
      button.addEventListener("click", function () {
        hideMenu();
        openRecentProject(item.path);
      });
      host.appendChild(button);
    });
  }
  function rememberRecentProject(path, name) {
    var clean = String(path || "").trim();
    if (!clean) return;
    var label = name || clean.split(/[\\/]/).pop() || clean;
    var key = clean.toLowerCase();
    var list = loadRecentProjects().filter(function (item) {
      return item.path.toLowerCase() !== key;
    });
    list.unshift({ path: clean, name: label });
    saveRecentProjects(list);
    renderRecentProjects();
  }
  async function openRecentProject(path) {
    setStatus("Открываю проект: " + (path.split(/[\\/]/).pop() || path));
    try {
      var payload = await api("/api/workspace/open", {
        method: "POST",
        body: formData({ path: path })
      });
      await applyOpenedProject(String(payload.path || path), "Открыт проект: ");
    } catch (err) {
      setStatus("Ошибка открытия: " + err.message, true);
    }
  }
  function initRecentProjects() {
    var project = qs(".ka-project");
    if (project && project.title) {
      rememberRecentProject(project.title, project.textContent.trim());
    } else {
      renderRecentProjects();
    }
  }
  async function applyOpenedProject(full, statusPrefix) {
    var name = full.split(/[\\/]/).pop() || full;
    var project = qs(".ka-project");
    if (project) {
      project.textContent = name;
      project.title = full;
    }
    state.tabs.clusters.tabId = null;
    state.tabs.results.tabId = null;
    rememberRecentProject(full, name);
    setStatus(statusPrefix + name);
    await reloadBothTabs();
  }

  function openNewProject() {
    var overlay = qs('[data-modal="new-project"]');
    var input = qs("[data-new-project-path]", overlay);
    var hint = qs("[data-new-project-result]", overlay);
    input.value = "";
    qs("[data-new-project-overwrite]", overlay).checked = false;
    hint.textContent = "";
    hint.style.color = "";
    openModal("new-project");
    // openModal defers focus to the first control (the close button); queue
    // ours afterwards so the path input wins.
    setTimeout(function () { input.focus(); }, 0);
  }

  async function runNewProjectDialog() {
    var overlay = qs('[data-modal="new-project"]');
    var input = qs("[data-new-project-path]", overlay);
    var overwrite = qs("[data-new-project-overwrite]", overlay);
    var hint = qs("[data-new-project-result]", overlay);
    var path = input.value.trim();
    if (!path) {
      hint.textContent = "Укажите путь к файлу проекта.";
      hint.style.color = "#a5342a";
      input.focus();
      return;
    }
    var button = qs('[data-confirm="new-project"]', overlay);
    button.disabled = true;
    try {
      var payload = await api("/api/workspace/new", {
        method: "POST",
        body: formData({ path: path, overwrite: overwrite.checked ? "1" : "0" })
      });
      overlay.hidden = true;
      await applyOpenedProject(String(payload.path || path), "Создан проект: ");
    } catch (err) {
      hint.textContent = err.message;
      hint.style.color = "#a5342a";
    } finally {
      button.disabled = false;
    }
  }

  function openProjectDialog() {
    var overlay = qs('[data-modal="open-project"]');
    var input = qs("[data-open-project-path]", overlay);
    var hint = qs("[data-open-project-result]", overlay);
    input.value = "";
    hint.textContent = "";
    hint.style.color = "";
    openModal("open-project");
    setTimeout(function () { input.focus(); }, 0);
  }

  // Браузер не отдаёт полный путь выбранного файла, поэтому «Обзор…»
  // спрашивает нативный диалог у сервера (приложение локальное).
  async function browseProjectFile() {
    var overlay = qs('[data-modal="open-project"]');
    var input = qs("[data-open-project-path]", overlay);
    var hint = qs("[data-open-project-result]", overlay);
    var button = qs("[data-browse-project]", overlay);
    button.disabled = true;
    hint.style.color = "";
    hint.textContent = "Открываю диалог выбора файла…";
    try {
      var payload = await api("/api/workspace/browse-project", { method: "POST" });
      if (payload.path) {
        input.value = payload.path;
        hint.textContent = "";
        // Оракул грузит проект сразу после выбора в диалоге.
        await runOpenProjectDialog();
      } else {
        hint.textContent = "Файл не выбран.";
      }
    } catch (err) {
      hint.textContent = err.message;
      hint.style.color = "#a5342a";
    } finally {
      button.disabled = false;
    }
  }

  async function runOpenProjectDialog() {
    var overlay = qs('[data-modal="open-project"]');
    var input = qs("[data-open-project-path]", overlay);
    var hint = qs("[data-open-project-result]", overlay);
    var path = input.value.trim();
    if (!path) {
      hint.textContent = "Укажите путь к файлу проекта.";
      hint.style.color = "#a5342a";
      input.focus();
      return;
    }
    var button = qs('[data-confirm="open-project"]', overlay);
    button.disabled = true;
    try {
      var payload = await api("/api/workspace/open", {
        method: "POST",
        body: formData({ path: path })
      });
      overlay.hidden = true;
      await applyOpenedProject(String(payload.path || path), "Открыт проект: ");
    } catch (err) {
      hint.textContent = err.message;
      hint.style.color = "#a5342a";
    } finally {
      button.disabled = false;
    }
  }

  function openMove() {
    var entries = state.multi.slice();
    if (!entries.length) return;
    state.moveTarget = entries;
    var tab = entries[0].tab;
    var select = qs("[data-move-target]");
    select.textContent = "";
    groupOptions(tab).forEach(function (group) {
      var option = el("option", "", "  ".repeat(Math.min(group.depth, 6)) + group.name);
      option.value = String(group.id);
      select.appendChild(option);
    });
    qs("[data-move-text]").textContent = entries.length === 1
      ? "Переместить «" + entries[0].text + "» в группу:"
      : "Переместить выбранные строки (" + entries.length + ") в группу:";
    openModal("move");
  }

  async function runMove() {
    var entries = state.moveTarget || [];
    var target = Number(qs("[data-move-target]").value || 0);
    if (!entries.length || !target) return;
    var button = qs('[data-confirm="move"]');
    button.disabled = true;
    try {
      for (var i = 0; i < entries.length; i += 1) {
        var entry = entries[i];
        if (entry.kind === "group") {
          await api("/api/workspace/groups/" + entry.id + "/move", {
            method: "POST", body: formData({ tab: entry.tab, parent_id: target })
          });
        } else {
          var phraseId = entry.tab === "clusters" ? entry.phraseId : entry.id;
          await api("/api/workspace/phrases/" + phraseId + "/move", {
            method: "POST", body: formData({ group_id: target, tab: entry.tab })
          });
        }
      }
      qs('[data-modal="move"]').hidden = true;
      setStatus("Перемещено: " + entries.length);
      await reloadBothTabs();
    } catch (err) {
      setStatus("Ошибка: " + err.message, true);
    } finally {
      button.disabled = false;
    }
  }

  async function runDelete() {
    var target = state.deleteTarget;
    if (!target) return;
    var overlay = qs('[data-modal="delete"]');
    var button = qs('[data-confirm="delete"]', overlay);
    var recursive = qs("[data-delete-recursive]").checked ? 1 : 0;
    button.disabled = true;
    try {
      for (var i = 0; i < target.entries.length; i += 1) {
        var entry = target.entries[i];
        if (entry.kind === "group") {
          await api("/api/workspace/groups/" + entry.id + "/delete", {
            method: "POST", body: formData({ tab: entry.tab, recursive: recursive })
          });
        } else {
          await api("/api/workspace/phrases/" + entry.id + "/delete", {
            method: "POST", body: formData({ tab: entry.tab })
          });
        }
      }
      setStatus("Удалено: " + target.entries.length);
      clearSelection();
      await reloadBothTabs();
      overlay.hidden = true;
    } catch (err) {
      setStatus("Ошибка: " + err.message, true);
    } finally {
      button.disabled = false;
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

  function engineLabel(engine) {
    return engine === "yandex" ? "Yandex" : "Google";
  }

  function syncClusterDialog() {
    var overlay = qs('[data-modal="cluster"]');
    var settings = state.settings;
    var spinner = qs("[data-strength-spinner]");
    qs('input[name="strength"]', overlay).value = spinner ? spinner.value : settings.clusterStrength;
    qs('select[name="mode"]', overlay).value = settings.clusterMode || "middle";
    qs('select[name="top_n"]', overlay).value = String(settings.clusterTop || 20);
    qs('input[name="migration"]', overlay).checked = settings.clusterMigration !== false;
    var engineNode = qs("[data-cluster-engine]", overlay);
    if (engineNode) engineNode.textContent = engineLabel(state.engine);
  }

  function openClusterDialog() {
    syncClusterDialog();
    openModal("cluster");
  }

  async function runCluster() {
    if (state.busy) return;
    var overlay = qs('[data-modal="cluster"]');
    var mode = qs('select[name="mode"]', overlay).value;
    var strength = qs('input[name="strength"]', overlay).value;
    var topN = qs('select[name="top_n"]', overlay).value;
    var migration = qs('input[name="migration"]', overlay).checked;
    var button = qs('[data-confirm="cluster"]', overlay);
    state.busy = true;
    button.disabled = true;
    button.textContent = "Кластеризация…";
    setStatus("Кластеризация выполняется…");
    try {
      var result = await api("/api/workspace/cluster", {
        method: "POST",
        body: formData({
          mode: mode,
          strength: strength,
          top_n: topN,
          engine: state.engine,
          tab_id: state.tabs.clusters.tabId || "",
          migration: migration ? "1" : "0"
        })
      });
      state.settings.clusterMode = mode;
      state.settings.clusterStrength = Number(strength);
      state.settings.clusterTop = Number(topN);
      state.settings.clusterMigration = migration;
      var spinner = qs("[data-strength-spinner]");
      if (spinner) spinner.value = String(strength);
      saveSettings();
      overlay.hidden = true;
      setStatus("Готово (" + engineLabel(result.engine || state.engine) + "): кластеров " +
        fmt(result.clusters || 0) + ", фраз " + fmt(result.phrases || 0) +
        (result.requested ? ", собрано " + fmt(result.collected || 0) + " из " + fmt(result.requested) : "") +
        (result.expanded ? ", расширено " + fmt(result.expanded) : ""));
      await loadTree("clusters");
      if (result.expanded) await loadTree("results");
    } catch (err) {
      setStatus("Ошибка кластеризации: " + err.message, true);
    } finally {
      state.busy = false;
      button.disabled = false;
      button.textContent = "Сохранить";
    }
  }

  function saveSettings() {
    localStorage.setItem("ka.settings", JSON.stringify(state.settings));
  }

  /* --- visibility and export ------------------------------------------ */

  async function toggleVisibility() {
    var entries = state.multi.slice();
    if (!entries.length) {
      setStatus("Выберите строки для показа/скрытия", true);
      return;
    }
    try {
      for (var i = 0; i < entries.length; i += 1) {
        var entry = entries[i];
        var kind, id;
        if (entry.tab === "results") {
          // Right pane: the eye toggles ResTable.Disabled (the oracle's
          // ResTreeDisable), not Phrases.Visible.
          kind = "result";
          id = entry.id;
        } else if (entry.kind === "group") {
          kind = "cluster";
          id = entry.id;
        } else {
          kind = "phrase";
          id = entry.payload.phrase_id || entry.id;
        }
        await api("/api/workspace/visibility", {
          method: "POST", body: formData({ kind: kind, id: id })
        });
      }
      setStatus("Видимость изменена: " + entries.length);
      // Full reload: keepSelection would keep the stale phrase buckets and
      // leave a just-hidden row in the DOM.
      await loadTree("clusters");
      await loadTree("results");
    } catch (err) {
      setStatus("Ошибка: " + err.message, true);
    }
  }

  function addToExport() {
    var phrases = selectedEntries().filter(function (entry) { return entry.kind === "phrase"; });
    if (!phrases.length) {
      setStatus("Выберите фразы для экспорта", true);
      return;
    }
    var known = {};
    state.exportList.forEach(function (item) { known[item.text] = true; });
    var added = 0;
    phrases.forEach(function (entry) {
      if (!known[entry.text]) {
        state.exportList.push({ text: entry.text, tab: entry.tab });
        known[entry.text] = true;
        added += 1;
      }
    });
    localStorage.setItem("ka.exportList", JSON.stringify(state.exportList));
    setStatus("Добавлено в экспорт: " + added + " (всего " + state.exportList.length + ")");
  }

  function downloadExportList() {
    if (!state.exportList.length) {
      setStatus("Список экспорта пуст: добавьте фразы кнопкой «Добавить в экспорт»", true);
      return;
    }
    var lines = ["Фраза"];
    state.exportList.forEach(function (item) {
      var text = String(item.text || "").replace(/"/g, '""');
      lines.push('"' + text + '"');
    });
    var blob = new Blob(["\ufeff" + lines.join("\r\n")], { type: "text/csv;charset=utf-8" });
    var link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = "keyassort-selection.csv";
    document.body.appendChild(link);
    link.click();
    setTimeout(function () { URL.revokeObjectURL(link.href); link.remove(); }, 0);
    setStatus("Экспортировано строк: " + state.exportList.length);
  }

  /* --- toolbar actions ------------------------------------------------- */

  function updateButtons() {
    var groups = selectedEntries("group");
    var phrases = selectedEntries("phrase");
    var all = state.multi.length;
    var hasGroup = groups.length === 1 && Number(groups[0].id) !== -1;
    var hasAny = all > 0;
    qsa('[data-action="rename"]').forEach(function (button) { button.disabled = readonly || !hasGroup; });
    qsa('[data-action="delete"]').forEach(function (button) { button.disabled = readonly || !hasAny; });
    qsa('[data-action="remove"]').forEach(function (button) { button.disabled = readonly || !hasAny; });
    qsa('[data-action="visibility"]').forEach(function (button) { button.disabled = readonly || !hasAny; });
    qsa('[data-action="add-export"]').forEach(function (button) { button.disabled = !phrases.length; });
    qsa('[data-action="compare"]').forEach(function (button) { button.disabled = phrases.length < 2 || phrases.length > 10; });
    qsa('[data-action="add-phrase"]').forEach(function (button) { button.disabled = readonly; });
    qsa('[data-action="new-group"]').forEach(function (button) {
      if (readonly) { button.disabled = true; return; }
      var tab = button.dataset.pane;
      var group = groups.length === 1 && groups[0].tab === tab ? groups[0] : null;
      button.disabled = !!(group && Number(group.id) === -1);
    });
  }

  function expandAll(tab) {
    var data = state.tabs[tab];
    var groups = [];
    (function walk(nodes) {
      nodes.forEach(function (node) {
        data.expanded.add(Number(node.id));
        if (Number(node.count || 0) > 0) groups.push(Number(node.id));
        walk(node.children || []);
      });
    })(data.nodes);
    renderTab(tab);
    // ponytail: one phrases request per non-empty group, like the oracle's
    // per-node lazy load. Ceiling: a burst of N requests on a huge tree.
    // Upgrade path: a batch endpoint returning phrases for many groups.
    groups.forEach(function (id) {
      if (!data.phrases.has(id)) loadPhrases(tab, id, 0);
    });
  }

  function collapseAll(tab) {
    state.tabs[tab].expanded.clear();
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

  function applyEngine(engine) {
    state.engine = engine === "yandex" ? "yandex" : "google";
    qsa(".ka-engine").forEach(function (button) {
      button.classList.toggle("active", button.dataset.engine === state.engine);
    });
    var engineNode = qs("[data-cluster-engine]");
    if (engineNode) engineNode.textContent = engineLabel(state.engine);
  }

  async function setEngine(engine) {
    var next = engine === "yandex" ? "yandex" : "google";
    var changed = next !== state.engine;
    applyEngine(next);
    localStorage.setItem("ka.engine", state.engine);
    if (!changed) return;
    // The oracle's ChangeSearchSystemAsync refreshes both panes for the new
    // engine: counters, tree stats and the per-phrase CntMainPage /
    // Релевантная страница values must not stay stale.
    ["clusters", "results"].forEach(function (tab) {
      state.tabs[tab].phrases.clear();
    });
    await reloadBothTabs({ keepSelection: true });
    ["clusters", "results"].forEach(function (tab) {
      var data = state.tabs[tab];
      data.expanded.forEach(function (id) {
        var node = findNode(data.nodes, id);
        if (node && Number(node.count || 0) > 0) loadPhrases(tab, id, 0);
      });
    });
    setStatus("Поисковая система: " + engineLabel(state.engine));
  }

  function applyTooltips() {
    qsa("[data-tip]").forEach(function (node) {
      if (state.settings.tooltips === false) node.removeAttribute("title");
      else node.setAttribute("title", node.dataset.tip || "");
    });
  }

  function refreshPane(pane) {
    loadTree(pane, { keepSelection: true });
    setStatus("Обновлено.");
  }

  function stopPane(pane) {
    if (state.controllers[pane]) {
      state.controllers[pane].abort();
      state.controllers[pane] = null;
      state.tabs[pane].loading = false;
      renderTab(pane);
      setStatus("Загрузка остановлена");
    }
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

  /* --- одна панель на всю ширину --------------------------------------- */

  function initPaneVisibility() {
    var workspace = qs(".ka-workspace");
    if (!workspace) return;
    var hidden = { clusters: false, results: false };
    try {
      var saved = JSON.parse(localStorage.getItem("ka.hiddenPanes") || "{}");
      hidden.clusters = !!saved.clusters;
      hidden.results = !!saved.results;
    } catch (err) {
      hidden = { clusters: false, results: false };
    }
    if (hidden.clusters && hidden.results) hidden.results = false;
    function apply() {
      workspace.classList.toggle("ka-hide-left", hidden.clusters);
      workspace.classList.toggle("ka-hide-right", hidden.results);
      try {
        localStorage.setItem("ka.hiddenPanes", JSON.stringify(hidden));
      } catch (err) {
        /* приватный режим — состояние только на сессию */
      }
    }
    function hide(pane) {
      var other = pane === "clusters" ? "results" : "clusters";
      if (hidden[other]) hidden[other] = false;
      hidden[pane] = true;
      apply();
      setStatus(pane === "clusters" ? "Левая панель скрыта" : "Правая панель скрыта");
    }
    function show(pane) {
      hidden[pane] = false;
      apply();
      setStatus(pane === "clusters" ? "Левая панель показана" : "Правая панель показана");
    }
    qsa("[data-collapse-pane]").forEach(function (button) {
      button.addEventListener("click", function () {
        hide(button.dataset.collapsePane === "results" ? "results" : "clusters");
      });
    });
    qsa("[data-reveal-pane]").forEach(function (button) {
      button.addEventListener("click", function () {
        show(button.dataset.revealPane === "results" ? "results" : "clusters");
      });
    });
    apply();
  }

  /* --- action dispatcher ---------------------------------------------- */

  var actions = {};

  function registerAction(name, fn) { actions[name] = fn; }

  function runAction(name, source) {
    if (actions[name]) {
      actions[name](source);
      return;
    }
    setStatus("Действие недоступно: " + name, true);
  }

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

    document.addEventListener("click", function (event) {
      var actionButton = event.target.closest("[data-action]");
      if (actionButton && !actionButton.disabled) {
        runAction(actionButton.dataset.action, actionButton);
        // A menu item runs its action and closes the owning menu, like the
        // reference; keeping it open left the dropdown over the next dialog.
        qsa(".ka-menu").forEach(function (menu) { menu.classList.remove("open"); });
      }
      if (!event.target.closest(".ka-menu")) {
        qsa(".ka-menu").forEach(function (menu) { menu.classList.remove("open"); });
      }
      if (!event.target.closest("[data-context]")) hideMenu();
      if (!event.target.closest(".ka-colop")) closeColumnPopup();
      if (!event.target.closest(".ka-dropdown")) {
        qsa(".ka-dropdown").forEach(function (item) { item.classList.remove("open"); });
      }
      if (!event.target.closest(".ka-flyout-host")) {
        qsa(".ka-flyout-host").forEach(function (item) { item.classList.remove("open"); });
      }
      var positionCellNode = event.target.closest("[data-pos-column]");
      var positionHead = event.target.closest('[data-grid-head="results"] [data-col-key]');
      var positionKey = positionCellNode ? positionCellNode.dataset.posColumn
        : (positionHead ? positionHead.dataset.colKey : "");
      var positionMeta = positionKey ? columnMeta("results", positionKey) : null;
      if (positionMeta && positionMeta.position_column && positionKey !== state.activePosition) {
        state.activePosition = positionKey;
        refreshPositionStats();
      }
    });

    document.addEventListener("dblclick", function (event) {
      var cell = event.target.closest("[data-pos-column][data-phrase-id]");
      if (!cell) return;
      openPositionHistory(cell.dataset.phraseId, cell.dataset.posColumn);
    });

    qsa("[data-filter], [data-words], [data-filter-op]").forEach(function (input) {
      var tab = input.dataset.filter || input.dataset.words || input.dataset.filterOp;
      var timer = null;
      input.addEventListener("input", function () {
        clearTimeout(timer);
        timer = setTimeout(function () { applyFilter(tab); }, 180);
      });
      input.addEventListener("change", function () { applyFilter(tab); });
      input.addEventListener("keydown", function (event) {
        if (event.key === "Escape") {
          input.value = "";
          applyFilter(tab);
        }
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
    qsa('[data-confirm="move"]').forEach(function (button) {
      button.addEventListener("click", runMove);
    });
    var promptInput = qs("[data-prompt-input]");
    if (promptInput) {
      promptInput.addEventListener("keydown", function (event) {
        if (event.key === "Enter") { event.preventDefault(); runPrompt(); }
      });
    }
    qsa('[data-confirm="add-phrase"]').forEach(function (button) {
      button.addEventListener("click", runAddPhraseDialog);
    });
    qsa('[data-confirm="import-text"]').forEach(function (button) {
      button.addEventListener("click", runImportText);
    });
    qsa('[data-confirm="import-phrases"]').forEach(function (button) {
      button.addEventListener("click", runImportPhrases);
    });
    qsa("[data-import-mode]").forEach(function (button) {
      button.addEventListener("click", function () {
        chooseImportMode(button.getAttribute("data-import-mode"));
      });
    });
    qsa('[data-confirm="new-project"]').forEach(function (button) {
      button.addEventListener("click", runNewProjectDialog);
    });
    qsa('[data-confirm="open-project"]').forEach(function (button) {
      button.addEventListener("click", runOpenProjectDialog);
    });
    var openProjectInput = qs("[data-open-project-path]");
    if (openProjectInput) {
      openProjectInput.addEventListener("keydown", function (event) {
        if (event.key === "Enter") { event.preventDefault(); runOpenProjectDialog(); }
      });
    }
    var browseProjectButton = qs("[data-browse-project]");
    if (browseProjectButton) {
      browseProjectButton.addEventListener("click", browseProjectFile);
    }
    var newProjectInput = qs("[data-new-project-path]");
    if (newProjectInput) {
      newProjectInput.addEventListener("keydown", function (event) {
        if (event.key === "Enter") { event.preventDefault(); runNewProjectDialog(); }
      });
    }
    [qs("[data-add-phrase-text]"), qs("[data-import-text]")].forEach(function (area) {
      if (!area) return;
      area.addEventListener("keydown", function (event) {
        if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
          event.preventDefault();
          if (area.hasAttribute("data-import-text")) runImportText();
          else runAddPhraseDialog();
        }
      });
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") {
        closeAllModals();
        hideMenu();
        qsa(".ka-menu").forEach(function (menu) { menu.classList.remove("open"); });
      }
      var target = event.target;
      var typing = target && (target.tagName === "INPUT" || target.tagName === "SELECT" || target.tagName === "TEXTAREA");
      if (event.key === " " && !typing && !readonly && target && !target.closest("button, input, select, textarea")) {
        var marks = state.range.length ? state.range.slice() : (state.selected ? [state.selected] : []);
        if (marks.length) {
          event.preventDefault();
          var allMarked = marks.every(isMarked);
          setMarks(marks, !allMarked, state.selected);
        }
      }
      if (event.key === "F2" && state.selected && state.selected.kind === "group" && !readonly && !typing) {
        event.preventDefault();
        openRename(state.selected.tab, state.selected.payload);
      }
      if (event.key === "Delete" && state.multi.length && !readonly && !typing) {
        event.preventDefault();
        openDeleteSelection();
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "f") {
        event.preventDefault();
        var input = qs('[data-filter="' + currentTab() + '"]');
        if (input) input.focus();
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "q" && !typing) {
        event.preventDefault();
        invertMarks(currentTab());
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "i" && !typing) {
        event.preventDefault();
        invertMarks(currentTab());
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "w" && !typing) {
        event.preventDefault();
        clearSelection();
        setStatus("Отметки сняты.");
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "c" && !typing && state.multi.length) {
        copySelectedText();
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "x" && !typing) {
        event.preventDefault();
        cutSelection();
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "v" && !typing &&
          state.clipboard.length && state.selected) {
        event.preventDefault();
        pasteSelection(state.selected.tab, entryGroupId(state.selected));
      }
    });

    qsa(".ka-table").forEach(function (table) {
      table.addEventListener("click", function (event) {
        if (event.target === table) clearSelection();
      });
    });

    bindRowTops();

    // Core actions shared with the tools module.
    registerAction("refresh", function (source) {
      var pane = (source && source.dataset.pane) || currentTab();
      refreshPane(pane);
    });
    registerAction("stop", function (source) {
      stopPane((source && source.dataset.pane) || currentTab());
    });
    registerAction("new-group", function (source) {
      var tab = (source && source.dataset.pane) || currentTab();
      var group = state.multi.length === 1 && state.multi[0].kind === "group" && state.multi[0].tab === tab
        ? state.multi[0] : null;
      openNewGroup(tab, group && Number(group.id) > 0 ? Number(group.id) : 0);
    });
    registerAction("rename", function () {
      var group = selectedEntries("group")[0];
      if (group) openRename(group.tab, group.payload);
    });
    registerAction("delete", function () { openDeleteSelection(); });
    registerAction("remove", function () { openDeleteSelection(); });
    registerAction("visibility", function () { toggleVisibility(); });
    registerAction("add-export", function () { addToExport(); });
    registerAction("export-list", function () { downloadExportList(); });
    registerAction("add-phrase", function () { openAddPhrase(); });
    registerAction("import-phrases", function () { startImport("phrases"); });
    registerAction("expand-all", function (source) { expandAll((source && source.dataset.pane) || currentTab()); });
    registerAction("collapse-all", function (source) { collapseAll((source && source.dataset.pane) || currentTab()); });
    registerAction("filter", function (source) { applyFilter(source.dataset.pane); });
    registerAction("filter-clear", function (source) {
      var tab = source.dataset.pane;
      var input = qs('[data-filter="' + tab + '"]');
      if (input) input.value = "";
      applyFilter(tab);
    });
    registerAction("filter-reset", function (source) { resetFilter(source.dataset.pane); });
    registerAction("cluster", function () {
      if (state.settings.askCluster === false) {
        syncClusterDialog();
        runCluster();
      } else {
        openClusterDialog();
      }
    });
    registerAction("about", function () { openModal("about"); });
    registerAction("help", function () { openModal("help"); });
    registerAction("new-project", function () { openNewProject(); });
    registerAction("open-project", function () { openProjectDialog(); });
    registerAction("collapse-ribbon", function (source) {
      var ribbon = qs("[data-ribbon]");
      ribbon.classList.toggle("collapsed");
      source.textContent = ribbon.classList.contains("collapsed") ? "⌄" : "⌃";
    });
    registerAction("save-as", function () {
      var project = qs(".ka-project");
      var current = project && project.textContent ? project.textContent.trim() : "";
      openPrompt({
        title: "Сохранить проект как",
        label: "Имя файла",
        value: current || "project.kap",
        hint: "Сервер отдаст копию проекта с указанным именем.",
        onConfirm: async function (value) {
          var link = document.createElement("a");
          link.href = "/api/workspace/save-as?name=" + encodeURIComponent(value);
          link.download = value;
          document.body.appendChild(link);
          link.click();
          link.remove();
          setStatus("Копия проекта: " + value);
          return value;
        }
      });
    });
    registerAction("undo", async function () {
      try {
        var result = await api("/api/workspace/undo", { method: "POST" });
        if (!result.ok) {
          setStatus(result.message || "Нечего отменять");
          return;
        }
        setStatus("Отменено: " + (result.label || "операция"));
        await reloadBothTabs();
      } catch (err) {
        setStatus("Ошибка отмены: " + err.message, true);
      }
    });
    registerAction("redo", async function () {
      try {
        var result = await api("/api/workspace/redo", { method: "POST" });
        if (!result.ok) {
          setStatus(result.message || "Нечего повторять");
          return;
        }
        setStatus("Повторено: " + (result.label || "операция"));
        await reloadBothTabs();
      } catch (err) {
        setStatus("Ошибка повтора: " + err.message, true);
      }
    });
    registerAction("toggle-hidden", function () {
      state.hidden = !state.hidden;
      localStorage.setItem("ka.hidden", state.hidden ? "1" : "0");
      setStatus(state.hidden ? "Показываются скрытые строки" : "Скрытые строки не показываются");
      reloadBothTabs();
    });
    registerAction("notifications", function () {
      var panel = qs("[data-notifications]");
      var opening = panel.hidden;
      panel.hidden = !opening;
      if (opening) loadNotices();
    });
  }

  /* --- init ------------------------------------------------------------ */

  async function init() {
    if (readonly) {
      qs("[data-readonly-pill]").hidden = false;
      qsa("button[data-action]").forEach(function (button) {
        if (MUTATING.indexOf(button.dataset.action) !== -1) button.disabled = true;
      });
      qsa("[data-confirm]").forEach(function (button) { button.disabled = true; });
    }
    applyEngine(state.engine);
    applyZoom();
    applyTooltips();
    initRecentProjects();
    bindEvents();
    qsa("[data-table]").forEach(function (table) {
      attachRootDrop(table, table.dataset.table);
    });
    initSplitter();
    initPaneVisibility();
    restoreFilters();
    updateButtons();
    renderNotifications();
    await Promise.all([loadTree("clusters"), loadTree("results"), loadNotices()]);
  }

  window.KA = {
    app: app,
    readonly: readonly,
    state: state,
    PALETTE: PALETTE,
    qs: qs,
    qsa: qsa,
    el: el,
    fmt: fmt,
    fmtVolume: fmtVolume,
    fmtNumber: fmtNumber,
    api: api,
    formData: formData,
    setStatus: setStatus,
    notify: notify,
    loadTree: loadTree,
    reloadBothTabs: reloadBothTabs,
    renderTab: renderTab,
    renderTabStrip: renderTabStrip,
    loadColumns: loadColumns,
    renderHead: renderHead,
    columnLayout: columnLayout,
    applyFilter: applyFilter,
    resetFilter: resetFilter,
    findNode: findNode,
    expandPath: expandPath,
    revealPhrase: revealPhrase,
    currentTab: currentTab,
    currentTabId: function () { return currentData().tabId; },
    selectRow: selectRow,
    clearSelection: clearSelection,
    selectedEntries: selectedEntries,
    updateButtons: updateButtons,
    openPrompt: openPrompt,
    openModal: openModal,
    closeModal: closeModal,
    openPositionHistory: openPositionHistory,
    showMenu: showMenu,
    hideMenu: hideMenu,
    setColor: setColor,
    toggleVisibility: toggleVisibility,
    addToExport: addToExport,
    downloadExportList: downloadExportList,
    saveSettings: saveSettings,
    applyTooltips: applyTooltips,
    setEngine: setEngine,
    registerAction: registerAction,
    runAction: runAction,
    openClusterDialog: openClusterDialog,
    openDeleteSelection: openDeleteSelection
  };

  init();
})();
