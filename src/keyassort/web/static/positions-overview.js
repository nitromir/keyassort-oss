/* Saved position overview: bounded read-only summary of the last stored
 * measurement.  Opening this screen never starts a check or a provider call. */
(function () {
  "use strict";

  var KA = window.KA;
  if (!KA) return;

  var qs = KA.qs;
  var qsa = KA.qsa;
  var api = KA.api;
  var readonly = KA.readonly;

  var PAGE = 100;
  var state = {
    columns: [],
    column: "",
    total: 0,
    items: [],
    offset: 0,
    loading: false,
    error: ""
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

  function setStatus(text, error) {
    var node = qs("[data-positions-status]");
    if (!node) return;
    node.textContent = text || "";
    node.classList.toggle("ka-content-error-text", !!error);
  }

  function selectedColumn() {
    for (var i = 0; i < state.columns.length; i += 1) {
      if (state.columns[i].name === state.column) return state.columns[i];
    }
    return null;
  }

  function profileHint() {
    var column = selectedColumn();
    if (!column) return "Профили позиций не настроены.";
    var parts = ["Профиль " + column.name];
    if (column.url) parts.push("URL " + column.url);
    if (column.top) parts.push("TOP " + column.top);
    if (column.region) parts.push("регион " + column.region);
    if (column.language) parts.push(column.language);
    return parts.join(" · ");
  }

  function positionText(item) {
    // 0 значит «не найден в TOP», а не первое место; отсутствие строки —
    // отсутствие измерения.  Эти два состояния не смешиваются.
    if (Number(item.value) > 0) return String(item.value);
    return "—";
  }

  function renderPager() {
    var prev = qs("[data-positions-prev]");
    var next = qs("[data-positions-next]");
    var range = qs("[data-positions-range]");
    var from = state.items.length ? state.offset + 1 : 0;
    var to = state.offset + state.items.length;
    if (range) {
      range.textContent = state.total
        ? "Показано " + from + "–" + to + " из " + state.total + " сохранённых строк."
        : "Сохранённых строк нет.";
    }
    if (prev) prev.disabled = state.loading || state.offset <= 0;
    if (next) next.disabled = state.loading || state.offset + state.items.length >= state.total;
  }

  function render() {
    var host = qs("[data-positions-list]");
    if (!host) return;
    clear(host);
    if (state.loading) {
      host.appendChild(elem("p", "ka-hint", "Загрузка сохранённых позиций…"));
      renderPager();
      return;
    }
    if (state.error) {
      host.appendChild(elem("p", "ka-content-error-text", "Ошибка чтения позиций: " + state.error));
      renderPager();
      return;
    }
    if (!state.columns.length) {
      host.appendChild(elem("p", "ka-hint", "Нет настроенных профилей позиций."));
      renderPager();
      return;
    }
    if (!state.items.length) {
      host.appendChild(
        elem("p", "ka-hint", "Нет сохранённых измерений для профиля " + state.column + ".")
      );
      renderPager();
      return;
    }
    var wrap = elem("div", "ka-content-table-wrap");
    var table = elem("table", "ka-content-table");
    var head = document.createElement("thead");
    var headRow = document.createElement("tr");
    ["Фраза", "Позиция", "Дата", "URL", ""].forEach(function (label) {
      headRow.appendChild(elem("th", "", label));
    });
    head.appendChild(headRow);
    table.appendChild(head);
    var body = document.createElement("tbody");
    state.items.forEach(function (item) {
      var row = document.createElement("tr");
      row.appendChild(elem("td", "", item.phrase || ("#" + item.phraseId)));
      var value = elem("td", "ka-content-number", positionText(item));
      value.title = Number(item.value) > 0 ? "Позиция " + item.value : "Не найден в TOP";
      row.appendChild(value);
      row.appendChild(elem("td", "", item.date || "—"));
      row.appendChild(elem("td", "ka-content-url", item.url || "—"));
      var action = elem("td", "");
      var history = elem("button", "ka-btn", "История");
      history.type = "button";
      history.addEventListener("click", function () {
        KA.closeModal(qs('[data-modal="positions-overview"]'));
        KA.openPositionHistory(item.phraseId, state.column);
      });
      action.appendChild(history);
      row.appendChild(action);
      body.appendChild(row);
    });
    table.appendChild(body);
    wrap.appendChild(table);
    host.appendChild(wrap);
    renderPager();
  }

  function fillColumns() {
    var select = qs("[data-positions-column]");
    if (!select) return;
    var current = state.column || select.value;
    clear(select);
    state.columns.forEach(function (column) {
      var option = elem("option", "", column.name);
      option.value = column.name;
      if (column.name === current) option.selected = true;
      select.appendChild(option);
    });
    state.column = select.value || (state.columns[0] ? state.columns[0].name : "");
  }

  async function load() {
    state.loading = true;
    state.error = "";
    render();
    try {
      var listing = await api("/api/workspace/positions");
      state.columns = (listing.columns || []).filter(function (column) {
        return column.configured !== false;
      });
      fillColumns();
      if (!state.column) {
        state.items = [];
        state.total = 0;
        state.offset = 0;
        setStatus("Профили позиций не настроены.", false);
        return;
      }
      var payload = await api(
        "/api/workspace/positions/overview?limit=" + PAGE + "&offset=" + state.offset +
          "&column=" + encodeURIComponent(state.column)
      );
      state.total = payload.total || 0;
      state.items = payload.items || [];
      setStatus(
        profileHint() + (readonly ? " · Только чтение: проверка и импорт недоступны." : ""),
        false
      );
    } catch (err) {
      state.items = [];
      state.total = 0;
      state.offset = 0;
      state.error = err.message;
      setStatus("Ошибка чтения позиций: " + err.message, true);
    } finally {
      state.loading = false;
      render();
    }
  }

  function open() {
    KA.openModal("positions-overview");
    load();
  }

  function bind() {
    var select = qs("[data-positions-column]");
    if (select) {
      select.addEventListener("change", function () {
        state.column = select.value;
        state.offset = 0;
        load();
      });
    }
    var refresh = qs("[data-positions-refresh]");
    if (refresh) refresh.addEventListener("click", function () {
      state.offset = 0;
      load();
    });
    var prev = qs("[data-positions-prev]");
    if (prev) prev.addEventListener("click", function () {
      state.offset = Math.max(0, state.offset - PAGE);
      load();
    });
    var next = qs("[data-positions-next]");
    if (next) next.addEventListener("click", function () {
      state.offset += PAGE;
      load();
    });
    // Действия открывают уже существующие диалоги; обзор закрывается, чтобы
    // не оставлять два окна друг над другом.
    qsa("[data-positions-action]").forEach(function (button) {
      button.addEventListener("click", function () {
        if (button.disabled) return;
        KA.closeModal(qs('[data-modal="positions-overview"]'));
      });
    });
    if (readonly) {
      qsa("[data-positions-action]").forEach(function (button) {
        if (button.dataset.action === "columns") return;
        button.disabled = true;
      });
    }
  }

  KA.registerAction("positions-overview", open);
  bind();
})();
