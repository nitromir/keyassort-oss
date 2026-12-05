/* File -> Импорт wizards: params, SERP, KC4, merge, site structure.
 *
 * Loaded after workspace-tools.js and extends the `window.KA` namespace.
 * One dialog (`data-modal="import-file"`) is rendered per menu item, which
 * mirrors the oracle's separate wizards without duplicating markup.
 */
(function () {
  "use strict";

  var KA = window.KA;
  if (!KA) return;

  var qs = KA.qs;
  var qsa = KA.qsa;
  var el = KA.el;
  var api = KA.api;
  var formData = KA.formData;
  var setStatus = KA.setStatus;

  var state = {
    kind: null,
    data: null,
    clear: false
  };

  var KINDS = {
    params: {
      title: "Импорт файла с параметрами",
      file: true,
      accept: ".csv,.tsv,.xlsx,.xlsm",
      inspect: true,
      encoding: true,
      delimiter: true,
      header: true
    },
    serp: {
      title: "Импорт данных о поисковой выдаче",
      file: true,
      accept: ".csv,.txt,.tsv,.xlsx,.xlsm",
      inspect: true,
      encoding: true,
      delimiter: true,
      header: true
    },
    kc4: {
      title: "Импорт проекта Key Collector 4",
      file: true,
      accept: ".kc4,.zip,.xml,.sqlite,.db",
      inspect: true,
      encoding: false,
      delimiter: false,
      header: false
    },
    merge: {
      title: "Объединение проектов KeyAssort 3.0",
      file: false,
      accept: "",
      inspect: true,
      encoding: false,
      delimiter: false,
      header: false
    },
    structure: {
      title: "Импорт структуры сайта",
      file: true,
      accept: ".txt,.text,.csv,.tsv",
      inspect: false,
      encoding: true,
      delimiter: false,
      header: false
    }
  };

  /* --- small DOM helpers ---------------------------------------------- */

  function field(text, control) {
    var label = el("label", "", text + " ");
    label.appendChild(control);
    return label;
  }

  function options(values, selected) {
    var select = document.createElement("select");
    values.forEach(function (item) {
      var option = el("option", "", item.label);
      option.value = String(item.value);
      if (String(item.value) === String(selected)) option.selected = true;
      select.appendChild(option);
    });
    return select;
  }

  function check(text, attribute, checked) {
    var label = el("label", "ka-check");
    var input = document.createElement("input");
    input.type = "checkbox";
    if (checked) input.checked = true;
    if (attribute) input.setAttribute(attribute, "");
    label.appendChild(input);
    label.appendChild(document.createTextNode(" " + text));
    return label;
  }

  function columnLabel(column) {
    var header = column.header || column.header === 0 ? column.header : "(без заголовка)";
    var sample = column.sample === null || column.sample === undefined || column.sample === ""
      ? ""
      : " — " + column.sample;
    return column.letter + ". " + header + sample;
  }

  function groupOptions(tab) {
    var result = [];
    (function walk(nodes, depth) {
      (nodes || []).forEach(function (node) {
        if (Number(node.id) !== -1) {
          result.push({
            id: Number(node.id),
            name: node.name || "(без названия)",
            depth: depth
          });
        }
        walk(node.children || [], depth + 1);
      });
    })((KA.state.tabs[tab] || {}).nodes || [], 0);
    return result;
  }

  function fillGroups(select, tab) {
    select.textContent = "";
    var root = el("option", "", "— корень —");
    root.value = "0";
    select.appendChild(root);
    groupOptions(tab).forEach(function (node) {
      var option = el("option", "", new Array(node.depth + 1).join("\u00a0\u00a0") + node.name);
      option.value = String(node.id);
      select.appendChild(option);
    });
  }

  function pathValue(overlay) {
    return (qs("[data-import-path]", overlay).value || "").trim();
  }

  function inspectPath() {
    return "/api/workspace/import/" + state.kind + "/inspect";
  }

  function importPath() {
    return "/api/workspace/import/" + state.kind;
  }

  function message(overlay, text) {
    qs("[data-import-result]", overlay).textContent = text;
  }

  function appendCommon(data, overlay) {
    data.append("encoding", qs("[data-import-encoding]", overlay).value || "utf-8");
    data.append("delimiter", qs("[data-import-delimiter]", overlay).value || ";");
    data.append("header", qs("[data-import-header]", overlay).checked ? "1" : "0");
  }

  function sourceData(overlay) {
    var data = new FormData();
    var input = qs("[data-import-file-input]", overlay);
    var file = input.files && input.files[0];
    if (file) data.append("file", file);
    else data.append("path", pathValue(overlay));
    return data;
  }

  /* --- dialog open ----------------------------------------------------- */

  function openImport(kind) {
    var config = KINDS[kind];
    if (!config) return;
    state.kind = kind;
    state.data = null;
    var overlay = qs('[data-modal="import-file"]');
    qs("[data-import-file-title]", overlay).textContent = config.title;
    qs("[data-import-fields]", overlay).textContent = "";
    qs("[data-import-result]", overlay).textContent = "";
    qs("[data-import-path]", overlay).value = "";
    var input = qs("[data-import-file-input]", overlay);
    input.value = "";
    input.accept = config.accept || "";
    qs("[data-import-file-block]", overlay).hidden = !config.file;
    qs("[data-import-inspect]", overlay).hidden = !config.inspect;
    qs("[data-import-common]", overlay).hidden = !(config.encoding || config.delimiter || config.header);
    qs("[data-import-encoding]", overlay).parentNode.hidden = !config.encoding;
    qs("[data-import-delimiter]", overlay).parentNode.hidden = !config.delimiter;
    qs("[data-import-header]", overlay).parentNode.hidden = !config.header;
    qs("[data-import-encoding]", overlay).value = "utf-8";
    qs("[data-import-delimiter]", overlay).value = ";";
    qs("[data-import-header]", overlay).checked = true;
    if (kind === "structure") {
      renderStructure(overlay);
    }
    if (kind === "merge" || kind === "structure") {
      message(overlay, "Относительный путь считается от папки текущего проекта.");
    }
    KA.openModal("import-file");
  }

  /* --- params ---------------------------------------------------------- */

  function renderParams(overlay, payload) {
    var host = qs("[data-import-fields]", overlay);
    host.textContent = "";
    var columns = payload.columns || [];

    var phrase = options(
      columns.map(function (column) {
        return { value: column.index, label: columnLabel(column) };
      }),
      payload.suggested_phrase_column
    );
    phrase.setAttribute("data-import-phrase", "");
    host.appendChild(field("Столбец с фразой", phrase));

    var target = options(
      [
        { value: "left", label: "В левую вкладку" },
        { value: "right", label: "В правую вкладку" }
      ],
      "left"
    );
    target.setAttribute("data-import-target", "");
    host.appendChild(field("Куда импортировать", target));

    var group = document.createElement("select");
    group.setAttribute("data-import-group", "");
    fillGroups(group, "clusters");
    host.appendChild(field("Родительская группа", group));
    target.addEventListener("change", function () {
      fillGroups(group, target.value === "left" ? "clusters" : "results");
    });

    var structure = options(
      [{ value: "", label: "— нет —" }].concat(
        columns.map(function (column) {
          return { value: column.index, label: columnLabel(column) };
        })
      ),
      payload.suggested_structure_column === null ||
        payload.suggested_structure_column === undefined
        ? ""
        : payload.suggested_structure_column
    );
    structure.setAttribute("data-import-structure", "");
    host.appendChild(field("Столбец со структурой", structure));

    var structurePath = document.createElement("input");
    structurePath.type = "text";
    structurePath.setAttribute("data-import-structure-path", "");
    structurePath.placeholder = "Например: Категория/Подкатегория";
    host.appendChild(field("Путь структуры (если нет столбца)", structurePath));

    var scroll = el("div", "ka-import-scroll");
    var table = el("table", "ka-import-table");
    var head = el("thead", "");
    var headRow = el("tr", "");
    ["Столбец", "Тип", "Пример", "Куда импортировать"].forEach(function (text) {
      headRow.appendChild(el("th", "", text));
    });
    head.appendChild(headRow);
    table.appendChild(head);
    var body = el("tbody", "");
    var rows = {};
    columns.forEach(function (column) {
      var row = el("tr", "");
      row.appendChild(el("td", "", column.letter + ". " + (column.header || "(без заголовка)")));
      var typeCell = el("td", "");
      var typeSelect = options(
        [
          { value: "STR", label: "строковый" },
          { value: "NUM", label: "числовой" }
        ],
        column.detected_type === "NUM" ? "NUM" : "STR"
      );
      typeSelect.setAttribute("data-import-type", String(column.index));
      typeCell.appendChild(typeSelect);
      row.appendChild(typeCell);
      row.appendChild(el("td", "", column.sample === null || column.sample === undefined
        ? ""
        : String(column.sample)));
      var cell = el("td", "");
      var mapping = options(
        [{ value: "auto", label: "Авто (новый столбец)" }, { value: "none", label: "Не импортировать" }]
          .concat((payload.existing_columns || []).map(function (item) {
            return {
              value: item.name,
              label: (item.label || item.name) + " (" + item.name + ")"
            };
          })),
        "auto"
      );
      mapping.setAttribute("data-import-mapping", String(column.index));
      cell.appendChild(mapping);
      row.appendChild(cell);
      body.appendChild(row);
      rows[column.index] = { row: row, select: mapping };
    });
    table.appendChild(body);
    scroll.appendChild(table);
    host.appendChild(scroll);

    function syncPhrase() {
      var current = Number(phrase.value);
      var struct = structure.value === "" ? -1 : Number(structure.value);
      Object.keys(rows).forEach(function (key) {
        var entry = rows[key];
        var index = Number(key);
        var isPhrase = index === current;
        var isStructure = index === struct;
        entry.row.style.opacity = isPhrase ? "0.5" : "";
        entry.select.disabled = isPhrase;
        if (isPhrase) entry.select.value = "none";
        if (isStructure && entry.select.value === "auto") entry.select.value = "none";
      });
    }
    phrase.addEventListener("change", syncPhrase);
    structure.addEventListener("change", syncPhrase);
    syncPhrase();

    var update = check("Обновлять параметры при дублировании фраз", "data-import-update", true);
    host.appendChild(update);
    var updateStructure = check(
      "Обновлять структуру при дублировании фраз",
      "data-import-update-structure",
      false
    );
    host.appendChild(updateStructure);
    host.appendChild(check(
      "Очистить прежние значения параметров перед добавлением (clear-append)",
      "data-import-clear-append",
      false
    ));

    message(
      overlay,
      "Строк: " + (payload.row_count || 0) + ". Проверьте типы и соответствие столбцов."
    );
  }

  /* --- SERP ------------------------------------------------------------ */

  function renderSerp(overlay, payload) {
    var host = qs("[data-import-fields]", overlay);
    host.textContent = "";
    var columns = payload.columns || [];
    var phrase = options(
      columns.map(function (column) {
        return { value: column.index, label: columnLabel(column) };
      }),
      payload.suggested_phrase_column
    );
    phrase.setAttribute("data-import-phrase", "");
    host.appendChild(field("Столбец фраз", phrase));

    var url = options(
      [{ value: "", label: "Авто (URL1..URLn / общий столбец URL)" }].concat(
        columns.map(function (column) {
          return { value: column.index, label: columnLabel(column) };
        })
      ),
      payload.suggested_url_column === null || payload.suggested_url_column === undefined
        ? ""
        : payload.suggested_url_column
    );
    url.setAttribute("data-import-url", "");
    host.appendChild(field("Столбец URL-ов", url));

    var engine = options(
      [
        { value: "google", label: "Google" },
        { value: "yandex", label: "Yandex" }
      ],
      "google"
    );
    engine.setAttribute("data-import-engine-select", "");
    host.appendChild(field("Поисковая система", engine));

    host.appendChild(check("Заменить существующие данные выдачи", "data-import-replace", false));
    message(overlay, "Строк: " + (payload.rows || 0) + ". Выберите столбцы фраз и URL.");
  }

  /* --- KC4 ------------------------------------------------------------- */

  function renderKc4(overlay, payload) {
    var host = qs("[data-import-fields]", overlay);
    host.textContent = "";
    var mode = options(
      [
        { value: "right", label: "Правая вкладка: группы и листья (RightGroups)" },
        { value: "left", label: "Левая вкладка: кластеры (LeftGroups)" },
        { value: "one_list", label: "Только фразы в левую вкладку (OneList)" }
      ],
      "right"
    );
    mode.setAttribute("data-import-mode", "");
    host.appendChild(field("Режим импорта", mode));

    var group = document.createElement("select");
    group.setAttribute("data-import-group", "");
    fillGroups(group, "results");
    host.appendChild(field("Родительская группа", group));
    mode.addEventListener("change", function () {
      fillGroups(group, mode.value === "left" ? "clusters" : "results");
      group.parentNode.hidden = mode.value === "one_list";
    });

    var checks = el("div", "ka-import-checks");
    (payload.groups || []).forEach(function (item) {
      var label = el("label", "ka-check");
      var box = document.createElement("input");
      box.type = "checkbox";
      box.checked = true;
      box.setAttribute("data-import-kc4-group", "");
      box.value = String(item.id);
      label.appendChild(box);
      label.appendChild(document.createTextNode(" " + (item.path || item.name) + " (#" + item.id + ")"));
      checks.appendChild(label);
    });
    if ((payload.groups || []).length) {
      host.appendChild(el("p", "ka-hint", "Группы для импорта (потомки выбранных групп включаются автоматически):"));
      host.appendChild(checks);
    }

    (payload.engines || []).forEach(function (name) {
      var select = options(
        [
          { value: "", label: "— не задано —" },
          { value: "google", label: "Google" },
          { value: "yandex", label: "Yandex" }
        ],
        ""
      );
      select.setAttribute("data-import-engine", "");
      select.setAttribute("data-import-engine-name", String(name));
      host.appendChild(field("Движок KC «" + name + "»", select));
    });

    host.appendChild(check("Обновлять параметры при дублировании фраз", "data-import-update", false));
    host.appendChild(check("Обновлять данные о поисковой выдаче", "data-import-update-serp", false));
    message(
      overlay,
      "Групп: " + (payload.groups || []).length + ", фраз: " + (payload.phrases || 0) +
        ", контейнер: " + (payload.container || "?") + "."
    );
  }

  /* --- merge ----------------------------------------------------------- */

  function renderMerge(overlay, payload) {
    var host = qs("[data-import-fields]", overlay);
    host.textContent = "";
    var checks = el("div", "ka-import-checks");
    (payload.tabs || []).forEach(function (tab) {
      var label = el("label", "ka-check");
      var box = document.createElement("input");
      box.type = "checkbox";
      box.checked = true;
      box.setAttribute("data-import-merge-tab", "");
      box.value = String(tab.id);
      label.appendChild(box);
      label.appendChild(document.createTextNode(
        " " + tab.name + " (" + (Number(tab.type) === 0 ? "кластеры" : "результаты") + ")"
      ));
      checks.appendChild(label);
    });
    host.appendChild(el("p", "ka-hint", "Вкладки источника:"));
    host.appendChild(checks);
    host.appendChild(check("Обновлять параметры при дублировании фраз", "data-import-update", false));
    host.appendChild(check(
      "Схлопнуть выбранные вкладки в текущие деревья (flatten)",
      "data-import-flatten",
      false
    ));
    message(overlay, "Вкладок: " + (payload.tabs || []).length + ", фраз: " + (payload.phrases || 0) + ".");
  }

  /* --- structure ------------------------------------------------------- */

  function renderStructure(overlay) {
    var host = qs("[data-import-fields]", overlay);
    host.textContent = "";
    var group = document.createElement("select");
    group.setAttribute("data-import-group", "");
    fillGroups(group, "results");
    host.appendChild(field("Родительская группа", group));
    host.appendChild(el("p", "ka-hint", "Строки файла: отступы табами; каждая строка — имя группы."));
  }

  /* --- inspect --------------------------------------------------------- */

  async function runInspect(button) {
    var overlay = button.closest(".ka-overlay");
    var kind = state.kind;
    try {
      var data;
      if (kind === "merge") {
        data = formData({ path: pathValue(overlay) });
      } else {
        data = sourceData(overlay);
        appendCommon(data, overlay);
      }
      message(overlay, "Проверка файла…");
      var payload = await api(inspectPath(), { method: "POST", body: data });
      state.data = payload;
      if (kind === "params") renderParams(overlay, payload);
      if (kind === "serp") renderSerp(overlay, payload);
      if (kind === "kc4") renderKc4(overlay, payload);
      if (kind === "merge") renderMerge(overlay, payload);
    } catch (err) {
      message(overlay, "Ошибка: " + err.message);
    }
  }

  /* --- import ---------------------------------------------------------- */

  function summaryParams(payload) {
    var parts = [
      "Добавлено фраз: " + (payload.added || 0),
      "пропущено: " + (payload.skipped || 0),
      "обновлено параметров: " + (payload.updated_params || 0),
      "новых столбцов: " + (payload.columns_added || 0),
      "создано групп: " + (payload.groups_created || 0)
    ];
    if (payload.empty) parts.push("пустых строк: " + payload.empty);
    if (payload.defective) parts.push("дефектных: " + payload.defective);
    return parts.join("; ") + ".";
  }

  function summarySerp(payload) {
    return "Фраз с данными выдачи: " + (payload.phrases_with_data || 0) +
      "; строк SprUrls: " + (payload.serp_rows || 0) +
      "; новых URL: " + (payload.urls_added || 0) +
      "; невалидных URL: " + (payload.invalid_urls || 0) + ".";
  }

  function summaryKc4(payload) {
    return "Режим: " + (payload.mode || "") +
      "; групп: " + (payload.groups || 0) +
      "; фраз добавлено: " + (payload.phrases_added || 0) +
      " (использовано существующих: " + (payload.phrases_reused || 0) + ")" +
      "; строк SERP: " + (payload.serp_rows || 0) +
      "; параметров: " + (payload.params || 0) +
      "; предупреждений: " + ((payload.warnings || []).length) + ".";
  }

  function summaryMerge(payload) {
    return "Вкладок добавлено: " + (payload.tabs_added || 0) +
      "; групп: " + (payload.groups_added || 0) +
      "; фраз добавлено: " + (payload.phrases_added || 0) +
      " (использовано: " + (payload.phrases_reused || 0) + ")" +
      "; SERP: " + (payload.serp_rows_added || 0) + ".";
  }

  function summaryStructure(payload) {
    return "Создано групп: " + (payload.groups_created || 0) +
      "; переиспользовано: " + (payload.groups_reused || 0) + ".";
  }

  async function runImport(button) {
    var overlay = button.closest(".ka-overlay");
    var kind = state.kind;
    var data;
    if (kind !== "structure" && !state.data) {
      message(overlay, "Сначала нажмите «Проверить файл».");
      return;
    }
    try {
      data = sourceData(overlay);
      appendCommon(data, overlay);
      if (kind === "params") {
        var phrase = qs("[data-import-phrase]", overlay);
        var structure = qs("[data-import-structure]", overlay);
        data.append("phrase_column", phrase ? phrase.value : "0");
        data.append("structure_column", structure ? structure.value : "");
        data.append("structure_path", (qs("[data-import-structure-path]", overlay) || {}).value || "");
        data.append("target", qs("[data-import-target]", overlay).value);
        data.append("group_id", qs("[data-import-group]", overlay).value || "0");
        data.append("update_params", qs("[data-import-update]", overlay).checked ? "1" : "0");
        data.append(
          "update_structure",
          qs("[data-import-update-structure]", overlay).checked ? "1" : "0"
        );
        data.append("clear", state.clear ? "1" : "0");
        data.append(
          "clear_append",
          qs("[data-import-clear-append]", overlay).checked ? "1" : "0"
        );
        qsa("[data-import-mapping]", overlay).forEach(function (select) {
          if (select.disabled || select.value === "none") return;
          data.append("param_mapping", select.getAttribute("data-import-mapping") + ":" + select.value);
        });
        qsa("[data-import-type]", overlay).forEach(function (select) {
          var mapping = qs('[data-import-mapping="' + select.getAttribute("data-import-type") + '"]', overlay);
          if (!mapping || mapping.disabled || mapping.value === "none") return;
          data.append(
            "type_overrides",
            select.getAttribute("data-import-type") + ":" + select.value
          );
        });
      } else if (kind === "serp") {
        data.append("phrase_column", qs("[data-import-phrase]", overlay).value);
        data.append("url_column", qs("[data-import-url]", overlay).value);
        data.append("engine", qs("[data-import-engine-select]", overlay).value);
        data.append("replace", qs("[data-import-replace]", overlay).checked ? "1" : "0");
      } else if (kind === "kc4") {
        data.append("mode", qs("[data-import-mode]", overlay).value);
        var group = qs("[data-import-group]", overlay);
        data.append("parent_id", group.parentNode.hidden ? "0" : (group.value || "0"));
        data.append("update_params", qs("[data-import-update]", overlay).checked ? "1" : "0");
        data.append("update_serp", qs("[data-import-update-serp]", overlay).checked ? "1" : "0");
        qsa("[data-import-kc4-group]:checked", overlay).forEach(function (box) {
          data.append("group_ids", box.value);
        });
        qsa("[data-import-engine]", overlay).forEach(function (select) {
          if (!select.value) return;
          data.append(
            "engine_map",
            select.getAttribute("data-import-engine-name") + ":" + select.value
          );
        });
      } else if (kind === "merge") {
        var picked = 0;
        qsa("[data-import-merge-tab]:checked", overlay).forEach(function (box) {
          picked += 1;
          data.append("tabs", box.value);
        });
        if (!picked) {
          message(overlay, "Выберите хотя бы одну вкладку.");
          return;
        }
        data.append("update_params", qs("[data-import-update]", overlay).checked ? "1" : "0");
        data.append("flatten", qs("[data-import-flatten]", overlay).checked ? "1" : "0");
      } else if (kind === "structure") {
        data.append("parent_id", qs("[data-import-group]", overlay).value || "0");
      }
      if (!(qs("[data-import-file-input]", overlay).files || []).length && !pathValue(overlay)) {
        message(overlay, "Выберите файл или укажите путь.");
        return;
      }
      message(overlay, "Импорт…");
      var payload = await api(importPath(), { method: "POST", body: data });
      var text = "";
      if (kind === "params") text = summaryParams(payload);
      if (kind === "serp") text = summarySerp(payload);
      if (kind === "kc4") text = summaryKc4(payload);
      if (kind === "merge") text = summaryMerge(payload);
      if (kind === "structure") text = summaryStructure(payload);
      message(overlay, text);
      setStatus("Импорт завершён. " + text);
      await KA.reloadBothTabs();
    } catch (err) {
      message(overlay, "Ошибка: " + err.message);
    }
  }

  /* --- actions and bindings -------------------------------------------- */

  function openWithPrompt(kind) {
    state.pendingKind = kind;
    state.clear = false;
    qs("[data-import-pre-text]").textContent =
      "При нажатии «Да» фразы левой вкладки будут удалены перед импортом " +
      "и заменены новыми. При нажатии «Нет» новые фразы будут добавлены " +
      "к существующим.";
    KA.openModal("import-pre");
  }

  function bindPrePrompt() {
    qsa("[data-import-pre]").forEach(function (button) {
      button.addEventListener("click", function () {
        state.clear = button.getAttribute("data-import-pre") === "yes";
        qs('[data-modal="import-pre"]').hidden = true;
        openImport(state.pendingKind || "params");
      });
    });
  }

  function bindDialog() {
    qsa("[data-import-inspect]").forEach(function (button) {
      button.addEventListener("click", function () { runInspect(button); });
    });
    qsa("[data-import-run]").forEach(function (button) {
      button.addEventListener("click", function () { runImport(button); });
    });
    qsa("[data-import-file-input]").forEach(function (input) {
      input.addEventListener("change", function () {
        var overlay = input.closest(".ka-overlay");
        if (input.files && input.files[0]) qs("[data-import-path]", overlay).value = input.files[0].name;
      });
    });
  }

  function init() {
    KA.registerAction("import-params", function () { openWithPrompt("params"); });
    KA.registerAction("import-serp", function () { openImport("serp"); });
    KA.registerAction("import-kc4", function () { openImport("kc4"); });
    KA.registerAction("import-merge", function () { openImport("merge"); });
    KA.registerAction("import-structure", function () { openImport("structure"); });
    bindPrePrompt();
    bindDialog();
  }

  init();
})();
