/* Workspace tools: tabs, column manager, palette, flyouts, tool dialogs.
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
  var fmt = KA.fmt;
  var api = KA.api;
  var formData = KA.formData;
  var setStatus = KA.setStatus;

  /* --- tab strip ------------------------------------------------------- */

  function activeTabIndex(tab) {
    var data = state.tabs[tab];
    return (data.tabs || []).findIndex(function (item) {
      return Number(item.id) === Number(data.tabId);
    });
  }

  function switchTab(tab, tabId) {
    var data = state.tabs[tab];
    data.tabId = Number(tabId);
    data.index = Math.max(0, activeTabIndex(tab));
    KA.renderTabStrip(tab);
    KA.loadTree(tab);
  }

  async function createTab(pane) {
    try {
      var created = await api("/api/workspace/tabs", {
        method: "POST", body: formData({ pane: pane })
      });
      var data = state.tabs[pane];
      data.tabId = created.id;
      setStatus("Создана вкладка «" + created.name + "»");
      await KA.loadTree(pane);
    } catch (err) {
      setStatus("Ошибка: " + err.message, true);
    }
  }

  function openTabMenu(x, y, pane, tabId, tabName) {
    KA.showMenu(x, y, [
      {
        label: "Переименовать…",
        disabled: KA.readonly,
        run: function () {
          KA.openPrompt({
            title: "Переименование вкладки",
            label: "Название вкладки",
            value: tabName,
            onConfirm: async function (value) {
              await api("/api/workspace/tabs/" + tabId + "/rename", {
                method: "POST", body: formData({ name: value })
              });
              setStatus("Вкладка переименована в «" + value + "»");
              await KA.loadTree(pane);
              return value;
            }
          });
        }
      },
      {
        label: "Удалить",
        disabled: KA.readonly,
        run: async function () {
          try {
            await api("/api/workspace/tabs/" + tabId + "/delete", { method: "POST" });
            setStatus("Вкладка удалена");
            var data = state.tabs[pane];
            if (Number(data.tabId) === Number(tabId)) data.tabId = null;
            await KA.loadTree(pane);
          } catch (err) {
            setStatus("Ошибка: " + err.message, true);
          }
        }
      }
    ]);
  }

  function bindTabs() {
    qsa("[data-tabstrip]").forEach(function (strip) {
      var pane = strip.dataset.tabstrip;
      strip.addEventListener("click", function (event) {
        var tabButton = event.target.closest(".ka-tab");
        if (tabButton) {
          switchTab(pane, tabButton.dataset.tabId);
          return;
        }
        var action = event.target.closest("[data-tab-action]");
        if (!action) return;
        if (action.dataset.tabAction === "new") {
          createTab(pane);
          return;
        }
        var data = state.tabs[pane];
        var tabs = data.tabs || [];
        var index = activeTabIndex(pane);
        if (action.dataset.tabAction === "prev") index = Math.max(0, index - 1);
        if (action.dataset.tabAction === "next") index = Math.min(tabs.length - 1, index + 1);
        if (tabs[index] && Number(tabs[index].id) !== Number(data.tabId)) {
          switchTab(pane, tabs[index].id);
        }
      });
      strip.addEventListener("contextmenu", function (event) {
        var tabButton = event.target.closest(".ka-tab");
        if (!tabButton) return;
        event.preventDefault();
        openTabMenu(event.clientX, event.clientY, pane, tabButton.dataset.tabId, tabButton.textContent);
      });
    });
  }

  /* --- column quick dropdown ------------------------------------------ */

  function buildColumnDropdown(tab) {
    var list = qs('[data-dropdown-list="columns-' + tab + '"]');
    if (!list) return;
    var data = state.tabs[tab];
    list.textContent = "";
    (data.columns || []).forEach(function (column) {
      var label = el("label", "");
      var input = document.createElement("input");
      input.type = "checkbox";
      input.checked = !!column.visible;
      input.dataset.columnKey = column.key;
      input.addEventListener("change", function () { saveQuickColumns(tab); });
      label.appendChild(input);
      label.appendChild(document.createTextNode(column.label));
      list.appendChild(label);
    });
  }

  async function saveQuickColumns(tab) {
    var data = state.tabs[tab];
    var visible = qsa('[data-dropdown-list="columns-' + tab + '"] input:checked')
      .map(function (input) { return input.dataset.columnKey; });
    try {
      await api("/api/workspace/columns", {
        method: "POST",
        body: formData({ tab: tab, tab_id: data.tabId || "", visible: visible.join(",") })
      });
      await KA.loadColumns(tab);
      KA.renderTab(tab);
      setStatus("Столбцы обновлены");
    } catch (err) {
      setStatus("Ошибка: " + err.message, true);
    }
  }

  function bindDropdowns() {
    qsa("[data-dropdown]").forEach(function (button) {
      button.addEventListener("click", function (event) {
        event.stopPropagation();
        var host = button.closest(".ka-dropdown");
        var open = host.classList.contains("open");
        qsa(".ka-dropdown").forEach(function (item) { item.classList.remove("open"); });
        if (!open) host.classList.add("open");
        var name = button.dataset.dropdown;
        if (name.indexOf("columns-") === 0) buildColumnDropdown(name.replace("columns-", ""));
        if (name.indexOf("palette-") === 0) buildPalette(name.replace("palette-", ""));
      });
    });
  }

  /* --- palette --------------------------------------------------------- */

  function buildPalette(tab) {
    var list = qs('[data-dropdown-list="palette-' + tab + '"]');
    if (!list) return;
    list.textContent = "";
    var none = el("button", "ka-swatch none");
    none.type = "button";
    none.title = "Без заливки";
    none.addEventListener("click", function () { applyPaletteColor(-1); });
    list.appendChild(none);
    state.palette.forEach(function (color, index) {
      var swatch = el("button", "ka-swatch");
      swatch.type = "button";
      swatch.style.background = color;
      swatch.title = "Цвет " + (index + 1);
      swatch.addEventListener("click", function () { applyPaletteColor(index + 1); });
      list.appendChild(swatch);
    });
  }

  function applyPaletteColor(color) {
    if (!state.multi.length) {
      setStatus("Сначала выберите строки", true);
      return;
    }
    var entries = state.multi.slice();
    (async function () {
      try {
        for (var i = 0; i < entries.length; i += 1) {
          var entry = entries[i];
          var kind = entry.kind === "group"
            ? (entry.tab === "clusters" ? "cluster" : "result")
            : (entry.tab === "clusters" ? "phrase" : "result");
          var id = entry.kind === "group" ? entry.id
            : (entry.tab === "results" ? entry.id : (entry.payload.phrase_id || entry.id));
          await api("/api/workspace/color", {
            method: "POST", body: formData({ kind: kind, id: id, color: color })
          });
        }
        setStatus(color < 0 ? "Заливка снята" : "Цвет заливки применён");
        await KA.reloadBothTabs();
      } catch (err) {
        setStatus("Ошибка: " + err.message, true);
      }
    })();
  }

  /* --- column manager dialog ------------------------------------------ */

  var columnsPane = "clusters";

  // Оракул 3.x: розовая плашка в «Управлении столбцами» — системные столбцы.
  var SYSTEM_COLUMN_KEYS = [
    "CountItems", "Comment", "GeoMatchesYandex", "GeoMatchesGoogle",
    "CntMainPage", "RelevantPage"
  ];

  function fillColumnTabs() {
    var select = qs("[data-columns-tab]");
    if (!select) return;
    select.textContent = "";
    (state.tabs[columnsPane].tabs || []).forEach(function (tab) {
      var option = el("option", "", tab.name || "Вкладка");
      option.value = String(tab.id);
      select.appendChild(option);
    });
  }

  async function loadColumnChecklist() {
    var list = qs("[data-columns-list]");
    var select = qs("[data-columns-tab]");
    if (!list) return;
    list.textContent = "";
    var tabId = select && select.value ? Number(select.value) : state.tabs[columnsPane].tabId;
    try {
      var payload = await api(
        "/api/workspace/columns?tab=" + encodeURIComponent(columnsPane) +
        (tabId ? "&tab_id=" + encodeURIComponent(tabId) : "")
      );
      (payload.columns || []).forEach(function (column) {
        var label = el("label", "");
        // Оракул: системные столбцы подсвечены розовым блоком в менеджере
        // (кол-во, URL/Комментарий, Я-Geo, G-Geo, Гл-х, Релевантная).
        if (SYSTEM_COLUMN_KEYS.indexOf(column.key) !== -1) {
          label.classList.add("ka-columns-system");
        }
        var input = document.createElement("input");
        input.type = "checkbox";
        input.checked = !!column.visible;
        input.value = column.key;
        label.appendChild(input);
        label.appendChild(document.createTextNode(column.label));
        list.appendChild(label);
      });
    } catch (err) {
      list.appendChild(el("div", "ka-empty", "Не удалось загрузить столбцы: " + err.message));
    }
  }

  /* --- создание колонки сбора позиций --------------------------------- */

  // Google geotarget ids are not Yandex region ids.  Values from the oracle
  // region tree screenshot (Afghanistan 2004 … Botswana 2072) are confirmed;
  // the rest of the directory is deliberately not invented.
  var googleRegions = [
    { id: 2004, name: "Afghanistan" },
    { id: 2008, name: "Albania" },
    { id: 2012, name: "Algeria" },
    { id: 2016, name: "American Samoa" },
    { id: 2020, name: "Andorra" },
    { id: 2024, name: "Angola" },
    { id: 2660, name: "Anguilla" },
    { id: 2010, name: "Antarctica" },
    { id: 2028, name: "Antigua and Barbuda" },
    { id: 2032, name: "Argentina" },
    { id: 2051, name: "Armenia" },
    { id: 2533, name: "Aruba" },
    { id: 2036, name: "Australia" },
    { id: 2040, name: "Austria" },
    { id: 2031, name: "Azerbaijan" },
    { id: 2048, name: "Bahrain" },
    { id: 2050, name: "Bangladesh" },
    { id: 2052, name: "Barbados" },
    { id: 2112, name: "Belarus" },
    { id: 2056, name: "Belgium" },
    { id: 2084, name: "Belize" },
    { id: 2204, name: "Benin" },
    { id: 2060, name: "Bermuda" },
    { id: 2064, name: "Bhutan" },
    { id: 2068, name: "Bolivia" },
    { id: 2070, name: "Bosnia and Herzegovina" },
    { id: 2072, name: "Botswana" },
    {
      id: 2643,
      name: "Russia",
      children: [{ id: 1011969, name: "Moscow" }]
    }
  ];
  // Полный каталог Google geotargets из KeyAssort.exe (53635 строк
  // id;name;parent).  Грузится лениво при первом открытии диалога регионов;
  // статический список выше остаётся для коротких подписей и фолбэка.
  var googleRegionsFull = null;
  var googleRegionsLoading = null;
  var googleRegionIndex = null;

  function buildGoogleRegionTree(rows) {
    var nodes = new Map();
    rows.forEach(function (row) {
      nodes.set(Number(row[0]), {
        id: Number(row[0]), name: String(row[1]), children: []
      });
    });
    googleRegionIndex = nodes;
    var roots = [];
    rows.forEach(function (row) {
      var node = nodes.get(Number(row[0]));
      var parent = nodes.get(Number(row[2]));
      if (parent) parent.children.push(node);
      else roots.push(node);
    });
    function sortTree(items) {
      items.sort(function (a, b) {
        return a.name.localeCompare(b.name, "en");
      });
      items.forEach(function (item) { sortTree(item.children); });
    }
    sortTree(roots);
    return roots;
  }

  function ensureGoogleRegions() {
    if (googleRegionsFull) return Promise.resolve(googleRegionsFull);
    if (googleRegionsLoading) return googleRegionsLoading;
    googleRegionsLoading = fetch("/static/google-regions.json")
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        return response.json();
      })
      .then(function (rows) {
        googleRegionsFull = buildGoogleRegionTree(rows || []);
        // Шапки уже могли отрисоваться с `G()`: обновляем после каталога.
        if (KA.renderHead) {
          KA.renderHead("clusters");
          KA.renderHead("results");
        }
        return googleRegionsFull;
      })
      .catch(function () {
        // Файл не отдан — остаёмся на курируемом списке, не пустой диалог.
        return googleRegions;
      });
    return googleRegionsLoading;
  }

  var yandexRegions = window.KA_YANDEX_REGIONS || [
    { id: 213, name: "Москва" },
    { id: 2, name: "Санкт-Петербург" }
  ];
  var pickedRegion = { id: 0, name: "" };
  var expandedRegionCountries = {};

  function positionSource() {
    var source = qs('[data-modal="position-column"] input[name="position-source"]:checked');
    return source ? source.value : "google";
  }

  function regionCatalog() {
    if (positionSource() === "google" && googleRegionsFull) {
      return googleRegionsFull;
    }
    return positionSource() === "google" ? googleRegions : yandexRegions;
  }

  function findRegion(regions, id) {
    for (var i = 0; i < regions.length; i += 1) {
      if (Number(regions[i].id) === Number(id)) return regions[i];
      if (regions[i].children) {
        var child = findRegion(regions[i].children, id);
        if (child) return child;
      }
    }
    return null;
  }

  function findRegionAnywhere(id) {
    if (googleRegionIndex && googleRegionIndex.has(Number(id))) {
      return googleRegionIndex.get(Number(id));
    }
    return findRegion(googleRegions, id) || findRegion(yandexRegions, id);
  }

  function regionName(id) {
    var found = findRegionAnywhere(id);
    return found ? found.name : (Number(id) ? "ID " + id : "—");
  }

  // Оракул 3.2.5: заголовок столбца позиций короткий — `G(Moscow)` для
  // Google, `Y(Москва)` для Yandex.  Без региона — `G()`/`Y()`, как
  // ParamName в БД после создания колонки.
  function positionShortLabel(column) {
    var parsing = Number(column && column.parsing_type);
    if (parsing !== 1 && parsing !== 2) parsing = 0;
    var id = column && column.region_id;
    var found;
    if (parsing === 0) {
      found = googleRegionIndex && googleRegionIndex.get(Number(id));
      if (!found) found = findRegion(googleRegions, id);
    } else {
      found = findRegion(yandexRegions, id);
    }
    // Google хранит `Moscow,Moscow,Russia`; в шапке оракула только город.
    var name = found ? String(found.name).split(",")[0].trim() : "";
    return (parsing === 0 ? "G" : "Y") + "(" + name + ")";
  }

  KA.positionShortLabel = positionShortLabel;
  // workspace.js мог отрисовать шапку до загрузки этого файла; перерисовываем,
  // чтобы короткие подписи применились и при мгновенном ответе из кеша.
  if (KA.renderHead) {
    KA.renderHead("clusters");
    KA.renderHead("results");
  }

  function resetRegionSelection() {
    qs("[data-position-region-id]").value = "0";
    qs("[data-position-region-name]").textContent = "";
    pickedRegion = { id: 0, name: "" };
  }

  // ILSpy: DevicesYandexXMLEnum = { desktop = 0, mobile = 2 } — у Yandex XML
  // нет tablet; Google и живой Yandex — desktop/tablet/mobile.
  function syncPositionDevices() {
    var select = qs("[data-position-device]");
    if (!select) return;
    var xml = positionSource() === "yandex_xml";
    var devices = xml
      ? [{ value: "0", label: "desktop" }, { value: "2", label: "mobile" }]
      : [
        { value: "0", label: "desktop" },
        { value: "1", label: "tablet" },
        { value: "2", label: "mobile" }
      ];
    var current = select.value;
    select.textContent = "";
    devices.forEach(function (device) {
      var option = el("option", "", device.label);
      option.value = device.value;
      select.appendChild(option);
    });
    select.value = devices.some(function (device) {
      return device.value === current;
    }) ? current : "0";
  }

  // Полные списки из KeyAssort.exe: 189 доменов и 44 языка (+ «-»).
  function fillPositionCatalogs() {
    var domain = qs("[data-position-domain]");
    if (domain && window.KA_GOOGLE_DOMAINS) {
      var current = domain.value;
      domain.textContent = "";
      window.KA_GOOGLE_DOMAINS.forEach(function (value) {
        var option = el("option", "", value);
        option.value = value;
        domain.appendChild(option);
      });
      domain.value = window.KA_GOOGLE_DOMAINS.indexOf(current) !== -1
        ? current : ".com";
    }
    var language = qs("[data-position-language]");
    if (language && window.KA_LANGUAGES) {
      var selected = language.value;
      var selectedCode = "";
      language.textContent = "";
      window.KA_LANGUAGES.forEach(function (item) {
        var option = el("option", "", item[1]);
        option.value = item[0];
        language.appendChild(option);
        if (item[0] === selected || item[1] === selected) selectedCode = item[0];
      });
      language.value = selectedCode || "-";
    }
  }

  function resetPositionColumnDialog() {
    qs('[data-modal="position-column"] input[name="position-source"][value="google"]').checked = true;
    qs("[data-position-url]").value = "";
    qs("[data-position-subdomain]").checked = false;
    qs("[data-position-scope]").value = "0";
    qs("[data-position-top]").value = "10";
    fillPositionCatalogs();
    qs("[data-position-domain]").value = ".com";
    qs("[data-position-language]").value = "-";
    syncPositionDevices();
    qs("[data-position-device]").value = "0";
    qs("[data-position-result]").textContent = "";
    expandedRegionCountries = {};
    resetRegionSelection();
  }

  function openPositionColumnDialog() {
    resetPositionColumnDialog();
    KA.openModal("position-column");
  }

  function regionRow(region, depth) {
    var row = el("div", "ka-region-row");
    row.dataset.regionId = String(region.id);
    var name = el("span", "ka-region-name");
    name.style.paddingLeft = (depth * 18) + "px";
    var children = region.children || [];
    if (children.length) {
      var toggle = el("button", "ka-region-toggle",
        expandedRegionCountries[region.id] ? "−" : "+");
      toggle.type = "button";
      toggle.setAttribute("aria-label", expandedRegionCountries[region.id] ? "Свернуть" : "Раскрыть");
      toggle.addEventListener("click", function (event) {
        event.stopPropagation();
        expandedRegionCountries[region.id] = !expandedRegionCountries[region.id];
        renderRegionRows();
      });
      name.appendChild(toggle);
    } else {
      name.appendChild(el("span", "ka-region-toggle-space", ""));
    }
    name.appendChild(el("span", "", region.name));
    row.appendChild(name);
    row.appendChild(el("span", "", String(region.id)));
    if (region.id === pickedRegion.id) row.classList.add("active");
    row.addEventListener("click", function () {
      pickedRegion = { id: region.id, name: region.name };
      qsa(".ka-region-row").forEach(function (item) {
        item.classList.toggle("active", item === row);
      });
    });
    row.addEventListener("dblclick", function () {
      pickedRegion = { id: region.id, name: region.name };
      applyPickedRegion();
    });
    return row;
  }

  function regionMatches(region, search) {
    return String(region.id).indexOf(search) !== -1 ||
      region.name.toLowerCase().indexOf(search) !== -1;
  }

  function appendRegionTree(list, region, depth) {
    list.appendChild(regionRow(region, depth));
    if (!expandedRegionCountries[region.id]) return;
    (region.children || []).forEach(function (child) {
      appendRegionTree(list, child, depth + 1);
    });
  }

  function collectRegionMatches(regions, search, out, limit) {
    for (var i = 0; i < regions.length && out.length < limit; i += 1) {
      var region = regions[i];
      if (regionMatches(region, search)) out.push(region);
      if (region.children && region.children.length) {
        collectRegionMatches(region.children, search, out, limit);
      }
    }
  }

  function renderRegionRows() {
    var list = qs("[data-region-list]");
    var search = (qs("[data-region-search]").value || "").trim().toLowerCase();
    list.textContent = "";
    var regions = regionCatalog();
    if (search) {
      // Поиск по полному каталогу: плоский срез совпадений, не дерево.
      var matches = [];
      collectRegionMatches(regions, search, matches, 300);
      matches.forEach(function (region) { list.appendChild(regionRow(region, 0)); });
    } else {
      regions.forEach(function (region) { appendRegionTree(list, region, 0); });
    }
    if (!list.children.length) list.appendChild(el("div", "ka-empty", "Регионы не найдены."));
  }

  async function openRegionsDialog() {
    // Google-каталог 53k строк не тянем на старте: только по открытию.
    if (positionSource() === "google") await ensureGoogleRegions();
    var current = Number(qs("[data-position-region-id]").value) || 0;
    var found = findRegion(regionCatalog(), current);
    pickedRegion = { id: current, name: found ? found.name : "" };
    qs("[data-region-search]").value = "";
    renderRegionRows();
    KA.openModal("regions");
  }

  function applyPickedRegion() {
    qs("[data-position-region-id]").value = String(pickedRegion.id);
    qs("[data-position-region-name]").textContent = pickedRegion.name || regionName(pickedRegion.id);
    qs('[data-modal="regions"]').hidden = true;
  }

  async function savePositionColumn() {
    var source = qs('[data-modal="position-column"] input[name="position-source"]:checked');
    var url = qs("[data-position-url]").value.trim();
    var hint = qs("[data-position-result]");
    if (!url) {
      hint.textContent = "Укажите URL сайта";
      qs("[data-position-url]").focus();
      return;
    }
    try {
      var payload = await api("/api/workspace/positions/columns", {
        method: "POST",
        body: formData({
          source: source ? source.value : "google",
          url: url,
          subdomain: qs("[data-position-subdomain]").checked ? "1" : "0",
          top: qs("[data-position-top]").value,
          google_domain: qs("[data-position-domain]").value,
          url_match_mode: qs("[data-position-scope]").value,
          region_id: qs("[data-position-region-id]").value || "0",
          language: qs("[data-position-language]").value,
          device: qs("[data-position-device]").value
        })
      });
      qs('[data-modal="position-column"]').hidden = true;
      qs('[data-modal="columns"]').hidden = true;
      setStatus("Создан столбец позиций: " + (payload.label || payload.name || ""));
      document.dispatchEvent(new CustomEvent("ka:position-column-created"));
      await KA.reloadBothTabs();
    } catch (err) {
      hint.textContent = err.message;
    }
  }

  function openColumnsDialog() {
    columnsPane = KA.currentTab();
    qsa('input[name="columns-pane"]').forEach(function (input) {
      input.checked = input.value === columnsPane;
    });
    var action = qs("[data-columns-action]");
    if (action) action.value = "toggle";
    fillColumnTabs();
    loadColumnChecklist();
    KA.openModal("columns");
  }

  async function saveColumnsDialog() {
    var action = qs("[data-columns-action]");
    if (action && action.value === "add-position") {
      openPositionColumnDialog();
      return;
    }
    var select = qs("[data-columns-tab]");
    var tabId = select && select.value ? Number(select.value) : state.tabs[columnsPane].tabId;
    var keys = qsa("[data-columns-list] input:checked").map(function (input) { return input.value; });
    try {
      await api("/api/workspace/columns", {
        method: "POST",
        body: formData({ tab: columnsPane, tab_id: tabId || "", visible: keys.join(",") })
      });
      qs('[data-modal="columns"]').hidden = true;
      setStatus("Столбцы применены");
      await KA.loadTree(columnsPane, { keepSelection: true });
    } catch (err) {
      setStatus("Ошибка: " + err.message, true);
    }
  }

  /* --- settings dialog ------------------------------------------------- */

  function fillSettings() {
    var settings = state.settings;
    qsa("[data-setting]").forEach(function (input) {
      var key = input.dataset.setting;
      if (!(key in settings)) return;
      if (input.type === "checkbox") input.checked = !!settings[key];
      else if (input.type === "radio") input.checked = String(input.value) === String(settings[key]);
      else input.value = settings[key];
    });
    var editor = qs("[data-palette-editor]");
    if (editor) {
      editor.textContent = "";
      state.palette.forEach(function (color, index) {
        var input = document.createElement("input");
        input.type = "color";
        input.value = color;
        input.dataset.paletteIndex = String(index);
        input.addEventListener("input", function () {
          state.palette[index] = input.value;
          localStorage.setItem("ka.palette", JSON.stringify(state.palette));
        });
        editor.appendChild(input);
      });
    }
    var weekdays = qs("[data-weekdays]");
    if (weekdays) {
      weekdays.textContent = "";
      ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        .forEach(function (day, index) {
          var label = el("label", "ka-check");
          var input = document.createElement("input");
          input.type = "checkbox";
          input.dataset.weekday = day;
          input.checked = (settings.weekdays || []).indexOf(day) !== -1;
          label.appendChild(input);
          label.appendChild(document.createTextNode(["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"][index]));
          weekdays.appendChild(label);
        });
    }
    fillAutoCheckTabSelect();
    fillAutoCheckColumns();
  }

  function fillAutoCheckTabSelect() {
    var select = qs("[data-autocheck-tab]");
    if (!select) return;
    var tabs = state.settings.autoTabs || [];
    var current = Number(state.settings.autoTabId || 0);
    select.textContent = "";
    tabs.forEach(function (tab) {
      var option = el("option", "", tab.name || ("Вкладка " + tab.id));
      option.value = String(tab.id);
      select.appendChild(option);
    });
    if (!tabs.length) return;
    var known = tabs.some(function (tab) { return Number(tab.id) === current; });
    select.value = String(known ? current : tabs[0].id);
    state.settings.autoTabId = Number(select.value);
  }

  function fillAutoCheckColumns() {
    var host = qs("[data-autocheck-columns]");
    if (!host) return;
    host.textContent = "";
    var available = state.settings.autoColumnsAvailable || [];
    var selections = state.settings.autoTabSelections || {};
    var tabId = Number(state.settings.autoTabId || 0);
    var selected = selections[tabId] || state.settings.autoColumns || [];
    if (!available.length) {
      host.appendChild(el("span", "ka-hint", "В проекте нет столбцов позиций."));
      return;
    }
    available.forEach(function (name) {
      var label = el("label", "");
      var input = document.createElement("input");
      input.type = "checkbox";
      input.dataset.autocheckColumn = name;
      input.checked = selected.indexOf(name) !== -1;
      label.appendChild(input);
      label.appendChild(document.createTextNode(name));
      host.appendChild(label);
    });
  }

  function renderAutoCheckStatus(schedule) {
    var node = qs("[data-autocheck-status]");
    if (!node) return;
    var parts = [];
    if (schedule && schedule.reason) parts.push(schedule.reason);
    if (schedule && schedule.due) parts.push("Расписание позволяет проверку сейчас.");
    if (schedule && schedule.next_run) {
      parts.push("Следующий запуск: " + String(schedule.next_run).replace("T", " "));
    }
    node.textContent = parts.length ? parts.join(" · ") : "Автопроверка не запланирована.";
  }

  async function loadServerSettings() {
    try {
      var payload = await api("/api/workspace/settings");
      var clustering = payload.clustering || {};
      state.settings.clusterMode = clustering.mode || state.settings.clusterMode;
      state.settings.clusterStrength = clustering.strength || state.settings.clusterStrength;
      state.settings.clusterTop = clustering.top_n || state.settings.clusterTop;
      state.settings.clusterMigration = clustering.migration !== false;
      state.settings.clusterSite = !!clustering.site_clustering;
      state.settings.clusterExtendSemantic = !!clustering.extend_semantic;
      state.settings.clusterMarkers = !!clustering.use_markers;
      state.settings.excludeYandexServices = !!clustering.exclude_yandex_services;
      state.settings.excludeMainPages = !!clustering.exclude_main_pages;
      state.settings.excludeNps = !!clustering.exclude_nps;
      state.settings.excludeSpectr = !!clustering.exclude_spectr;
      state.settings.excludeNewResults = !!clustering.exclude_new_results;
      state.settings.excludeListUrls = !!clustering.exclude_list_urls;
      state.settings.customUrls = clustering.custom_urls || "";
      // The ribbon spinner is the «сила по умолчанию»; keep it in sync with
      // the stored project value so the clustering dialog opens with it.
      var spinner = qs("[data-strength-spinner]");
      if (spinner) spinner.value = String(state.settings.clusterStrength);
      var props = payload.properties || {};
      state.settings.relevantPage = props.URLRelevantPage || state.settings.relevantPage;
      state.settings.xmlriverUrl = props["OSS.XmlRiverUrl"] || state.settings.xmlriverUrl;
      state.settings.autoCollect = props.AutoCollectEnabled === "1";
      if (props.AutoCollectTimeStart) {
        var match = String(props.AutoCollectTimeStart).match(/(\d{2}:\d{2})/);
        if (match) state.settings.autoCollectTime = match[1];
      }
      state.settings.weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        .filter(function (day) { return props["AutoCollect" + day] === "1"; });
      var auto = payload.autocheck || {};
      var autoSettings = auto.settings || {};
      state.settings.autoCollect = !!autoSettings.enabled;
      state.settings.autoCollectTime =
        autoSettings.time || state.settings.autoCollectTime;
      state.settings.weekdays = autoSettings.weekdays || state.settings.weekdays;
      state.settings.autoColumns = autoSettings.columns || [];
      state.settings.autoColumnsAvailable = auto.available_columns || [];
      state.settings.autoTabs = auto.tabs || [];
      state.settings.autoTabSelections = {};
      state.settings.autoTabs.forEach(function (tab) {
        state.settings.autoTabSelections[Number(tab.id)] = tab.columns || [];
      });
      state.settings.autoTabId = Number(autoSettings.tab_id || 0) ||
        (state.settings.autoTabs[0] && Number(state.settings.autoTabs[0].id)) || 0;
      state.settings.autoCheckSchedule = auto.schedule || {};
      renderAutoCheckStatus(auto.schedule || {});
      fillAutoCheckTabSelect();
      var proxy = payload.proxy || {};
      qsa("[data-proxy-count]").forEach(function (node) {
        node.textContent = String(proxy.count || 0);
      });
      qsa("[data-proxy-value]").forEach(function (node) {
        node.textContent = proxy.count
          ? "Без прокси (пул SettingsDB не используется)"
          : "Без прокси";
      });
    } catch (err) {
      /* keep local settings */
    }
  }

  function syncExportLinks() {
    var top = Number(state.settings.exportTop) || 100;
    qsa('a[href^="/export.csv"]').forEach(function (link) {
      link.href = "/export.csv?top=" + encodeURIComponent(top);
    });
  }

  async function loadBalance() {
    var node = qs("[data-balance]");
    if (!node) return;
    try {
      var payload = await api("/api/workspace/balance");
      if (payload && typeof payload.balance === "number") {
        node.textContent = "Баланс XMLRiver: " + payload.balance.toFixed(2) + " ₽";
      }
    } catch (err) {
      /* keep the placeholder when offline or unconfigured */
    }
  }

  async function openSettingsDialog() {
    await loadServerSettings();
    fillSettings();
    syncExportLinks();
    KA.openModal("settings");
  }

  async function saveSettingsDialog() {
    var values = {};
    qsa("[data-setting]").forEach(function (input) {
      var key = input.dataset.setting;
      if (input.type === "checkbox") values[key] = input.checked;
      else if (input.type === "radio") {
        if (input.checked) values[key] = input.value;
        else if (!(key in values)) values[key] = state.settings[key];
      } else if (input.type === "number") values[key] = Number(input.value) || 0;
      else values[key] = input.value;
    });
    var weekdays = qsa("[data-weekday]:checked").map(function (input) { return input.dataset.weekday; });
    values.weekdays = weekdays;
    var autoTabId = Number(state.settings.autoTabId || 0);
    var autoColumns = qsa("[data-autocheck-column]:checked")
      .map(function (input) { return input.dataset.autocheckColumn; });
    state.settings.autoColumns = autoColumns;
    if (autoTabId && state.settings.autoTabSelections) {
      state.settings.autoTabSelections[autoTabId] = autoColumns;
    }
    Object.assign(state.settings, values);
    KA.saveSettings();
    KA.applyTooltips();
    var spinner = qs("[data-strength-spinner]");
    if (spinner) spinner.value = String(state.settings.clusterStrength);
    try {
      await api("/api/workspace/settings", {
        method: "POST",
        body: formData({
          mode: state.settings.clusterMode,
          strength: state.settings.clusterStrength,
          top_n: state.settings.clusterTop,
          migration: state.settings.clusterMigration ? "1" : "0",
          site_clustering: state.settings.clusterSite ? "1" : "0",
          extend_semantic: state.settings.clusterExtendSemantic ? "1" : "0",
          use_markers: state.settings.clusterMarkers ? "1" : "0",
          exclude_yandex_services: state.settings.excludeYandexServices ? "1" : "0",
          exclude_main_pages: state.settings.excludeMainPages ? "1" : "0",
          exclude_nps: state.settings.excludeNps ? "1" : "0",
          exclude_spectr: state.settings.excludeSpectr ? "1" : "0",
          exclude_new_results: state.settings.excludeNewResults ? "1" : "0",
          exclude_list_urls: state.settings.excludeListUrls ? "1" : "0",
          custom_urls: state.settings.customUrls || "",
          relevant_page: state.settings.relevantPage || "",
          xmlriver_url: state.settings.xmlriverUrl || "",
          auto_collect: state.settings.autoCollect ? "1" : "0",
          auto_time: state.settings.autoCollectTime || "00:00",
          weekdays: weekdays.join(","),
          auto_columns: autoColumns.join(","),
          auto_tab_id: String(autoTabId || "")
        })
      });
      qs('[data-modal="settings"]').hidden = true;
      syncExportLinks();
      await loadServerSettings();
      setStatus("Настройки сохранены");
    } catch (err) {
      setStatus("Ошибка: " + err.message, true);
    }
  }

  async function runAutoCheck() {
    try {
      setStatus("Автопроверка позиций…");
      var payload = await api("/api/workspace/autocheck/run", {
        method: "POST",
        body: formData({})
      });
      setStatus(
        "Автопроверка: записей " + (payload.written || 0) +
        ", фраз " + (payload.phrases || 0)
      );
      await loadServerSettings();
    } catch (err) {
      setStatus("Автопроверка: " + err.message, true);
    }
  }

  /* --- collect / geo / compare / log / positions ---------------------- */

  var collectContext = { kind: "suggestions", engine: "google" };
  var collectController = null;
  var activeCollectStatusId = null;
  var collectPrefs = null;

  function cancelCollect() {
    var statusId = activeCollectStatusId;
    if (statusId) {
      // Клиентский abort не останавливает серверный цикл — просим сервер.
      api("/api/workspace/collect/cancel", {
        method: "POST",
        body: formData({ status_id: statusId })
      }).catch(function () { /* уже завершился */ });
    }
    if (collectController) collectController.abort();
  }

  async function loadEngineState() {
    try {
      var payload = await api("/api/workspace/engine");
      collectPrefs = payload.collect || null;
      if (payload.engine && payload.engine !== state.engine) {
        KA.setEngine(payload.engine);
      }
      return payload;
    } catch (err) {
      return null;
    }
  }

  function collectPrefsFor(engine) {
    var prefs = collectPrefs && collectPrefs[engine];
    return prefs || {
      top_n: state.settings.collectTop || 20,
      region: state.settings.collectRegion || "-1"
    };
  }

  async function collectStatusText(statusId) {
    try {
      var payload = await api(
        "/api/workspace/collect/status?status_id=" + encodeURIComponent(statusId)
      );
      if (payload && payload.total) {
        return "Обработано " + (payload.processed || 0) + " из " + payload.total + ".";
      }
    } catch (err) {
      /* статус недоступен — не мешаем сообщению об ошибке */
    }
    return "";
  }

  var collectProgressTimer = null;
  var collectProgressHideTimer = null;
  var collectProgressToken = 0;

  function updateCollectProgress(payload) {
    var panel = qs("[data-collect-progress]");
    if (!panel) return;
    var text = qs("[data-collect-progress-text]");
    var pct = qs("[data-collect-progress-pct]");
    var phrase = qs("[data-collect-progress-phrase]");
    var fill = qs("[data-collect-progress-fill]");
    var total = Number(payload.total || 0);
    var processed = Number(payload.processed || 0);
    if (payload.state === "error") {
      text.textContent = "Сбор выдачи: ошибка";
      pct.textContent = "";
      phrase.textContent = payload.message || "";
      fill.classList.remove("ka-indeterminate");
      return;
    }
    if (payload.state === "done") {
      text.textContent = "Сбор выдачи завершён: " + processed +
        (total ? " из " + total : "");
      pct.textContent = "100%";
      phrase.textContent = "";
      fill.classList.remove("ka-indeterminate");
      fill.style.width = "100%";
      return;
    }
    if (total > 0) {
      var percent = Math.round(processed * 100 / total);
      text.textContent = "Сбор выдачи: " + processed + " из " + total;
      pct.textContent = percent + "%";
      fill.classList.remove("ka-indeterminate");
      fill.style.width = percent + "%";
    } else {
      text.textContent = "Сбор выдачи: ищем недособранные фразы…";
      pct.textContent = "";
      fill.classList.add("ka-indeterminate");
    }
    phrase.textContent = payload.phrase || "";
    setStatus(text.textContent);
  }

  function startCollectProgress(statusId) {
    var panel = qs("[data-collect-progress]");
    if (!panel) return;
    if (collectProgressTimer) clearInterval(collectProgressTimer);
    if (collectProgressHideTimer) clearTimeout(collectProgressHideTimer);
    var token = ++collectProgressToken;
    panel.hidden = false;
    var fill = qs("[data-collect-progress-fill]");
    fill.style.width = "0";
    fill.classList.add("ka-indeterminate");
    qs("[data-collect-progress-text]").textContent = "Сбор выдачи: подготовка…";
    qs("[data-collect-progress-pct]").textContent = "";
    qs("[data-collect-progress-phrase]").textContent = "";
    async function tick() {
      if (token !== collectProgressToken) return;
      try {
        var payload = await api(
          "/api/workspace/collect/status?status_id=" + encodeURIComponent(statusId)
        );
        if (token !== collectProgressToken) return;
        updateCollectProgress(payload || {});
        if (payload && (payload.state === "done" || payload.state === "error")) {
          clearInterval(collectProgressTimer);
          collectProgressTimer = null;
        }
      } catch (err) {
        /* следующий тик повторит запрос */
      }
    }
    tick();
    collectProgressTimer = setInterval(tick, 600);
  }

  function finishCollectProgress(text, isError) {
    collectProgressToken += 1;
    if (collectProgressTimer) {
      clearInterval(collectProgressTimer);
      collectProgressTimer = null;
    }
    var panel = qs("[data-collect-progress]");
    if (!panel) return;
    if (text) {
      qs("[data-collect-progress-text]").textContent = text;
      qs("[data-collect-progress-phrase]").textContent = "";
      qs("[data-collect-progress-pct]").textContent = "";
    }
    var fill = qs("[data-collect-progress-fill]");
    if (fill) {
      fill.classList.remove("ka-indeterminate");
      if (!isError) fill.style.width = "100%";
    }
    if (collectProgressHideTimer) clearTimeout(collectProgressHideTimer);
    collectProgressHideTimer = setTimeout(function () {
      var node = qs("[data-collect-progress]");
      if (node) node.hidden = true;
    }, isError ? 8000 : 3000);
  }

  function selectedPhraseIds() {
    return KA.selectedEntries("phrase").map(function (entry) {
      return entry.tab === "clusters" ? entry.phraseId : (entry.payload.phrase_id || 0);
    }).filter(Boolean);
  }

  function selectedPhraseIdsFor(scope) {
    return KA.selectedEntries("phrase").filter(function (entry) {
      if (scope === "both") return true;
      return entry.tab === (scope === "left" ? "clusters" : "results");
    }).map(function (entry) {
      return entry.tab === "clusters" ? entry.phraseId : (entry.payload.phrase_id || 0);
    }).filter(Boolean);
  }

  function markedGroupIds() {
    var groups = { clusters: [], results: [] };
    KA.selectedEntries("group").forEach(function (entry) {
      if (groups[entry.tab]) groups[entry.tab].push(Number(entry.id));
    });
    return groups;
  }

  function engineText(engine) {
    return engine === "yandex" ? "Yandex" : "Google";
  }

  function collectCountersText() {
    var left = state.tabs.clusters.stats || {};
    var right = state.tabs.results.stats || {};
    return "Поисковая система: " + engineText(collectContext.engine) +
      ". Собрано данных: слева " + fmt(left.collected || 0) + " из " + fmt(left.phrases || 0) +
      ", справа " + fmt(right.collected || 0) + " из " + fmt(right.phrases || 0) + ".";
  }

  function updateCollectHint(ids) {
    if (collectContext.kind !== "serp") return;
    var scope = qs("[data-collect-scope]").value;
    var hint = qs("[data-collect-hint]");
    if (scope === "selected") {
      hint.textContent = ids.length
        ? "Выбрано фраз: " + ids.length + ". Источник: XMLRiver."
        : "Выберите фразы в панели или введите запрос. Источник: XMLRiver.";
    } else {
      hint.textContent = "Сбор по панели «" + qs("[data-collect-scope]").selectedOptions[0].textContent +
        "». Источник: XMLRiver.";
    }
  }

  /* Окно «Сбор поисковых подсказок»: 3 вкладки + перебор (3.1/3.2). */
  function tipsChecked(attr) {
    return qsa("input[" + attr + "]:checked").map(function (node) {
      return node.getAttribute(attr);
    });
  }

  var tipsTargetTabId = 0;

  function renderTipsTargetTabs() {
    var host = qs("[data-tips-target-tabs]");
    if (!host) return;
    host.textContent = "";
    var data = state.tabs.clusters || {};
    var tabs = data.tabs || [];
    if (!Number(tipsTargetTabId)) tipsTargetTabId = Number(data.tabId) || 0;
    tabs.forEach(function (item) {
      var button = el("button", "ka-topics-engine", item.name || "Вкладка");
      button.type = "button";
      button.dataset.tipsTarget = String(item.id);
      button.setAttribute("role", "tab");
      var active = Number(item.id) === Number(tipsTargetTabId);
      button.classList.toggle("active", active);
      button.setAttribute("aria-selected", active ? "true" : "false");
      host.appendChild(button);
    });
  }

  function openTips(engine) {
    collectContext = { kind: "suggestions", engine: engine || state.engine };
    var title = qs("[data-tips-title]");
    if (title) {
      title.textContent = "Сбор поисковых подсказок " + engineText(collectContext.engine);
    }
    tipsTargetTabId = Number(KA.currentTabId ? KA.currentTabId() : 0) || 0;
    renderTipsTargetTabs();
    var area = qs("[data-tips-phrases]");
    if (area) {
      area.value = KA.selectedEntries("phrase").map(function (entry) {
        return entry.text;
      }).join("\n");
    }
    var picker = qs("[data-tips-region-picker]");
    if (picker) picker.hidden = true;
    var result = qs("[data-tips-result]");
    if (result) result.textContent = "";
    KA.openModal("tips");
  }

  async function runTipsCollect() {
    var result = qs("[data-tips-result]");
    var button = qs('[data-confirm="tips"]');
    var phrases = qs("[data-tips-phrases]").value.split(/\r?\n/).map(function (line) {
      return line.trim();
    }).filter(Boolean);
    if (!phrases.length) {
      result.textContent = "Введите фразы — по одной в строке.";
      return;
    }
    var positions = tipsChecked("data-tips-position");
    var alphabets = tipsChecked("data-tips-alphabet");
    var language = qs("[data-tips-language]").value;
    button.disabled = true;
    button.textContent = "Сбор…";
    result.textContent = "Сбор выполняется…";
    try {
      var payload = await api("/api/workspace/collect", {
        method: "POST",
        body: formData({
          kind: "suggestions",
          text: phrases.join("\n"),
          engine: collectContext.engine,
          region: qs("[data-tips-region-id]").value.trim() || "0",
          language: language,
          depth: 1,
          tips_positions: positions.join(","),
          tips_alphabets: alphabets.join(","),
          tips_custom: qs("[data-tips-custom]").value,
          status_id: "tips-" + Date.now()
        })
      });
      var items = payload.suggestions || [];
      result.textContent = "";
      var added = 0;
      if (items.length) {
        var imported = await api("/api/workspace/import/text", {
          method: "POST",
          body: formData({
            text: items.join("\n"),
            tab_id: String(tipsTargetTabId || ""),
            grouped: "1"
          })
        });
        added = Number(imported.added || 0);
        var list = el("ul", "");
        items.forEach(function (item) { list.appendChild(el("li", "", item)); });
        result.appendChild(list);
        if (String(tipsTargetTabId) === String(KA.currentTabId())) {
          await KA.loadTree("clusters", { silent: false });
        }
      } else {
        result.textContent = "Подсказок не найдено.";
      }
      setStatus("Подсказок получено: " + items.length + ", добавлено: " + added);
    } catch (err) {
      result.textContent = err.message;
      setStatus("Ошибка сбора: " + err.message, true);
    } finally {
      button.disabled = false;
      button.textContent = "Начать сбор";
    }
  }

  async function openCollect(kind, engine) {
    collectContext = { kind: kind, engine: engine || state.engine };
    if (kind === "suggestions") {
      await openTips(collectContext.engine);
      return;
    }
    if (!collectPrefs) await loadEngineState();
    if (kind === "serp") {
      await openCollectPlace();
      return;
    }
    if (kind === "wordstat") {
      openWsCollect();
      return;
    }
    var titles = {
      suggestions: "Сбор подсказок",
      questions: "Сбор похожих вопросов",
      wordstat: "Частотность WS",
      serp: "Поисковая выдача"
    };
    qs("[data-collect-title]").textContent = titles[kind] || "Сбор данных";
    var ids = selectedPhraseIds();
    var seedRow = qs("[data-collect-seed-row]");
    seedRow.hidden = ids.length > 0;
    qs("[data-collect-seed]").value = "";
    var serpBlock = qs("[data-collect-serp]");
    if (serpBlock) serpBlock.hidden = kind !== "serp";
    if (kind === "serp") {
      qs("[data-collect-engine]").textContent = engineText(collectContext.engine);
      qs("[data-collect-mode]").value = "new";
      qs("[data-collect-scope]").value = ids.length ? "selected" : "left";
      var prefs = collectPrefsFor(collectContext.engine);
      var topNode = qs("[data-collect-top]");
      if (topNode) topNode.value = String(prefs.top_n);
      var regionNode = qs("[data-collect-region]");
      if (regionNode) regionNode.value = String(prefs.region);
      qs("[data-collect-collected]").textContent = collectCountersText();
    }
    updateCollectHint(ids);
    qs("[data-collect-result]").textContent = "";
    KA.openModal("collect");
  }

  /* --- «Где собирать?» (SERP, 4.0) ------------------------------------ */

  /* Отметка ГРУПП = все фразы поддерева: сервер обходит его рекурсивно
     (_collect_scope_ids), клиент присылает только id отмеченных групп. */
  function collectPlaceCounterText(counter) {
    return "Фраз: " + fmt((counter || {}).phrases || 0) +
      ". Уже собрано: " + fmt((counter || {}).collected || 0) + ".";
  }

  async function updateCollectPlaceCounters() {
    var left = qs('[data-collect-counters="left"]');
    var right = qs('[data-collect-counters="right"]');
    if (left) left.textContent = "Фраз: —, Уже собрано: —.";
    if (right) right.textContent = "Фраз: —, Уже собрано: —.";
    try {
      var engine = collectContext.engine || state.engine;
      var leftTab = (state.tabs.clusters || {}).tabId || 0;
      var rightTab = (state.tabs.results || {}).tabId || 0;
      var payload = await api(
        "/api/workspace/collect/counters?engine=" + encodeURIComponent(engine) +
        "&left_tab_id=" + encodeURIComponent(leftTab) +
        "&right_tab_id=" + encodeURIComponent(rightTab)
      );
      if (left) left.textContent = collectPlaceCounterText(payload.left);
      if (right) right.textContent = collectPlaceCounterText(payload.right);
    } catch (err) {
      if (left) left.textContent = "";
      if (right) right.textContent = "";
    }
  }

  async function openCollectPlace() {
    var groups = markedGroupIds();
    var ids = selectedPhraseIds();
    var hint = qs("[data-collect-place-hint]");
    if (hint) {
      hint.textContent = "Отмечено групп: " +
        (groups.clusters.length + groups.results.length) +
        ", фраз: " + ids.length + ". " + collectCountersText();
    }
    var result = qs("[data-collect-place-result]");
    if (result) result.textContent = "";
    KA.openModal("collect-place");
    await updateCollectPlaceCounters();
  }

  async function runCollectPlace() {
    var scopeNode = qs('input[name="collect-place-scope"]:checked');
    var scope = scopeNode ? scopeNode.value : "left";
    var groups = markedGroupIds();
    var placeGroups = { clusters: [], results: [] };
    if (scope !== "right") placeGroups.clusters = groups.clusters;
    if (scope !== "left") placeGroups.results = groups.results;
    // Оракул: режим у каждой вкладки свой — «Дособрать», «Пересобрать»
    // или «Пересобрать отмеченное».
    function placeMode(side) {
      var node = qs('[data-collect-place-mode="' + side + '"]');
      return node ? node.value : "new";
    }
    function startSide(side, mode) {
      collectContext.direct = true;
      collectContext.scope = side;
      collectContext.collectMode = mode;
      collectContext.groupIds = side === "left"
        ? { clusters: groups.clusters, results: [] }
        : { clusters: [], results: groups.results };
      collectContext.ids = selectedPhraseIdsFor(side);
    }
    var leftMode = placeMode("left");
    var rightMode = placeMode("right");
    qs('[data-modal="collect-place"]').hidden = true;
    if (scope === "both" && leftMode !== rightMode) {
      // Разные режимы — два прогона, как две вкладки в оракуле.
      startSide("left", leftMode);
      await runCollect();
      startSide("right", rightMode);
      await runCollect();
      return;
    }
    collectContext.direct = true;
    collectContext.scope = scope;
    collectContext.collectMode = scope === "both" ? leftMode : placeMode(scope);
    collectContext.groupIds = placeGroups;
    collectContext.ids = selectedPhraseIdsFor(scope);
    await runCollect();
  }

  /* --- «Что собирать?» для WS (4.1) ----------------------------------- */

  function openWsCollect() {
    var ids = selectedPhraseIds();
    var hint = qs("[data-ws-hint]");
    if (hint) {
      hint.textContent = ids.length
        ? "Отмечено фраз: " + ids.length + ". Источник: Wordstat."
        : "Внимание! Отметьте фразы в таблице — иначе собирать нечего.";
    }
    var result = qs("[data-ws-result]");
    if (result) result.textContent = "";
    KA.openModal("ws-collect");
  }

  async function runWsCollect() {
    var ids = selectedPhraseIds();
    var result = qs("[data-ws-result]");
    if (!ids.length) {
      result.textContent = "Внимание! Отметьте фразы в таблице.";
      return;
    }
    var fields = qsa("[data-ws-field]:checked").map(function (node) {
      return node.dataset.wsField;
    });
    if (!fields.length) {
      result.textContent = "Выберите хотя бы один пункт состава статистики.";
      return;
    }
    var button = qs('[data-confirm="ws-collect"]');
    button.disabled = true;
    button.textContent = "Сбор…";
    result.textContent = "Сбор выполняется…";
    var wsValue = function (selector, fallback) {
      var node = qs(selector);
      return node && node.value !== "" ? node.value : fallback;
    };
    var wsRegionInput = qs("[data-ws-region]");
    try {
      var payload = await api("/api/workspace/collect", {
        method: "POST",
        body: formData({
          kind: "wordstat",
          ids: ids.join(","),
          engine: collectContext.engine || state.engine,
          ws_fields: fields.join(","),
          ws_depth: wsValue("[data-ws-depth]", "0"),
          ws_pages: wsValue("[data-ws-pages]", "1"),
          ws_freq_min: wsValue("[data-ws-freq-min]", "0"),
          ws_freq_max: wsValue("[data-ws-freq-max]", "0"),
          ws_column: wsValue("[data-ws-column]", "left"),
          ws_all_parsed: qs("[data-ws-all-parsed]") && qs("[data-ws-all-parsed]").checked ? "1" : "0",
          device: wsValue("[data-ws-device]", "all"),
          region: (wsRegionInput && wsRegionInput.value) || collectPrefsFor(collectContext.engine).region || "",
          status_id: "ws-" + Date.now()
        })
      });
      result.textContent = "Обновлено фраз: " + (payload.updated || 0) +
        " из " + (payload.phrases || 0) +
        ". Состав: " + ((payload.ws_fields || fields).join(", ")) + ".";
      setStatus("Частотность обновлена: " + (payload.updated || 0));
      await KA.reloadBothTabs();
    } catch (err) {
      result.textContent = "Ошибка: " + err.message;
      setStatus("Ошибка сбора: " + err.message, true);
    } finally {
      button.disabled = false;
      button.textContent = "Продолжить";
    }
  }

  /* --- SERP: «Задачи и регионы для сравнения выдачи Google» (4.2) ----- */

  function openSerpSettings() {
    var engine = collectContext.engine || state.engine;
    var prefs = collectPrefsFor(engine);
    var region = qs("[data-serp-region]");
    var top = qs("[data-serp-top]");
    var length = qs("[data-serp-length]");
    var language = qs("[data-serp-language]");
    if (region) region.value = String(prefs.region || state.settings.collectRegion || "-1");
    if (top) top.value = String(prefs.top_n || state.settings.collectTop || 10);
    if (length) length.value = String(state.settings.serpLength || 200);
    if (language) language.value = state.settings.serpLanguage || "com";
    var retries = qs("[data-serp-retries]");
    var delay = qs("[data-serp-delay]");
    if (retries) retries.value = String(state.settings.serpRetries != null ? state.settings.serpRetries : 2);
    if (delay) delay.value = String(state.settings.serpDelay != null ? state.settings.serpDelay : 0);
    var picker = qs("[data-region-picker]");
    if (picker) picker.hidden = true;
    KA.openModal("serp-settings");
  }

  function addRegionPick() {
    var picked = qsa("[data-region-value]:checked").map(function (box) {
      return box.dataset.regionValue;
    });
    if (!picked.length) return;
    var field = qs("[data-serp-regions]");
    var current = field.value.trim();
    field.value = (current ? current + "; " : "") + picked.join("; ");
    qsa("[data-region-value]").forEach(function (box) { box.checked = false; });
  }

  function saveSerpSettings() {
    var engine = collectContext.engine || state.engine;
    var top = parseInt(qs("[data-serp-top]").value, 10) || 10;
    var region = qs("[data-serp-region]").value.trim() || "-1";
    state.settings.collectTop = top;
    state.settings.collectRegion = region;
    state.settings.serpLength = parseInt(qs("[data-serp-length]").value, 10) || 200;
    state.settings.serpLanguage = qs("[data-serp-language]").value.trim() || "com";
    var retriesNode = qs("[data-serp-retries]");
    var delayNode = qs("[data-serp-delay]");
    state.settings.serpRetries = retriesNode ? parseInt(retriesNode.value, 10) || 0 : 2;
    state.settings.serpDelay = delayNode ? parseFloat(delayNode.value) || 0 : 0;
    if (collectPrefs) collectPrefs[engine] = { top_n: top, region: region };
    KA.saveSettings();
    qs('[data-modal="serp-settings"]').hidden = true;
    setStatus("Параметры выдачи сохранены: TOP " + top + ", регион " + region);
  }

  async function runCollect() {
    if (collectController) return;
    var direct = collectContext.kind === "serp" && collectContext.direct;
    var ids = direct ? (collectContext.ids || []) : selectedPhraseIds();
    var seed = qs("[data-collect-seed]").value.trim();
    var scopeNode = qs("[data-collect-scope]");
    var modeNode = qs("[data-collect-mode]");
    var isSerp = collectContext.kind === "serp";
    var scope = direct
      ? collectContext.scope
      : (isSerp && scopeNode ? scopeNode.value : "selected");
    var mode = direct
      ? collectContext.collectMode
      : (isSerp && modeNode ? modeNode.value : "");
    var scopeTab = scope === "right" ? "results" : "clusters";
    var scopeTabId = scope === "right"
      ? state.tabs.results.tabId
      : state.tabs.clusters.tabId;
    var groupId = 0;
    if (!direct && scope === "right" && state.selected && state.selected.tab === "results" &&
        state.selected.kind === "group") {
      groupId = state.selected.id;
    }
    if (isSerp && !direct && scope !== "selected") ids = [];
    var prefs = collectPrefsFor(collectContext.engine);
    var topNode = qs("[data-collect-top]");
    var regionNode = qs("[data-collect-region]");
    var topValue = direct ? prefs.top_n
      : (topNode ? (Number(topNode.value) || prefs.top_n) : prefs.top_n);
    var regionValue = direct ? prefs.region
      : (regionNode ? regionNode.value.trim() : prefs.region);
    var groupIds = direct && collectContext.groupIds
      ? collectContext.groupIds
      : { clusters: [], results: [] };
    var statusId = "collect-" + Date.now() + "-" + Math.random().toString(36).slice(2, 8);
    activeCollectStatusId = statusId;
    var button = qs('[data-confirm="collect"]');
    var cancel = qs('[data-cancel="collect"]');
    collectController = new AbortController();
    button.disabled = true;
    button.textContent = "Сбор…";
    if (cancel) cancel.hidden = false;
    if (isSerp) {
      // «Где собирать?» закрывается — прогресс живёт в отдельной панели,
      // иначе пользователь не видит, идёт сбор или нет.
      startCollectProgress(statusId);
      setStatus("Сбор поисковой выдачи: подготовка…");
    }
    qs("[data-collect-result]").textContent = "Сбор выполняется…";
    try {
      var payload = await api("/api/workspace/collect", {
        method: "POST",
        signal: collectController.signal,
        body: formData({
          kind: collectContext.kind,
          ids: ids.join(","),
          text: seed,
          engine: collectContext.engine,
          mode: mode,
          scope: scope,
          tab: scopeTab,
          tab_id: scopeTabId || "",
          group_id: groupId,
          group_ids_left: (groupIds.clusters || []).join(","),
          group_ids_right: (groupIds.results || []).join(","),
          top_n: topValue,
          region: regionValue,
          domain: state.settings.collectDomain || "",
          device: state.settings.collectDevice || "",
          serp_retries: String(state.settings.serpRetries != null ? state.settings.serpRetries : 2),
          serp_delay: String(state.settings.serpDelay != null ? state.settings.serpDelay : 0),
          status_id: statusId
        })
      });
      var result = qs("[data-collect-result]");
      result.textContent = "";
      if (payload.suggestions) {
        var list = el("ul", "");
        payload.suggestions.forEach(function (item) { list.appendChild(el("li", "", item)); });
        result.appendChild(list);
        setStatus("Подсказок получено: " + payload.suggestions.length);
      } else if (payload.frequencies) {
        var table = el("table", "");
        var head = el("tr", "");
        ["Фраза", "Частотность"].forEach(function (label) { head.appendChild(el("th", "", label)); });
        table.appendChild(head);
        Object.keys(payload.frequencies).forEach(function (phrase) {
          var row = el("tr", "");
          row.appendChild(el("td", "", phrase));
          row.appendChild(el("td", "", fmt(payload.frequencies[phrase])));
          table.appendChild(row);
        });
        result.appendChild(table);
        setStatus("Частотность обновлена: " + (payload.updated || 0));
        await KA.reloadBothTabs();
      } else {
        var summary = "Собрано фраз: " + (payload.collected || 0) +
          ", пропущено: " + (payload.skipped || 0) +
          ", записано URL: " + (payload.urls_written || payload.urls || 0) +
          (payload.errors ? ", ошибок: " + payload.errors : "") +
          " (" + engineText(payload.engine || collectContext.engine) + ")";
        if (!payload.collected && payload.mode === "new" && (payload.requested || payload.phrases)) {
          summary = "Новых фраз для сбора нет: всё уже собрано (" +
            (payload.requested || payload.phrases) + ").";
        }
        result.textContent = summary;
        setStatus("Поисковая выдача: " + summary);
        finishCollectProgress(summary, !!payload.errors);
        if (collectPrefs) {
          collectPrefs[collectContext.engine] = {
            top_n: payload.top_n || topValue,
            region: payload.region || regionValue
          };
        }
        await KA.reloadBothTabs();
        var counter = qs("[data-collect-collected]");
        if (counter) counter.textContent = collectCountersText();
      }
    } catch (err) {
      var box = qs("[data-collect-result]");
      var processed = await collectStatusText(statusId);
      if (err && err.name === "AbortError") {
        box.textContent = "Сбор отменён. " + processed;
        setStatus("Сбор отменён");
        finishCollectProgress("Сбор отменён", false);
      } else {
        setStatus("Ошибка сбора: " + err.message, true);
        box.textContent = err.message + (processed ? ". " + processed : "");
        if (processed) {
          box.textContent = "Предупреждение: сбор не завершён. " + processed +
            " " + err.message;
        }
        finishCollectProgress("Сбор выдачи: ошибка — " + err.message, true);
      }
    } finally {
      collectController = null;
      if (activeCollectStatusId === statusId) activeCollectStatusId = null;
      if (cancel) cancel.hidden = true;
      button.disabled = false;
      button.textContent = "Собрать";
      // «Где собирать?» — разовый контекст: следующий вызов снова спросит.
      collectContext.direct = false;
      collectContext.groupIds = null;
      collectContext.ids = null;
    }
  }

  function openGeo() {
    // Живой оракул: 2 вкладки регионов, домен/язык/топ/устройство,
    // «Сохранить данные о поисковой выдаче», кнопка «Начать сбор».
    var result = qs("[data-geo-result]");
    var table = qs("[data-geo-table]");
    if (result) result.textContent = "";
    if (table) { table.hidden = true; table.textContent = ""; }
    qsa("[data-geo-tab]").forEach(function (button) {
      button.classList.toggle("active", button.dataset.geoTab === "primary");
    });
    qsa("[data-geo-panel]").forEach(function (panel) {
      panel.hidden = panel.dataset.geoPanel !== "primary";
    });
    KA.openModal("geo");
  }

  async function runGeo() {
    var ids = selectedPhraseIds();
    var result = qs("[data-geo-result]");
    if (!ids.length) {
      if (result) result.textContent = "Внимание! Отметьте фразы в таблице.";
      return;
    }
    function val(selector, fallback) {
      var node = qs(selector);
      return node && node.value !== "" ? node.value : fallback;
    }
    if (result) result.textContent = "Сбор выдачи по двум регионам…";
    try {
      var payload = await api("/api/workspace/geo/compare", {
        method: "POST",
        body: formData({
          ids: ids.join(","),
          region_primary: val('[data-geo-region="primary"]', ""),
          region_secondary: val('[data-geo-region="secondary"]', ""),
          domain: val("[data-geo-domain]", "com"),
          language: val("[data-geo-language]", "-"),
          top_n: val("[data-geo-top]", "10"),
          device: val("[data-geo-device]", "desktop"),
          save: qs("[data-geo-save]") && qs("[data-geo-save]").checked ? "1" : "0"
        })
      });
      if (result) {
        result.textContent = "Геозависимость: " + fmtNumber(payload.percent) + "% " +
          "(фраз: " + payload.phrases + ").";
      }
      var table = qs("[data-geo-table]");
      if (table && payload.rows && payload.rows.length) {
        table.hidden = false;
        table.textContent = "";
        var grid = el("table", "");
        var head = el("tr", "");
        ["Фраза", "Совпало URL", "Геозависимость, %"].forEach(function (label) {
          head.appendChild(el("th", "", label));
        });
        grid.appendChild(head);
        payload.rows.forEach(function (row) {
          var tr = el("tr", "");
          tr.appendChild(el("td", "", row.phrase));
          tr.appendChild(el("td", "ka-topics-num", String(row.matched)));
          tr.appendChild(el("td", "ka-topics-num", fmtNumber(row.percent)));
          grid.appendChild(tr);
        });
        table.appendChild(grid);
      }
      setStatus("Геозависимость: " + fmtNumber(payload.percent) + "%");
    } catch (err) {
      if (result) result.textContent = "Ошибка: " + err.message;
    }
  }

  var compareIds = [];
  var comparePayload = null;
  var compareEngine = "google";
  // DictColors: 62 цвета; сервер назначает индекс по URL (не по хосту).
  var compareColors = [
    "#f1c5c5", "#c5d2f1", "#dff1c5", "#f1c5ec", "#c5f1ea", "#f1ddc5",
    "#d0c5f1", "#c7f1c5", "#f1c5d4", "#c5e1f1", "#eef1c5", "#e8c5f1",
    "#c5f1db", "#f1cec5", "#c5c9f1", "#d6f1c5", "#f1c5e3", "#c5f0f1",
    "#f1e6c5", "#d9c5f1", "#c5f1cc", "#f1c5cb", "#c5d8f1", "#e5f1c5",
    "#f1c5f1", "#c5f1e4", "#f1d7c5", "#cbc5f1", "#cdf1c5", "#f1c5da",
    "#c5e7f1", "#f1efc5", "#e2c5f1", "#c5f1d6", "#f1c9c5", "#c5cff1",
    "#dcf1c5", "#f1c5e8", "#c5f1ee", "#f1e1c5", "#d4c5f1", "#c5f1c7",
    "#f1c5d0", "#c5ddf1", "#eaf1c5", "#ecc5f1", "#c5f1df", "#f1d2c5",
    "#c5c5f1", "#d2f1c5", "#f1c5df", "#c5ecf1", "#f1eac5", "#ddc5f1",
    "#c5f1d0", "#f1c5c7", "#c5d4f1", "#e1f1c5", "#f1c5ee", "#c5f1e8",
    "#f1dbc5", "#cec5f1"
  ];

  function updateCompareEngines() {
    qsa("[data-compare-engine]").forEach(function (button) {
      var active = button.dataset.compareEngine === compareEngine;
      button.classList.toggle("active", active);
      button.setAttribute("aria-selected", active ? "true" : "false");
    });
  }

  function renderComparePayload() {
    var grid = qs("[data-compare-grid]");
    if (!grid) return;
    grid.textContent = "";
    var hint = qs("[data-compare-hint]");
    if (hint) {
      hint.textContent = "Сравнение TOP " +
        (comparePayload ? comparePayload.top_n : 10) + " для " +
        compareIds.length + " фраз. Источник: " + engineText(compareEngine) + ".";
    }
    if (!comparePayload) return;
    var result = comparePayload.by_source
      ? comparePayload.by_source[compareEngine]
      : comparePayload;
    if (!result) {
      grid.appendChild(el("p", "ka-hint", "Нет данных для сравнения."));
      return;
    }
    renderCompareResult(result, grid);
  }

  async function openCompare() {
    var ids = selectedPhraseIds();
    compareIds = ids;
    comparePayload = null;
    if (ids.length < 2 || ids.length > 10) {
      KA.openModal("compare-warning");
      return;
    }
    compareEngine = state.engine === "yandex" ? "yandex" : "google";
    updateCompareEngines();
    var grid = qs("[data-compare-grid]");
    grid.classList.add("ka-compare-matrix-host");
    grid.textContent = "Загрузка…";
    KA.openModal("compare");
    await runCompare(ids);
  }

  function renderCompareResult(result, grid) {
    var matrix = result.matrix;
    if (!matrix || !matrix.columns || !matrix.columns.length) {
      grid.appendChild(el("p", "ka-hint", "Нет данных для сравнения."));
      return;
    }
    var table = el("table", "ka-compare-matrix");
    var head = el("tr", "");
    head.appendChild(el("th", "ka-compare-pos", "Поз."));
    (matrix.columns || []).forEach(function (column) {
      var th = el("th", "", column.text || ("#" + column.phrase_id));
      th.title = column.text || "";
      head.appendChild(th);
    });
    var thead = el("thead", "");
    thead.appendChild(head);
    table.appendChild(thead);
    var tbody = el("tbody", "");
    var rows = Number(matrix.rows || matrix.top_n || 10);
    for (var position = 1; position <= rows; position += 1) {
      var row = el("tr", "");
      row.appendChild(el("td", "ka-compare-pos", String(position)));
      matrix.columns.forEach(function (column) {
        var cell = null;
        (column.cells || []).forEach(function (item) {
          if (Number(item.position) === position) cell = item;
        });
        var td = el("td", "");
        if (cell) {
          td.textContent = cell.url;
          td.title = cell.url;
          if (Number(cell.color) >= 0) {
            td.style.backgroundColor = compareColors[cell.color % compareColors.length];
          }
        }
        row.appendChild(td);
      });
      tbody.appendChild(row);
    }
    table.appendChild(tbody);
    grid.appendChild(table);
    var missing = (matrix.columns || []).filter(function (column) {
      return column.missing;
    });
    if (missing.length) {
      grid.appendChild(el("p", "ka-hint", "Без выдачи: " + missing.map(function (column) {
        return column.text || ("#" + column.phrase_id);
      }).join(", ")));
    }
  }

  async function runCompare(ids) {
    var grid = qs("[data-compare-grid]");
    var depthNode = qs("[data-compare-depth]");
    var depth = depthNode ? parseInt(depthNode.value, 10) || 10 : 10;
    var hint = qs("[data-compare-hint]");
    if (hint) {
      hint.textContent = "Сравнение TOP " + depth + " для " + ids.length +
        " фраз. Источник: " + engineText(compareEngine) + ".";
    }
    grid.textContent = "Загрузка…";
    try {
      var payload = await api("/api/workspace/compare", {
        method: "POST",
        body: formData({
          ids: ids.join(","),
          top_n: depth,
          sources: "yandex,google"
        })
      });
      comparePayload = payload;
      renderComparePayload();
    } catch (err) {
      grid.textContent = "Ошибка: " + err.message;
      setStatus("Ошибка: " + err.message, true);
    }
  }

  async function openLog() {
    var title = qs("#ka-log-title");
    var table = qs("[data-log-table]");
    if (title) title.textContent = "Лог";
    table.textContent = "Загрузка…";
    KA.openModal("log");
    try {
      var payload = await api("/api/workspace/log?limit=200");
      table.textContent = "";
      var grid = el("table", "");
      var head = el("tr", "");
      ["Время", "Сообщение", "Прокси"].forEach(function (label) { head.appendChild(el("th", "", label)); });
      grid.appendChild(head);
      (payload.rows || []).forEach(function (row) {
        var tr = el("tr", "");
        tr.appendChild(el("td", "", row.time));
        tr.appendChild(el("td", "", row.message));
        tr.appendChild(el("td", "", row.proxy));
        grid.appendChild(tr);
      });
      table.appendChild(grid);
    } catch (err) {
      table.textContent = "Ошибка: " + err.message;
    }
  }

  async function openPositions() {
    var title = qs("#ka-log-title");
    var table = qs("[data-log-table]");
    if (title) title.textContent = "Проверка позиций";
    table.textContent = "Загрузка…";
    KA.openModal("log");
    try {
      var payload = await api("/api/workspace/positions");
      table.textContent = "";
      table.appendChild(el("p", "ka-hint",
        "Столбцов позиций: " + (payload.columns || []).length + ", значений: " + fmt(payload.total || 0)));
      if ((payload.columns || []).length) {
        var grid = el("table", "");
        var head = el("tr", "");
        ["Столбец", "URL", "TOP", "Регион"].forEach(function (label) { head.appendChild(el("th", "", label)); });
        grid.appendChild(head);
        payload.columns.forEach(function (column) {
          var tr = el("tr", "");
          tr.appendChild(el("td", "", column.name));
          tr.appendChild(el("td", "", column.url || ""));
          tr.appendChild(el("td", "", column.top ? fmt(column.top) : ""));
          tr.appendChild(el("td", "", column.region ? fmt(column.region) : ""));
          grid.appendChild(tr);
        });
        table.appendChild(grid);
      }
    } catch (err) {
      table.textContent = "Ошибка: " + err.message;
    }
  }

  /* --- positions: import / export / prune / check ---------------------- */

  function positionsMessage(overlay, text) {
    var hint = overlay.querySelector("[data-positions-result]");
    if (hint) hint.textContent = text;
  }

  function resetPositionsMapping(overlay) {
    var mapping = qs("[data-positions-mapping]", overlay);
    if (mapping) mapping.hidden = true;
    var phraseHost = qs("[data-positions-phrase-options]", overlay);
    if (phraseHost) phraseHost.textContent = "";
    var columnHost = qs("[data-positions-column-options]", overlay);
    if (columnHost) columnHost.textContent = "";
    var defaultDate = qs("[data-positions-default-date]", overlay);
    if (defaultDate) defaultDate.value = "";
    delete overlay.dataset.positionsInspected;
  }

  function positionsColumnLabel(column) {
    var header = column.header || "(без заголовка)";
    var sample = column.sample ? " — " + column.sample : "";
    return column.letter + ". " + header + sample;
  }

  function renderPositionsMapping(overlay, payload) {
    var phraseHost = qs("[data-positions-phrase-options]", overlay);
    var columnHost = qs("[data-positions-column-options]", overlay);
    var suggested = payload.suggested_position_columns || [];
    phraseHost.textContent = "";
    columnHost.textContent = "";
    (payload.columns || []).forEach(function (column) {
      var phraseLabel = el("label", "ka-check");
      var radio = el("input", "");
      radio.type = "radio";
      radio.name = "positions-phrase-column";
      radio.value = String(column.index);
      radio.checked = column.index === payload.suggested_phrase_column;
      phraseLabel.appendChild(radio);
      phraseLabel.appendChild(el("span", "", positionsColumnLabel(column)));
      phraseHost.appendChild(phraseLabel);

      var columnLabel = el("label", "ka-check");
      var checkbox = el("input", "");
      checkbox.type = "checkbox";
      checkbox.value = String(column.index);
      checkbox.setAttribute("data-positions-position-column", "");
      checkbox.checked = suggested.indexOf(column.index) >= 0;
      columnLabel.appendChild(checkbox);
      columnLabel.appendChild(el("span", "", positionsColumnLabel(column)));
      columnHost.appendChild(columnLabel);
    });
    overlay.dataset.positionsInspected = "1";
    qs("[data-positions-mapping]", overlay).hidden = false;
    var hint = "Строк: " + (payload.rows || 0) + ".";
    if (!suggested.length) {
      hint += " Даты в заголовках не найдены — отметьте столбцы вручную.";
    }
    positionsMessage(overlay, hint);
  }

  async function inspectPositionsFile(button) {
    var overlay = button.closest(".ka-overlay");
    var input = qs("[data-positions-file]", overlay);
    var file = input.files && input.files[0];
    if (!file) {
      positionsMessage(overlay, "Выберите файл.");
      return;
    }
    var data = new FormData();
    data.append("file", file);
    positionsMessage(overlay, "Проверка файла…");
    try {
      var payload = await api("/api/workspace/positions/inspect", {
        method: "POST",
        body: data
      });
      renderPositionsMapping(overlay, payload);
    } catch (err) {
      resetPositionsMapping(overlay);
      positionsMessage(overlay, "Ошибка: " + err.message);
    }
  }

  async function loadPositionColumns(overlay) {
    var select = qs("[data-positions-column-select]", overlay);
    select.textContent = "";
    var payload = await api("/api/workspace/positions");
    // только настроенные столбцы (PositionColumnsSettings), не синтетические
    var columns = (payload.columns || []).filter(function (column) {
      return column.configured !== false;
    });
    columns.forEach(function (column) {
      var option = el("option", "", column.name);
      option.value = column.name;
      select.appendChild(option);
    });
    return columns;
  }

  async function openPositionsImport() {
    var overlay = qs('[data-modal="positions-import"]');
    resetPositionsMapping(overlay);
    qs("[data-positions-file]", overlay).value = "";
    var replace = qs("[data-positions-replace]", overlay);
    var removeOld = qs("[data-positions-remove-old]", overlay);
    // оракул 3.1.0: обе настройки по умолчанию сняты
    if (replace) replace.checked = false;
    if (removeOld) removeOld.checked = false;
    positionsMessage(overlay, "Загрузка столбцов…");
    try {
      var columns = await loadPositionColumns(overlay);
      positionsMessage(overlay, columns.length ? "" : "Столбцов нет — создайте его в настройках позиций.");
    } catch (err) {
      positionsMessage(overlay, "Ошибка: " + err.message);
    }
    KA.openModal("positions-import");
  }

  async function runPositionsImport(button) {
    var overlay = button.closest(".ka-overlay");
    var input = qs("[data-positions-file]", overlay);
    var file = input.files && input.files[0];
    if (!file) {
      positionsMessage(overlay, "Выберите файл.");
      return;
    }
    var data = new FormData();
    data.append("file", file);
    // только существующий NameIn: свободный текст имени отменён
    var column = qs("[data-positions-column-select]", overlay).value;
    if (!column) {
      positionsMessage(overlay, "Выберите столбец позиций.");
      return;
    }
    data.append("column", column);
    var replaceBox = qs("[data-positions-replace]", overlay);
    var removeOldBox = qs("[data-positions-remove-old]", overlay);
    data.append("replace", replaceBox && replaceBox.checked ? "1" : "0");
    data.append("remove_old", removeOldBox && removeOldBox.checked ? "1" : "0");
    if (overlay.dataset.positionsInspected === "1") {
      var phrase = qs('input[name="positions-phrase-column"]:checked', overlay);
      if (phrase) data.append("phrase_column", phrase.value);
      var picked = [];
      qsa("[data-positions-position-column]:checked", overlay).forEach(function (box) {
        picked.push(box.value);
      });
      if (!picked.length) {
        positionsMessage(overlay, "Необходимо указать как минимум один столбец для импорта");
        return;
      }
      data.append("mapping", "1");
      picked.forEach(function (value) { data.append("position_columns", value); });
      var defaultDate = qs("[data-positions-default-date]", overlay).value;
      if (defaultDate) data.append("default_date", defaultDate);
    }
    positionsMessage(overlay, "Импорт…");
    try {
      var payload = await api("/api/workspace/positions/import", { method: "POST", body: data });
      var message = "Импортировано строк: " + (payload.imported || 0);
      if (payload.removed) message += "; удалено старых: " + payload.removed;
      positionsMessage(overlay, message);
      // Счётчики и таблица должны сразу увидеть импорт, без ручного ⟳.
      await KA.reloadBothTabs();
    } catch (err) {
      positionsMessage(overlay, "Ошибка: " + err.message);
    }
  }

  function openPositionsPrune() {
    var overlay = qs('[data-modal="positions-prune"]');
    var input = qs("[data-positions-before]", overlay);
    if (!input.value) {
      var cutoff = new Date(Date.now() - 30 * 86400000);
      input.value = cutoff.toISOString().slice(0, 10);
    }
    positionsMessage(overlay, "");
    previewPositionsPrune(overlay);
    KA.openModal("positions-prune");
  }

  async function previewPositionsPrune(overlay) {
    var before = qs("[data-positions-before]", overlay).value;
    if (!before) return;
    try {
      var payload = await api("/api/workspace/positions/prune?before=" + encodeURIComponent(before));
      positionsMessage(overlay, "Будет удалено строк: " + (payload.count || 0) + ".");
    } catch (err) {
      positionsMessage(overlay, "Ошибка: " + err.message);
    }
  }

  async function runPositionsPrune(button) {
    var overlay = button.closest(".ka-overlay");
    var before = qs("[data-positions-before]", overlay).value;
    if (!before) {
      positionsMessage(overlay, "Укажите дату.");
      return;
    }
    // явное подтверждение: первый клик — счётчик, второй — удаление
    if (overlay.dataset.positionsConfirmed !== "1") {
      try {
        var preview = await api("/api/workspace/positions/prune?before=" + encodeURIComponent(before));
        var count = preview.count || 0;
        if (!count) {
          positionsMessage(overlay, "Нет строк для удаления.");
          return;
        }
        overlay.dataset.positionsConfirmed = "1";
        button.textContent = "Подтвердить удаление";
        positionsMessage(overlay, "Будет удалено строк: " + count + ". Нажмите «Подтвердить удаление».");
      } catch (err) {
        positionsMessage(overlay, "Ошибка: " + err.message);
      }
      return;
    }
    delete overlay.dataset.positionsConfirmed;
    button.textContent = "Удалить";
    positionsMessage(overlay, "Удаление…");
    try {
      var payload = await api("/api/workspace/positions/prune", {
        method: "POST", body: formData({ before: before, confirm: "1" })
      });
      positionsMessage(overlay, "Удалено строк: " + (payload.removed || 0));
    } catch (err) {
      positionsMessage(overlay, "Ошибка: " + err.message);
    }
  }

  /* «Проверка позиций»: один диалог — столбцы с чекбоксами и «Старт».
     Область фраз всегда «текущая вкладка»; отдельного шага выбора нет. */
  var positionsContext = { tab: "clusters", tabId: 0 };

  async function loadPositionCheckColumns(overlay) {
    var host = qs("[data-positions-column-list]", overlay);
    host.textContent = "";
    var payload = await api("/api/workspace/positions");
    // Для проверки доступны настроенные столбцы PositionColumnsSettings.
    var columns = (payload.columns || []).filter(function (column) {
      return column.configured !== false;
    });
    columns.forEach(function (column) {
      var label = el("label", "ka-check");
      var checkbox = el("input", "");
      checkbox.type = "checkbox";
      checkbox.value = column.name;
      checkbox.setAttribute("data-positions-check-column", "");
      label.appendChild(checkbox);
      label.appendChild(el("span", "", column.name));
      host.appendChild(label);
    });
    return columns;
  }

  function positionsScopeText() {
    return "Текущая вкладка: справа.";
  }

  async function openPositionsCheck() {
    var overlay = qs('[data-modal="positions-check"]');
    var run = qs("[data-positions-check-run]", overlay);
    var instruction = qs("[data-positions-instruction]", overlay);
    // UI-02: position collection is a right-pane action.  The active left
    // cluster tab must never become an implicit collection target.
    positionsContext = {
      tab: "results",
      tabId: (state.tabs.results || {}).tabId || 0
    };
    var scopeHint = qs("[data-positions-check-scope]", overlay);
    if (scopeHint) scopeHint.textContent = positionsScopeText();
    KA.openModal("positions-check");
    positionsMessage(overlay, "Загрузка столбцов…");
    try {
      var columns = await loadPositionCheckColumns(overlay);
      var hasColumns = columns.length > 0;
      if (instruction) instruction.hidden = hasColumns;
      if (run) run.disabled = !hasColumns;
      positionsMessage(overlay, hasColumns ? "" :
        "В проекте нет столбцов позиций — создайте столбец через «Вид → Управление столбцами».");
    } catch (err) {
      positionsMessage(overlay, "Ошибка: " + err.message);
    }
  }

  async function runPositionsCheck(button) {
    var overlay = button.closest(".ka-overlay");
    var names = qsa("[data-positions-check-column]:checked", overlay).map(function (box) {
      return box.value;
    });
    if (!names.length) {
      positionsMessage(overlay, "Выберите хотя бы один столбец.");
      return;
    }
    // Область фраз — текущая вкладка, как в frmCheckPositions.
    var statusId = "positions-" + Date.now().toString(36) + "-" +
      Math.random().toString(36).slice(2, 8);
    var payload = {
      columns: names.join(","),
      scope: "pane",
      tab: positionsContext.tab,
      tab_id: positionsContext.tabId,
      status_id: statusId
    };
    positionsMessage(overlay, "Проверка…");
    var cancel = qs("[data-positions-check-cancel]", overlay);
    if (cancel) {
      cancel.hidden = false;
      cancel.onclick = function () {
        cancel.disabled = true;
        // Клиентский abort не останавливает серверный цикл — просим сервер.
        api("/api/workspace/collect/cancel", {
          method: "POST",
          body: formData({ status_id: statusId })
        }).catch(function () { /* прогон уже завершился */ });
        positionsMessage(overlay, "Отмена…");
      };
    }
    var timer = setInterval(function () {
      api("/api/workspace/collect/status?status_id=" +
        encodeURIComponent(statusId)).then(function (progress) {
        if (progress && progress.total) {
          positionsMessage(overlay,
            "Проверка: " + (progress.processed || 0) + " из " + progress.total +
            (progress.phrase ? " — " + progress.phrase : "") + "…");
        }
      }).catch(function () { /* статус недоступен */ });
    }, 800);
    try {
      var result = await api("/api/workspace/positions/check", {
        method: "POST",
        body: formData(payload)
      });
      positionsMessage(overlay, result.cancelled
        ? "Проверка отменена, записано строк: " + (result.written || 0) + "."
        : "Записано строк: " + (result.written || 0) + " из " + (result.phrases || 0) + " фраз.");
    } catch (err) {
      positionsMessage(overlay, "Ошибка: " + err.message);
    } finally {
      clearInterval(timer);
      if (cancel) {
        cancel.hidden = true;
        cancel.disabled = false;
        cancel.onclick = null;
      }
    }
  }

  /* --- find / replace, duplicates, stop words ------------------------- */

  function renderRows(host, rows, empty) {
    host.textContent = "";
    if (!rows || !rows.length) {
      host.appendChild(el("p", "ka-hint", empty || "Ничего не найдено."));
      return;
    }
    var list = el("ul", "");
    rows.forEach(function (row) {
      list.appendChild(el("li", "", row.text || ("#" + row.id)));
    });
    host.appendChild(list);
  }

  async function runDuplicates() {
    var host = qs("[data-duplicates-result]");
    host.textContent = "Поиск…";
    var wordform = qs("[data-duplicates-wordform]");
    var tabs = qs("[data-duplicates-tabs]");
    try {
      var payload = await api("/api/workspace/duplicates", {
        method: "POST",
        body: formData({
          scope: qs("[data-duplicates-scope]").value,
          tabs: tabs ? tabs.value : "all",
          tab_id: KA.currentTabId ? String(KA.currentTabId() || 0) : "0",
          exact: wordform && wordform.value === "exact" ? 1 : 0,
          exclude: qs("[data-duplicates-exclude]").value
        })
      });
      host.textContent = "";
      if (!payload.groups || !payload.groups.length) {
        host.appendChild(el("p", "ka-hint", "Дублей не найдено."));
      } else {
        payload.groups.forEach(function (group, index) {
          var card = el("div", "ka-compare-card");
          card.appendChild(el("h4", "", "Группа " + (index + 1)));
          var list = el("ul", "");
          group.forEach(function (item) { list.appendChild(el("li", "", item.text)); });
          card.appendChild(list);
          host.appendChild(card);
        });
      }
      setStatus("Групп дублей: " + payload.count);
    } catch (err) {
      host.textContent = "Ошибка: " + err.message;
    }
  }

  /* --- менеджер стоп-слов (5.3) --------------------------------------- */

  var stopwordsState = { scope: "local", lists: [], listId: 0 };

  function stopwordsCurrentList() {
    for (var index = 0; index < stopwordsState.lists.length; index += 1) {
      if (stopwordsState.lists[index].id === stopwordsState.listId) {
        return stopwordsState.lists[index];
      }
    }
    return null;
  }

  function stopwordsWordform() {
    var node = qs('input[name="stopwords-wordform"]:checked');
    var value = node ? node.value : "none";
    if (value === "part") return "partial";
    if (value === "full") return "full";
    // «Без» и «Нет» — без точной словоформы, совпадение по леммам
    return "none";
  }

  function renderStopwordsWords() {
    var host = qs("[data-stopwords-words]");
    if (!host) return;
    host.textContent = "";
    var filterInput = qs("[data-stopwords-filter]");
    var filter = filterInput ? filterInput.value.trim().toLowerCase() : "";
    var list = stopwordsCurrentList();
    var words = list ? (list.words || []).slice() : [];
    if (filter) {
      words = words.filter(function (word) {
        return String(word).toLowerCase().indexOf(filter) !== -1;
      });
    }
    if (!words.length) {
      var empty = el("tr", "");
      var cell = el("td", "ka-hint", list ? "Стоп-слов нет." : "Создайте список стоп-слов.");
      empty.appendChild(cell);
      host.appendChild(empty);
      return;
    }
    words.forEach(function (word) {
      var row = el("tr", "");
      var cell = el("td", "");
      var label = el("label", "ka-check");
      var box = el("input", "");
      box.type = "checkbox";
      box.setAttribute("data-stopwords-word", "");
      box.value = word;
      label.appendChild(box);
      label.appendChild(document.createTextNode(word));
      cell.appendChild(label);
      row.appendChild(cell);
      host.appendChild(row);
    });
  }

  function fillStopwordsList(payload) {
    var select = qs("[data-stopwords-list]");
    stopwordsState.lists = payload.lists || [];
    stopwordsState.scope = payload.scope || stopwordsState.scope;
    select.textContent = "";
    if (!stopwordsState.lists.length) {
      select.appendChild(el("option", "", "Нет списков стоп-слов"));
      select.disabled = true;
      stopwordsState.listId = 0;
      renderStopwordsWords();
      return;
    }
    select.disabled = false;
    var known = stopwordsState.lists.some(function (list) {
      return list.id === stopwordsState.listId;
    });
    if (!known) stopwordsState.listId = stopwordsState.lists[0].id;
    stopwordsState.lists.forEach(function (list) {
      var option = el("option", "", (list.name || ("Список " + list.id)) + " (" + (list.count || 0) + ")");
      option.value = String(list.id);
      select.appendChild(option);
    });
    select.value = String(stopwordsState.listId);
    renderStopwordsWords();
  }

  async function loadStopwords(scope) {
    try {
      var payload = await api("/api/workspace/stopwords?scope=" + encodeURIComponent(scope));
      fillStopwordsList(payload);
    } catch (err) {
      qs("[data-stopwords-result]").textContent = "Ошибка: " + err.message;
    }
  }

  function stopwordsHint(text) {
    var node = qs("[data-stopwords-hint]");
    if (node) node.textContent = text;
  }

  async function openStopwords() {
    stopwordsState = { scope: "local", lists: [], listId: 0 };
    qsa('input[name="stopwords-mode"]').forEach(function (input) {
      input.checked = input.value === "local";
    });
    qs("[data-stopwords-result]").textContent = "";
    stopwordsHint("");
    qs("[data-stopwords-new]").value = "";
    qs("[data-stopwords-filter]").value = "";
    qs("[data-stopwords-batch]").hidden = true;
    qs("[data-stopwords-batch-text]").value = "";
    KA.openModal("stopwords");
    await loadStopwords("local");
  }

  async function addStopwords(text) {
    var list = stopwordsCurrentList();
    var result = qs("[data-stopwords-result]");
    if (!list) {
      result.textContent = "Создайте список стоп-слов.";
      return;
    }
    var words = String(text || "").trim();
    if (!words) return;
    try {
      var payload = await api("/api/workspace/stopwords/add", {
        method: "POST",
        body: formData({
          scope: stopwordsState.scope,
          list_id: list.id,
          words: words
        })
      });
      result.textContent = "Добавлено слов: " + (payload.added || 0) + ".";
      await loadStopwords(stopwordsState.scope);
    } catch (err) {
      result.textContent = "Ошибка: " + err.message;
    }
  }

  function addStopwordField() {
    var input = qs("[data-stopwords-new]");
    var word = input.value.trim();
    if (!word) return;
    addStopwords(word).then(function () { input.value = ""; });
  }

  async function addStopwordsBatch() {
    var area = qs("[data-stopwords-batch-text]");
    var words = area.value.trim();
    if (!words) return;
    await addStopwords(words);
    area.value = "";
    qs("[data-stopwords-batch]").hidden = true;
  }

  async function removeStopwords() {
    var list = stopwordsCurrentList();
    var result = qs("[data-stopwords-result]");
    var words = qsa("[data-stopwords-word]:checked").map(function (box) {
      return box.value;
    });
    if (!list || !words.length) {
      result.textContent = "Отметьте стоп-слова для удаления.";
      return;
    }
    try {
      var payload = await api("/api/workspace/stopwords/remove", {
        method: "POST",
        body: formData({
          scope: stopwordsState.scope,
          list_id: list.id,
          words: words.join("\n")
        })
      });
      result.textContent = "Удалено слов: " + (payload.removed || 0) + ".";
      await loadStopwords(stopwordsState.scope);
    } catch (err) {
      result.textContent = "Ошибка: " + err.message;
    }
  }

  async function createStopwordList() {
    var name = window.prompt("Имя нового списка стоп-слов", "");
    if (!name || !name.trim()) return;
    try {
      var payload = await api("/api/workspace/stopwords/list/create", {
        method: "POST",
        body: formData({ scope: stopwordsState.scope, name: name.trim() })
      });
      stopwordsState.listId = Number(payload.list_id) || 0;
      await loadStopwords(stopwordsState.scope);
    } catch (err) {
      qs("[data-stopwords-result]").textContent = "Ошибка: " + err.message;
    }
  }

  async function deleteStopwordList() {
    var list = stopwordsCurrentList();
    if (!list) return;
    if (!window.confirm("Удалить список «" + list.name + "» со всеми словами?")) return;
    try {
      await api("/api/workspace/stopwords/list/delete", {
        method: "POST",
        body: formData({ scope: stopwordsState.scope, list_id: list.id })
      });
      stopwordsState.listId = 0;
      await loadStopwords(stopwordsState.scope);
    } catch (err) {
      qs("[data-stopwords-result]").textContent = "Ошибка: " + err.message;
    }
  }

  async function runStopwords() {
    var result = qs("[data-stopwords-result]");
    var list = stopwordsCurrentList();
    if (!list) return;
    if (stopwordsState.scope !== "local") {
      result.textContent = "Поиск выполняется по локальным спискам — включите «Локальные».";
      return;
    }
    var areaNode = qs('input[name="stopwords-area"]:checked');
    var area = areaNode ? areaNode.value : "group";
    var ids = area === "marked" ? selectedPhraseIds() : [];
    if (area === "marked" && !ids.length) {
      result.textContent = "Внимание! Отметьте фразы для поиска по отмеченным.";
      return;
    }
    result.textContent = "Поиск…";
    var scopeNode = qs("[data-stopwords-scope]");
    var tabsNode = qs("[data-stopwords-tabs]");
    var searchScope = scopeNode ? scopeNode.value : "all";
    var currentOnly = tabsNode && tabsNode.value === "current";
    try {
      var payload = await api("/api/workspace/stopwords/apply", {
        method: "POST",
        body: formData({
          list_id: list.id,
          scope: searchScope,
          wordform: stopwordsWordform(),
          tab_id: currentOnly && KA.currentTabId ? String(KA.currentTabId() || 0) : "0",
          ids: ids.join(",")
        })
      });
      renderRows(result, payload.rows, "Совпадений нет.");
      setStatus("Стоп-слов найдено: " + payload.count);
    } catch (err) {
      result.textContent = "Ошибка: " + err.message;
    }
  }

  /* --- top thematic sites ---------------------------------------------- */

  var topicsEngine = "google";
  var topicsRows = [];
  var topicsSort = null;

  function topicsScopeFor(tab, selected) {
    if (selected.kind !== "group" && selected.kind !== "phrase") return null;
    var id = selected.kind === "group"
      ? Number(selected.id)
      : Number((selected.payload && selected.payload.group_id) || 0);
    if (!id) return null;
    var kind = tab === "clusters" ? "cluster" : "group";
    var node = KA.findNode((state.tabs[tab] || {}).nodes || [], id);
    return { kind: kind, id: id, name: node ? node.name || "" : "" };
  }

  function topicsScope() {
    var selected = state.selected;
    if (!selected) return null;
    if (selected.tab === "clusters") return topicsScopeFor("clusters", selected);
    if (selected.tab === "results") return topicsScopeFor("results", selected);
    return null;
  }

  function updateTopicsEngines() {
    qsa("[data-topics-engine]").forEach(function (button) {
      button.classList.toggle("active", button.dataset.topicsEngine === topicsEngine);
    });
  }

  function sortedTopics() {
    var rows = topicsRows.slice();
    if (!topicsSort) return rows;
    var key = topicsSort.key;
    var dir = topicsSort.dir;
    rows.sort(function (a, b) {
      var av = key === 1 ? String(a.url || "").toLowerCase() : Number(a[key === 2 ? "mentions" : "phrases"]);
      var bv = key === 1 ? String(b.url || "").toLowerCase() : Number(b[key === 2 ? "mentions" : "phrases"]);
      if (av < bv) return -1 * dir;
      if (av > bv) return 1 * dir;
      return 0;
    });
    return rows;
  }

  function renderTopics(host, rows) {
    topicsRows = rows.slice();
    host.textContent = "";
    if (!rows.length) {
      host.appendChild(el("p", "ka-hint", "Нет сайтов."));
      return;
    }
    var table = el("table", "");
    var head = el("thead", "");
    var headRow = el("tr", "");
    ["№", "URL", "Упоминаний в ТОП", "Запросов в ТОП"].forEach(function (label, index) {
      var th = el("th", "", label);
      if (index > 1) th.style.textAlign = "right";
      if (index > 0) {
        th.style.cursor = "pointer";
        th.dataset.topicsSort = String(index);
        if (topicsSort && topicsSort.key === index) {
          th.appendChild(el("span", "ka-topics-sort", topicsSort.dir > 0 ? " ▲" : " ▼"));
        }
        th.addEventListener("click", function () {
          if (topicsSort && topicsSort.key === index) {
            topicsSort.dir = -topicsSort.dir;
          } else {
            topicsSort = { key: index, dir: 1 };
          }
          renderTopics(host, topicsRows);
        });
      }
      headRow.appendChild(th);
    });
    head.appendChild(headRow);
    table.appendChild(head);
    var body = el("tbody", "");
    sortedTopics().forEach(function (row, index) {
      var tr = el("tr", "");
      tr.appendChild(el("td", "ka-topics-num", String(index + 1)));
      var cell = el("td", "");
      var link = el("a", "", row.url || "");
      link.href = row.url || "#";
      link.target = "_blank";
      link.rel = "noopener";
      cell.appendChild(link);
      tr.appendChild(cell);
      tr.appendChild(el("td", "ka-topics-num", String(row.mentions)));
      tr.appendChild(el("td", "ka-topics-num", String(row.phrases)));
      body.appendChild(tr);
    });
    table.appendChild(body);
    host.appendChild(table);
  }

  function topicsQuery() {
    var scope = qs("[data-topics-scope]");
    var raw = scope.value || "";
    var parts = raw.split(":");
    var scoped = parts.length === 2;
    var params = new URLSearchParams();
    params.set("engine", topicsEngine);
    // The original project-wide window only shows sites with 10+ mentions.
    // A cluster/group holds few phrases, so its tree keeps every site.
    params.set("min_occurrences", scoped ? "1" : "10");
    if (scoped) params.set(parts[0] === "group" ? "group_id" : "cluster_id", parts[1]);
    return { params: params, scoped: scoped, scope: scope };
  }

  async function loadTopics() {
    var host = qs("[data-topics-result]");
    var summary = qs("[data-topics-summary]");
    var query = topicsQuery();
    var scope = query.scope;
    var scoped = query.scoped;
    var scopeLabel = scoped && scope.options[scope.selectedIndex]
      ? scope.options[scope.selectedIndex].textContent
      : "весь проект";
    host.textContent = "Загрузка…";
    summary.textContent = "";
    try {
      var payload = await api("/api/workspace/topics?" + query.params.toString());
      summary.textContent = (payload.engine === "yandex" ? "Yandex" : "Google") +
        " · " + scopeLabel + " · " +
        (payload.min_occurrences > 1
          ? "минимум " + payload.min_occurrences + " упоминаний"
          : "все сайты");
      renderTopics(host, payload.rows || []);
    } catch (err) {
      host.textContent = "Ошибка: " + err.message;
    }
  }

  function exportTopics() {
    var query = topicsQuery();
    window.location.assign(
      "/api/workspace/topics.xlsx?" + query.params.toString()
    );
  }

  function openTopics() {
    var scope = qs("[data-topics-scope]");
    var selectedScope = topicsScope();
    topicsEngine = state.engine === "yandex" ? "yandex" : "google";
    topicsSort = null;
    scope.textContent = "";
    var all = el("option", "", "Весь проект");
    all.value = "";
    scope.appendChild(all);
    if (selectedScope) {
      var label = (selectedScope.kind === "cluster" ? "Кластер: " : "Группа: ") +
        (selectedScope.name || ("#" + selectedScope.id));
      var option = el("option", "", label);
      option.value = selectedScope.kind + ":" + selectedScope.id;
      scope.appendChild(option);
    }
    // The oracle ribbon button always builds the project-wide list; the
    // selected cluster/group stays available as an explicit scope option.
    scope.value = "";
    scope.disabled = !selectedScope;
    updateTopicsEngines();
    KA.openModal("topics");
    loadTopics();
  }

  /* --- flyouts and menu actions --------------------------------------- */

  function bindFlyouts() {
    qsa("[data-flyout]").forEach(function (button) {
      button.addEventListener("click", function (event) {
        event.stopPropagation();
        var host = button.closest(".ka-flyout-host");
        var open = host.classList.contains("open");
        qsa(".ka-flyout-host").forEach(function (item) { item.classList.remove("open"); });
        if (!open) host.classList.add("open");
        button.setAttribute("aria-expanded", String(!open));
      });
    });
    qsa(".ka-flyout [data-action]").forEach(function (button) {
      button.addEventListener("click", function () {
        qsa(".ka-flyout-host").forEach(function (item) { item.classList.remove("open"); });
      });
    });
  }

  function registerToolActions() {
    KA.registerAction("columns", openColumnsDialog);
    KA.registerAction("compare", openCompare);
    KA.registerAction("collect", function (source) {
      openCollect(source.dataset.kind || "suggestions", source.dataset.engine || state.engine);
    });
    KA.registerAction("serp-settings", openSerpSettings);
    KA.registerAction("geo", openGeo);
    qsa("[data-geo-tab]").forEach(function (button) {
      button.addEventListener("click", function () {
        qsa("[data-geo-tab]").forEach(function (item) {
          item.classList.toggle("active", item === button);
        });
        qsa("[data-geo-panel]").forEach(function (panel) {
          panel.hidden = panel.dataset.geoPanel !== button.dataset.geoTab;
        });
      });
    });
    qsa("[data-geo-run]").forEach(function (button) {
      button.addEventListener("click", runGeo);
    });
    KA.registerAction("positions", openPositions);
    KA.registerAction("positions-import", openPositionsImport);
    KA.registerAction("positions-prune", openPositionsPrune);
    KA.registerAction("positions-check", openPositionsCheck);
    KA.registerAction("settings", openSettingsDialog);
    KA.registerAction("autocheck-run", runAutoCheck);
    KA.registerAction("log", openLog);
    KA.registerAction("duplicates", function () {
      qs("[data-duplicates-result]").textContent = "";
      KA.openModal("duplicates");
    });
    KA.registerAction("stopwords", openStopwords);
    KA.registerAction("topics", openTopics);
    KA.registerAction("toolbar-more", function (source) {
      var pane = source.dataset.pane;
      var host = source.closest(".ka-pane").querySelector(".ka-dropdown");
      var button = host ? host.querySelector("[data-dropdown]") : null;
      if (button) button.click();
    });
    KA.registerAction("clear-urls", async function () {
      if (!window.confirm("Очистить загруженные URL поисковой выдачи?")) return;
      try {
        var payload = await api("/api/workspace/clear-urls", { method: "POST" });
        setStatus("Удалено URL-связей: " + (payload.removed || 0));
        await KA.reloadBothTabs();
      } catch (err) {
        setStatus("Ошибка: " + err.message, true);
      }
    });
  }

  /* --- init ------------------------------------------------------------ */

  function bindDuplicatesBatch() {
    var toggle = qs("[data-duplicates-exclude-list]");
    var batch = qs("[data-duplicates-batch]");
    if (toggle && batch) {
      toggle.addEventListener("click", function () { batch.hidden = !batch.hidden; });
    }
    var add = qs("[data-duplicates-batch-add]");
    var area = qs("[data-duplicates-batch-text]");
    if (!add || !area) return;
    add.addEventListener("click", function () {
      var input = qs("[data-duplicates-exclude]");
      var words = (input.value + "\n" + area.value).split(/[\n,;]+/)
        .map(function (word) { return word.trim(); })
        .filter(Boolean)
        .filter(function (word, index, all) { return all.indexOf(word) === index; });
      input.value = words.join(", ");
      area.value = "";
      if (batch) batch.hidden = true;
    });
  }

  function clusterModeSelect() {
    return qs('[data-modal="cluster"] select[name="mode"]');
  }

  function syncClusterModeRadios() {
    var select = clusterModeSelect();
    if (!select) return;
    qsa("[data-cluster-mode]").forEach(function (input) {
      input.checked = input.value === select.value;
    });
  }

  function persistClusterSettings() {
    var s = state.settings;
    var select = clusterModeSelect();
    var strength = qs('input[name="strength"]');
    var top = qs('select[name="top_n"]');
    api("/api/workspace/settings", {
      method: "POST",
      body: formData({
        mode: select ? select.value : (s.clusterMode || "hard"),
        strength: strength ? strength.value : s.clusterStrength,
        // «Всем» (0) — разовый режим прогона, в Properties пишем прошлый TOP.
        top_n: top && Number(top.value) > 0 ? top.value : (s.clusterTop || 20),
        migration: s.clusterMigration ? "1" : "0",
        site_clustering: s.clusterSite ? "1" : "0",
        extend_semantic: s.clusterExtendSemantic ? "1" : "0",
        use_markers: s.clusterMarkers ? "1" : "0",
        exclude_yandex_services: s.excludeYandexServices ? "1" : "0",
        exclude_main_pages: s.excludeMainPages ? "1" : "0",
        exclude_nps: s.excludeNps ? "1" : "0",
        exclude_spectr: s.excludeSpectr ? "1" : "0",
        exclude_new_results: s.excludeNewResults ? "1" : "0",
        exclude_list_urls: s.excludeListUrls ? "1" : "0",
        custom_urls: s.customUrls || ""
      })
    }).catch(function () { /* порог останется в localStorage */ });
  }

  function bindClusterParity() {
    qsa("[data-cluster-mode]").forEach(function (input) {
      input.addEventListener("change", function () {
        var select = clusterModeSelect();
        if (input.checked && select) select.value = input.value;
      });
    });
    var overlay = qs('[data-modal="cluster"]');
    var confirm = overlay ? qs('[data-confirm="cluster"]', overlay) : null;
    if (confirm) {
      // Capture: скрытый select обновить до обработчика workspace.js.
      confirm.addEventListener("click", function () {
        var checked = qs("[data-cluster-mode-group] input:checked");
        var select = clusterModeSelect();
        if (checked && select) select.value = checked.value;
        KA.saveSettings();
      }, true);
    }
    qsa('[data-action="cluster"]').forEach(function (button) {
      button.addEventListener("click", function () {
        setTimeout(syncClusterModeRadios, 0);
      });
    });
  }

  function bindDialogs() {
    qsa(".ka-engine").forEach(function (button) {
      button.addEventListener("click", function () {
        api("/api/workspace/engine", {
          method: "POST",
          body: formData({ engine: button.dataset.engine })
        }).catch(function () { /* движок останется в localStorage */ });
      });
    });
    qsa("[data-compare-source]").forEach(function (input) {
      input.addEventListener("change", function () {
        runCompare(compareIds.length >= 2 ? compareIds : selectedPhraseIds());
      });
    });
    var compareDepth = qs("[data-compare-depth]");
    if (compareDepth) {
      compareDepth.addEventListener("change", function () {
        if (compareIds.length >= 2) runCompare(compareIds);
      });
    }
    qsa("[data-compare-export]").forEach(function (button) {
      button.addEventListener("click", function () {
        if (compareIds.length < 2) return;
        var depthNode = qs("[data-compare-depth]");
        var depth = depthNode ? parseInt(depthNode.value, 10) || 10 : 10;
        var params = new URLSearchParams({
          ids: compareIds.join(","),
          top_n: String(depth),
          sources: compareEngine
        });
        window.location.href = "/api/workspace/compare.xlsx?" + params.toString();
      });
    });
    var tipsTargets = qs("[data-tips-target-tabs]");
    if (tipsTargets) {
      tipsTargets.addEventListener("click", function (event) {
        var button = event.target.closest("[data-tips-target]");
        if (!button) return;
        tipsTargetTabId = Number(button.dataset.tipsTarget) || 0;
        renderTipsTargetTabs();
      });
    }
    qsa("[data-tips-region-open]").forEach(function (button) {
      button.addEventListener("click", function () {
        var picker = qs("[data-tips-region-picker]");
        if (picker) picker.hidden = !picker.hidden;
      });
    });
    qsa("[data-tips-region-apply]").forEach(function (button) {
      button.addEventListener("click", function () {
        var checked = qs('[data-tips-region-picker] input[type="radio"]:checked');
        if (checked) {
          var idNode = qs("[data-tips-region-id]");
          if (idNode) idNode.value = checked.dataset.tipsRegionValue;
          var nameNode = qs("[data-tips-region-name]");
          if (nameNode) nameNode.textContent = checked.dataset.tipsRegionLabel || "—";
        }
        var picker = qs("[data-tips-region-picker]");
        if (picker) picker.hidden = true;
      });
    });
    qsa("[data-tips-alphabet]").forEach(function (input) {
      if (input.dataset.tipsAlphabet !== "custom") return;
      input.addEventListener("change", function () {
        var field = qs("[data-tips-custom]");
        if (field) field.hidden = !input.checked;
      });
    });
    qsa('input[name="columns-pane"]').forEach(function (input) {
      input.addEventListener("change", function () {
        if (!input.checked) return;
        columnsPane = input.value;
        fillColumnTabs();
        loadColumnChecklist();
      });
    });
    var columnsTab = qs("[data-columns-tab]");
    if (columnsTab) columnsTab.addEventListener("change", loadColumnChecklist);
    qsa('[data-confirm="columns"]').forEach(function (button) {
      button.addEventListener("click", saveColumnsDialog);
    });
    qsa('input[name="position-source"]').forEach(function (input) {
      input.addEventListener("change", function () {
        if (!input.checked) return;
        // Google geotarget ids and Yandex region ids share no code space.
        resetRegionSelection();
        expandedRegionCountries = {};
        syncPositionDevices();
      });
    });
    qsa("[data-position-legend]").forEach(function (button) {
      button.addEventListener("click", function () { KA.openModal("position-legend"); });
    });
    qsa("[data-position-choose-region]").forEach(function (button) {
      button.addEventListener("click", openRegionsDialog);
    });
    var regionSearch = qs("[data-region-search]");
    if (regionSearch) regionSearch.addEventListener("input", renderRegionRows);
    qsa('[data-confirm="region"]').forEach(function (button) {
      button.addEventListener("click", applyPickedRegion);
    });
    qsa('[data-confirm="position-column"]').forEach(function (button) {
      button.addEventListener("click", savePositionColumn);
    });
    var regionId = qs("[data-position-region-id]");
    if (regionId) {
      regionId.addEventListener("input", function () {
        qs("[data-position-region-name]").textContent = regionName(regionId.value);
      });
    }
    qsa('[data-confirm="settings"]').forEach(function (button) {
      button.addEventListener("click", saveSettingsDialog);
    });
    qsa("[data-settings-nav] button").forEach(function (button) {
      button.addEventListener("click", function () {
        qsa("[data-settings-nav] button").forEach(function (item) { item.classList.remove("active"); });
        button.classList.add("active");
        qsa("[data-settings-panel]").forEach(function (panel) {
          panel.hidden = panel.dataset.settingsPanel !== button.dataset.settingsSection;
        });
      });
    });
    var autoTab = qs("[data-autocheck-tab]");
    if (autoTab) {
      autoTab.addEventListener("change", function () {
        var previous = Number(state.settings.autoTabId || 0);
        if (previous && state.settings.autoTabSelections) {
          state.settings.autoTabSelections[previous] = qsa(
            "[data-autocheck-column]:checked"
          ).map(function (input) { return input.dataset.autocheckColumn; });
        }
        state.settings.autoTabId = Number(autoTab.value || 0);
        fillAutoCheckColumns();
      });
    }
    qsa("[data-collect-settings-tab]").forEach(function (button) {
      button.addEventListener("click", function () {
        qsa("[data-collect-settings-tab]").forEach(function (item) {
          item.classList.toggle("active", item === button);
          item.setAttribute("aria-selected", item === button ? "true" : "false");
        });
        qsa("[data-collect-settings-panel]").forEach(function (panel) {
          panel.hidden = panel.dataset.collectSettingsPanel !== button.dataset.collectSettingsTab;
        });
      });
    });
    qsa('[data-confirm="collect"]').forEach(function (button) {
      button.addEventListener("click", runCollect);
    });
    qsa('[data-confirm="collect-place"]').forEach(function (button) {
      button.addEventListener("click", runCollectPlace);
    });
    qsa('[data-confirm="ws-collect"]').forEach(function (button) {
      button.addEventListener("click", runWsCollect);
    });
    qsa('[data-confirm="serp-settings"]').forEach(function (button) {
      button.addEventListener("click", saveSerpSettings);
    });
    qsa("[data-serp-tab]").forEach(function (button) {
      button.addEventListener("click", function () {
        qsa("[data-serp-tab]").forEach(function (item) {
          item.classList.toggle("active", item === button);
        });
        qsa("[data-serp-panel]").forEach(function (panel) {
          panel.hidden = panel.dataset.serpPanel !== button.dataset.serpTab;
        });
      });
    });
    qsa("[data-region-open]").forEach(function (button) {
      button.addEventListener("click", function () {
        var picker = qs("[data-region-picker]");
        if (picker) picker.hidden = !picker.hidden;
      });
    });
    qsa("[data-region-add]").forEach(function (button) {
      button.addEventListener("click", addRegionPick);
    });
    qsa("[data-tips-tab]").forEach(function (button) {
      button.addEventListener("click", function () {
        qsa("[data-tips-tab]").forEach(function (item) {
          item.classList.toggle("active", item === button);
        });
        qsa("[data-tips-panel]").forEach(function (panel) {
          panel.hidden = panel.dataset.tipsPanel !== button.dataset.tipsTab;
        });
      });
    });
    qsa('[data-confirm="tips"]').forEach(function (button) {
      button.addEventListener("click", runTipsCollect);
    });
    qsa('[data-cancel="collect"]').forEach(function (button) {
      button.addEventListener("click", cancelCollect);
    });
    qsa("[data-cancel-collect-progress]").forEach(function (button) {
      button.addEventListener("click", cancelCollect);
    });
    var collectScope = qs("[data-collect-scope]");
    if (collectScope) {
      collectScope.addEventListener("change", function () {
        updateCollectHint(selectedPhraseIds());
      });
    }
    qsa('[data-confirm="duplicates"]').forEach(function (button) {
      button.addEventListener("click", runDuplicates);
    });
    qsa('[data-confirm="stopwords"]').forEach(function (button) {
      button.addEventListener("click", runStopwords);
    });
    qsa('input[name="stopwords-mode"]').forEach(function (input) {
      input.addEventListener("change", function () {
        if (!input.checked) return;
        stopwordsHint(input.value === "global"
          ? "Глобальные списки: редактирование. Поиск — по локальным."
          : "");
        loadStopwords(input.value);
      });
    });
    var stopwordsListSelect = qs("[data-stopwords-list]");
    if (stopwordsListSelect) {
      stopwordsListSelect.addEventListener("change", function () {
        stopwordsState.listId = Number(stopwordsListSelect.value) || 0;
        renderStopwordsWords();
      });
    }
    var stopwordsFilter = qs("[data-stopwords-filter]");
    if (stopwordsFilter) stopwordsFilter.addEventListener("input", renderStopwordsWords);
    // ka: add через Enter в поле ввода (кнопки «Добавить» в оракуле нет)
    var stopwordsNew = qs("[data-stopwords-new]");
    if (stopwordsNew) {
      stopwordsNew.addEventListener("keydown", function (event) {
        if (event.key === "Enter") {
          event.preventDefault();
          addStopwordField();
        }
      });
    }
    qsa("[data-stopwords-add-list]").forEach(function (button) {
      button.addEventListener("click", function () {
        var batch = qs("[data-stopwords-batch]");
        var area = qs("[data-stopwords-batch-text]");
        if (!batch.hidden && area.value.trim()) {
          addStopwordsBatch();
          return;
        }
        batch.hidden = !batch.hidden;
        if (!batch.hidden) area.focus();
      });
    });
    qsa("[data-stopwords-batch-add]").forEach(function (button) {
      button.addEventListener("click", addStopwordsBatch);
    });
    qsa("[data-stopwords-remove]").forEach(function (button) {
      button.addEventListener("click", removeStopwords);
    });
    qsa("[data-stopwords-list-create]").forEach(function (button) {
      button.addEventListener("click", createStopwordList);
    });
    qsa("[data-stopwords-list-delete]").forEach(function (button) {
      button.addEventListener("click", deleteStopwordList);
    });
    qsa("[data-compare-engine]").forEach(function (button) {
      button.addEventListener("click", function () {
        compareEngine = button.dataset.compareEngine === "yandex" ? "yandex" : "google";
        updateCompareEngines();
        renderComparePayload();
      });
    });
    qsa("[data-topics-engine]").forEach(function (button) {
      button.addEventListener("click", function () {
        topicsEngine = button.dataset.topicsEngine;
        updateTopicsEngines();
        loadTopics();
      });
    });
    var topicsScope = qs("[data-topics-scope]");
    if (topicsScope) topicsScope.addEventListener("change", loadTopics);
    qsa("[data-topics-export]").forEach(function (button) {
      button.addEventListener("click", exportTopics);
    });
    qsa("[data-positions-import-run]").forEach(function (button) {
      button.addEventListener("click", function () { runPositionsImport(button); });
    });
    qsa("[data-positions-create-column]").forEach(function (button) {
      button.addEventListener("click", openPositionColumnDialog);
    });
    document.addEventListener("ka:position-column-created", function () {
      var overlay = qs('[data-modal="positions-import"]');
      if (overlay && !overlay.hidden) loadPositionColumns(overlay);
    });
    qsa("[data-positions-inspect]").forEach(function (button) {
      button.addEventListener("click", function () { inspectPositionsFile(button); });
    });
    qsa("[data-positions-file]").forEach(function (input) {
      input.addEventListener("change", function () {
        resetPositionsMapping(input.closest(".ka-overlay"));
      });
    });
    qsa("[data-positions-prune-run]").forEach(function (button) {
      button.addEventListener("click", function () { runPositionsPrune(button); });
    });
    qsa("[data-positions-before]").forEach(function (input) {
      input.addEventListener("change", function () {
        var overlay = input.closest(".ka-overlay");
        delete overlay.dataset.positionsConfirmed;
        var run = qs("[data-positions-prune-run]", overlay);
        if (run) run.textContent = "Удалить";
        previewPositionsPrune(overlay);
      });
    });
    qsa("[data-positions-check-run]").forEach(function (button) {
      button.addEventListener("click", function () { runPositionsCheck(button); });
    });
    bindDuplicatesBatch();
    bindClusterParity();
  }

  function init() {
    bindTabs();
    bindDropdowns();
    bindFlyouts();
    bindDialogs();
    registerToolActions();
    // Project-stored defaults (strength/mode/TOP/migration) feed the ribbon
    // spinner and the clustering dialog, so load them with the workspace.
    loadServerSettings().then(syncExportLinks);
    // 3.1/3.6: the active engine lives in Properties; restore it after a
    // restart and keep the per-engine collect TOP/region in the same payload.
    loadEngineState();
    loadBalance();
    // Column dropdowns are filled after the first tree load.
    var timer = setInterval(function () {
      if (state.tabs.clusters.columns.length && state.tabs.results.columns.length) {
        buildColumnDropdown("clusters");
        buildColumnDropdown("results");
        var googleColumns = state.tabs.clusters.columns
          .concat(state.tabs.results.columns)
          .some(function (column) {
            return column.position_column && Number(column.parsing_type) === 0;
          });
        if (googleColumns) ensureGoogleRegions();
        clearInterval(timer);
      }
    }, 300);
  }

  init();
})();
