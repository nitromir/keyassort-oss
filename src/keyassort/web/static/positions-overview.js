/* Saved position overview: read-only summary of the last stored measurement. */
(function () {
  "use strict";

  var KA = window.KA;
  if (!KA) return;

  var qs = KA.qs;
  var api = KA.api;

  var state = { columns: [], column: "", total: 0, items: [], loading: false };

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

  function render() {
    var host = qs("[data-positions-list]");
    if (!host) return;
    clear(host);
    if (state.loading) {
      host.appendChild(elem("p", "ka-hint", "Загрузка сохранённых позиций…"));
      return;
    }
    if (!state.items.length) {
      host.appendChild(
        elem(
          "p",
          "ka-hint",
          state.column
            ? "Нет сохранённых измерений для этого профиля."
            : "Нет настроенных профилей позиций."
        )
      );
      return;
    }
    var wrap = elem("div", "ka-content-table-wrap");
    var table = elem("table", "ka-content-table");
    var head = document.createElement("thead");
    var headRow = document.createElement("tr");
    ["Фраза", "Позиция", "Дата", "URL"].forEach(function (label) {
      headRow.appendChild(elem("th", "", label));
    });
    head.appendChild(headRow);
    table.appendChild(head);
    var body = document.createElement("tbody");
    state.items.forEach(function (item) {
      var row = document.createElement("tr");
      row.appendChild(elem("td", "", item.phrase || ("#" + item.phraseId)));
      row.appendChild(elem("td", "ka-content-number", item.value));
      row.appendChild(elem("td", "", item.date));
      var url = elem("td", "ka-content-url", item.url || "—");
      row.appendChild(url);
      body.appendChild(row);
    });
    table.appendChild(body);
    wrap.appendChild(table);
    host.appendChild(wrap);
    host.appendChild(
      elem(
        "p",
        "ka-hint",
        "Показано " + state.items.length + " из " + state.total + " сохранённых строк."
      )
    );
  }

  function fillColumns() {
    var select = qs("[data-positions-column]");
    if (!select) return;
    var current = state.column || select.value;
    clear(select);
    state.columns.forEach(function (name) {
      var option = elem("option", "", name);
      option.value = name;
      if (name === current) option.selected = true;
      select.appendChild(option);
    });
    state.column = select.value || state.columns[0] || "";
  }

  async function load() {
    state.loading = true;
    render();
    try {
      var listing = await api("/api/workspace/positions");
      state.columns = (listing.columns || []).map(function (item) { return item.name; });
      fillColumns();
      if (!state.column) {
        state.items = [];
        state.total = 0;
        setStatus("Профили позиций не настроены.", false);
        return;
      }
      var payload = await api(
        "/api/workspace/positions/overview?limit=100&column="
          + encodeURIComponent(state.column)
      );
      state.total = payload.total || 0;
      state.items = payload.items || [];
      setStatus(
        "Последние сохранённые измерения: " + state.total + " строк.",
        false
      );
    } catch (err) {
      state.items = [];
      state.total = 0;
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
        load();
      });
    }
    var refresh = qs("[data-positions-refresh]");
    if (refresh) refresh.addEventListener("click", load);
  }

  KA.registerAction("positions-overview", open);
  bind();
})();
