/* Global content-task strip and monitor.
 *
 * Polling is the only transport.  The strip is part of the application shell,
 * so it keeps reporting the last durable job state when another page or card
 * is open.  Offline/unknown is not rendered as stopped.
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
    tasks: [],
    worker: null,
    detached: [],
    selectedId: "",
    detail: null,
    events: [],
    source: null,
    polling: false,
    timer: null
  };

  var STATE_LABELS = {
    queued: "в очереди",
    collecting: "сбор",
    waiting_agent: "ожидает исполнителя",
    running: "выполняется",
    waiting_user: "нужно решение",
    pausing: "пауза запрошена",
    cancelling: "отмена запрошена",
    paused: "пауза",
    succeeded: "готово",
    failed: "ошибка",
    cancelled: "отменено",
    stale: "устарело"
  };

  var GOAL_LABELS = {
    references: "референсы",
    brief: "бриф",
    draft: "бриф + черновик"
  };

  var PHASE_LABELS = {
    queued: "очередь",
    capture: "сохранение тел",
    authoring: "ожидает brief/map и self-check",
    done: "завершено",
    cancelled: "отменено"
  };

  var EVENT_LABELS = {
    task_queued: "задача принята",
    authoring_requested: "референсы сохранены · ожидается автор",
    worker_started: "worker принял",
    request_reserved: "запрос зарезервирован",
    capture_saved: "ответ сохранён",
    capture_partial: "ответ сохранён частично",
    capture_recovered: "ответ восстановлен",
    capture_failed: "ошибка ответа",
    capture_unknown: "доставка неизвестна",
    pause_requested: "пауза запрошена",
    task_paused: "пауза подтверждена",
    cancel_requested: "отмена запрошена",
    task_cancelled: "отмена подтверждена",
    task_resumed: "продолжение",
    task_waiting_user: "нужно решение",
    task_succeeded: "цель завершена",
    task_limited: "принят ограниченный набор",
    recovery_requested: "решение принято",
    recovery_skipped: "источник пропущен"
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

  function label(value) {
    return STATE_LABELS[value] || value || "—";
  }

  function phaseLabel(value) {
    return PHASE_LABELS[value] || value || "—";
  }

  function goalLabel(value) {
    return GOAL_LABELS[value] || value || "—";
  }

  function findTask(taskId) {
    return state.tasks.find(function (task) { return task.taskId === taskId; }) || null;
  }

  function selectedTask() {
    return findTask(state.selectedId);
  }

  function summaryCounts() {
    var active = 0;
    var attention = 0;
    state.tasks.forEach(function (task) {
      if (["succeeded", "failed", "cancelled", "stale"].indexOf(task.state) === -1) {
        active += 1;
      }
      if (["waiting_user", "failed", "stale"].indexOf(task.state) !== -1) {
        attention += 1;
      }
    });
    return { active: active, attention: attention };
  }

  function updateStrip(error) {
    var dot = qs("[data-task-dot]");
    var text = qs("[data-task-strip-text]");
    if (!dot || !text) return;
    dot.className = "ka-task-dot";
    if (error) {
      text.textContent = "Контент-задачи: нет связи";
      dot.classList.add("unknown");
      return;
    }
    var counts = summaryCounts();
    if (!state.tasks.length) {
      text.textContent = "Контент-задачи: нет";
      return;
    }
    var worker = state.worker && state.worker.status === "online" ? "online" : "unknown";
    text.textContent =
      "Задачи: активных " + counts.active + " · внимание " + counts.attention
      + " · worker " + worker;
    if (counts.attention) dot.classList.add("attention");
    else if (counts.active) dot.classList.add("active");
    else dot.classList.add("unknown");
  }

  async function refresh(forceSelect) {
    if (state.polling) return;
    state.polling = true;
    try {
      var payload = await api("/api/content/tasks");
      state.tasks = payload.tasks || [];
      state.worker = payload.worker || null;
      state.detached = payload.detached || [];
      updateStrip("");
      if (state.selectedId && !findTask(state.selectedId)) {
        state.selectedId = "";
      }
      if (!state.selectedId && (forceSelect || !qs('[data-modal="content-tasks"]').hidden)) {
        var preferred = state.tasks.find(function (task) {
          return ["succeeded", "failed", "cancelled", "stale"].indexOf(task.state) === -1;
        }) || state.tasks[0];
        if (preferred) state.selectedId = preferred.taskId;
      }
      render();
      if (state.selectedId && !qs('[data-modal="content-tasks"]').hidden) {
        await loadEvents(state.selectedId);
      }
    } catch (err) {
      updateStrip(err.message);
      var summary = qs("[data-task-monitor-summary]");
      if (summary) summary.textContent = "Монитор недоступен: " + err.message;
    } finally {
      state.polling = false;
    }
  }

  function render() {
    renderSummary();
    renderList();
    renderDetail();
  }

  function renderSummary() {
    var host = qs("[data-task-monitor-summary]");
    if (!host) return;
    var counts = summaryCounts();
    var worker = state.worker || {};
    var health = worker.status === "online"
      ? "worker online"
      : ("worker unknown" + (worker.lastHeartbeatAt
        ? " · последний heartbeat " + worker.lastHeartbeatAt
        : " · heartbeat не получен"));
    host.textContent =
      "Активных: " + counts.active + " · требуют внимания: " + counts.attention
      + " · " + health + " · " + state.tasks.length + " записей"
      + (state.detached.length
        ? " · вне текущего проекта: " + state.detached.map(function (item) {
          return item.path + " (активных " + item.active + ", внимание " + item.attention + ")";
        }).join("; ")
        : "");
    host.classList.toggle("ka-task-unknown", worker.status !== "online");
  }

  function renderList() {
    var host = qs("[data-task-list]");
    if (!host) return;
    clear(host);
    if (!state.tasks.length) {
      host.appendChild(elem("p", "ka-hint", "Задач нет."));
      return;
    }
    state.tasks.slice().reverse().forEach(function (task) {
      var button = elem("button", "ka-task-item");
      button.type = "button";
      if (task.taskId === state.selectedId) button.classList.add("active");
      button.appendChild(elem(
        "span",
        "ka-task-item-title",
        task.pageTitle || task.pageId
      ));
      button.appendChild(elem(
        "span",
        "ka-task-item-meta",
        label(task.state) + " · " + goalLabel(task.goal)
          + " · " + phaseLabel(task.phase)
          + " · " + task.progress.captured + "/" + task.progress.selected
      ));
      button.addEventListener("click", function () {
        state.selectedId = task.taskId;
        state.events = [];
        render();
        loadEvents(task.taskId);
      });
      host.appendChild(button);
    });
  }

  function renderDetail() {
    var host = qs("[data-task-detail]");
    var controls = {
      pause: qs('[data-task-control="pause"]'),
      cancel: qs('[data-task-control="cancel"]'),
      resume: qs('[data-task-control="resume"]')
    };
    if (!host) return;
    clear(host);
    var task = selectedTask();
    if (!task) {
      host.appendChild(elem("p", "ka-hint", "Задача не выбрана."));
      Object.keys(controls).forEach(function (key) { controls[key].hidden = true; });
      return;
    }
    host.appendChild(elem("h3", "ka-content-title", task.pageTitle || task.pageId));
    host.appendChild(elem("p", "ka-hint", "pageId: " + task.pageId + " · taskId: " + task.taskId));
    host.appendChild(elem("p", "", "Состояние: " + label(task.state) + " · фаза: " + phaseLabel(task.phase)));
    if (task.requestedState) {
      host.appendChild(elem(
        "p",
        "ka-content-warning",
        "Запрошено: " + label(task.requestedState) + " · ожидает подтверждения worker"
      ));
    }
    if (task.failureReason) {
      host.appendChild(elem("p", "ka-task-error", "Причина: " + task.failureReason));
    }
    host.appendChild(elem(
      "p",
      "ka-hint",
      "Снимок: " + task.plan.inputSnapshotId
        + " · engine: " + task.plan.engine
        + " · глубина: " + task.plan.depth
        + " · N: " + task.plan.referencesRequested
    ));
    host.appendChild(elem(
      "p",
      "",
      "URL: " + task.progress.captured + " сохранено из " + task.progress.selected
        + " · partial: " + task.progress.partial
        + " · failed: " + task.progress.failed
        + " · unknown: " + task.progress.unknown
        + " · reserved: " + task.progress.reserved
        + " · in-flight: " + task.progress.inFlight
        + " · remaining: " + task.progress.remaining
    ));
    if (task.result) {
      host.appendChild(elem(
        "p",
        "",
        "Результат: " + (task.result.goalCompleted ? "цель выполнена" : "не выполнена")
          + " · captured " + task.result.captured
          + " · failed " + (task.result.failed || task.progress.failed || 0)
      ));
    }
    if ((task.captures || []).length) {
      var list = elem("ul", "ka-task-captures");
      task.captures.forEach(function (capture) {
        var item = elem("li");
        item.appendChild(elem(
          "span",
          "",
          (capture.title || "(без заголовка)") + " · " + capture.url
            + (capture.truncated ? " · truncated" : "")
        ));
        if (capture.sourceVersionId) {
          var open = elem("button", "ka-task-capture-link", "тело");
          open.type = "button";
          open.addEventListener("click", function () {
            openSource(capture.sourceVersionId);
          });
          item.appendChild(document.createTextNode(" · "));
          item.appendChild(open);
        }
        list.appendChild(item);
      });
      host.appendChild(list);
    }
    if (task.state === "waiting_user") {
      var recovery = elem("div", "ka-task-recovery");
      recovery.appendChild(elem("h4", "", "Решение по ошибке"));
      recovery.appendChild(elem(
        "p",
        "ka-hint",
        "Повтор неизвестного запроса может списать его ещё раз. "
          + "Замена URL берётся только из снимка задачи."
      ));
      (task.attempts || []).forEach(function (attempt) {
        if (["failed", "partial", "unknown"].indexOf(attempt.status) === -1
            || attempt.resolution) return;
        var row = elem("div", "ka-task-recovery-row");
        row.appendChild(elem(
          "span",
          "",
          attempt.status + " · " + attempt.url
            + (attempt.errorKind ? " · " + attempt.errorKind : "")
        ));
        if (attempt.status === "unknown") {
          var paid = elem("button", "ka-task-capture-link", "повторить (платно)");
          paid.type = "button";
          paid.addEventListener("click", function () {
            if (!window.confirm("Запрос мог быть списан. Повторить его ещё раз?")) return;
            recoverTask(task.taskId, "retry_unknown", attempt.attemptId, "", true);
          });
          row.appendChild(paid);
        } else {
          var retry = elem("button", "ka-task-capture-link", "повторить");
          retry.type = "button";
          retry.addEventListener("click", function () {
            recoverTask(task.taskId, "retry", attempt.attemptId);
          });
          row.appendChild(retry);
          if (attempt.errorKind === "save_failed") {
            var local = elem("button", "ka-task-capture-link", "сохранить локально");
            local.type = "button";
            local.addEventListener("click", function () {
              recoverTask(task.taskId, "local_save", attempt.attemptId);
            });
            row.appendChild(local);
          }
        }
        var replace = elem("button", "ka-task-capture-link", "заменить URL");
        replace.type = "button";
        replace.addEventListener("click", function () {
          var url = window.prompt("URL из снимка задачи (дополнительный запрос):");
          if (!url) return;
          if (!window.confirm("Замена добавит ещё один запрос. Подтвердить?")) return;
          recoverTask(task.taskId, "replace", attempt.attemptId, "", true, url);
        });
        row.appendChild(replace);
        var skip = elem("button", "ka-task-capture-link", "пропустить");
        skip.type = "button";
        skip.addEventListener("click", function () {
          var why = window.prompt("Причина пропуска источника:");
          if (!why) return;
          recoverTask(task.taskId, "skip", attempt.attemptId, why);
        });
        row.appendChild(skip);
        recovery.appendChild(row);
      });
      if (task.authoringRecovery) {
        var authoring = elem("div", "ka-task-recovery-row");
        authoring.appendChild(elem(
          "span",
          "",
          "LLM: " + (task.authoringRecovery.kind || "save_failed")
            + (task.authoringRecovery.available ? "" : " · результат недоступен")
        ));
        if (task.authoringRecovery.available) {
          var saveLocal = elem("button", "ka-task-capture-link", "сохранить локально");
          saveLocal.type = "button";
          saveLocal.addEventListener("click", function () {
            recoverTask(task.taskId, "local_save", "");
          });
          authoring.appendChild(saveLocal);
        } else if (task.authoringRecovery.action === "retry_unknown") {
          var retryAuthoring = elem("button", "ka-task-capture-link", "продолжить LLM (возможен повторный расход)");
          retryAuthoring.type = "button";
          retryAuthoring.addEventListener("click", function () {
            if (!window.confirm("Последний LLM-запрос мог быть списан. Продолжить с сохранённого этапа, сохранив неизвестный резерв?")) return;
            recoverTask(task.taskId, "retry_unknown", "", "", true);
          });
          authoring.appendChild(retryAuthoring);
        }
        recovery.appendChild(authoring);
      }
      if (task.authoringVersionApproval && task.authoringVersionApproval.available) {
        var versionRow = elem("div", "ka-task-recovery-row");
        versionRow.appendChild(elem(
          "span",
          "",
          "Версия: пересчитать "
            + ((task.authoringVersionApproval.requiresRecompute || []).join(", ") || "все этапы")
            + ((task.authoringVersionApproval.reusable || []).length
              ? " · переиспользовать: " + task.authoringVersionApproval.reusable.join(", ")
              : "")
        ));
        var approveVersion = elem("button", "ka-task-capture-link", "согласовать пересчёт");
        approveVersion.type = "button";
        approveVersion.addEventListener("click", function () {
          var approval = task.authoringVersionApproval;
          if (!window.confirm(
            "Пересчитать этапы: " + (approval.requiresRecompute || []).join(", ")
              + "? До согласия платных вызовов не было."
          )) return;
          recoverTask(task.taskId, "approve_version", "", "", false, "", approval.digest);
        });
        versionRow.appendChild(approveVersion);
        recovery.appendChild(versionRow);
      }
      var limited = elem("button", "ka-task-capture-link", "принять ограниченный набор");
      limited.type = "button";
      limited.addEventListener("click", function () {
        var why = window.prompt("Почему набор считается достаточным?");
        if (!why) return;
        recoverTask(task.taskId, "accept_limits", "", why);
      });
      recovery.appendChild(limited);
      host.appendChild(recovery);
    }

    var terminal = ["succeeded", "failed", "cancelled", "stale"].indexOf(task.state) !== -1;
    controls.pause.hidden = terminal
      || ["paused", "pausing", "cancelling", "waiting_user"].indexOf(task.state) !== -1;
    controls.cancel.hidden = terminal || task.state === "cancelling";
    controls.resume.hidden = task.state !== "paused";
    controls.pause.disabled = !!task.requestedState;
    controls.cancel.disabled = task.state === "cancelling";
    controls.resume.disabled = !!task.requestedState;
  }

  async function loadEvents(taskId) {
    if (!taskId || taskId !== state.selectedId) return;
    try {
      var payload = await api(
        "/api/content/tasks/" + encodeURIComponent(taskId) + "/events?after=0&limit=200"
      );
      if (taskId !== state.selectedId) return;
      state.events = payload.events || [];
      renderEvents();
    } catch (err) {
      var host = qs("[data-task-events]");
      if (!host) return;
      clear(host);
      host.appendChild(elem("p", "ka-task-error", "События недоступны: " + err.message));
    }
  }

  function renderEvents() {
    var host = qs("[data-task-events]");
    if (!host) return;
    clear(host);
    if (!state.events.length) {
      host.appendChild(elem("p", "ka-hint", "Событий пока нет."));
      return;
    }
    state.events.slice().reverse().forEach(function (event) {
      var row = elem("div", "ka-task-event");
      row.appendChild(elem("span", "ka-task-event-seq", event.sequence));
      row.appendChild(elem(
        "span",
        "ka-task-event-type",
        EVENT_LABELS[event.type] || event.type
      ));
      var data = [];
      if (event.url) data.push(event.url);
      if (event.title) data.push(event.title);
      if (event.reason) data.push(event.reason);
      if (event.error) data.push(event.error);
      if (event.bytes !== undefined) data.push(event.bytes + " байт");
      if (!data.length && event.at) data.push(event.at);
      row.appendChild(elem("span", "ka-task-event-data", data.join(" · ")));
      host.appendChild(row);
    });
  }

  async function openSource(sourceVersionId) {
    var body = qs("[data-source-body]");
    var meta = qs("[data-source-meta]");
    var more = qs("[data-source-more]");
    if (!body || !meta) return;
    body.textContent = "Загрузка сохранённого тела…";
    meta.textContent = "sourceVersionId: " + sourceVersionId;
    if (more) more.hidden = true;
    KA.openModal("content-source");
    state.source = { id: sourceVersionId, nextOffset: 0, content: "" };
    try {
      var payload = await api(
        "/api/content/sources/" + encodeURIComponent(sourceVersionId)
        + "?offset=0&limit=4000"
      );
      state.source.content = payload.content || "";
      state.source.nextOffset = payload.nextOffset;
      body.textContent = state.source.content;
      var info = payload.meta || {};
      meta.textContent =
        "sourceVersionId: " + sourceVersionId
        + " · provider: " + (info.provider || "—")
        + " · status: " + (info.captureStatus || "—")
        + " · http: " + (info.httpStatus === null ? "—" : info.httpStatus)
        + " · bytes: " + (info.cleanBytes || 0)
        + " · language: unknown"
        + (info.truncated ? " · truncated" : "")
        + " · " + (payload.totalChars || 0) + " символов";
      meta.appendChild(document.createElement("br"));
      meta.appendChild(document.createTextNode(
        (info.title || "(без заголовка)") + " · " + (info.requestedUrl || "")
      ));
      if (more) more.hidden = payload.nextOffset === null;
    } catch (err) {
      body.textContent = "Тело недоступно: " + err.message;
    }
  }

  async function loadMoreSource() {
    var source = state.source;
    if (!source || source.nextOffset === null) return;
    var body = qs("[data-source-body]");
    var more = qs("[data-source-more]");
    if (more) more.disabled = true;
    try {
      var payload = await api(
        "/api/content/sources/" + encodeURIComponent(source.id)
        + "?offset=" + source.nextOffset + "&limit=4000"
      );
      source.content += payload.content || "";
      source.nextOffset = payload.nextOffset;
      body.textContent = source.content;
      if (more) {
        more.hidden = payload.nextOffset === null;
        more.disabled = false;
      }
    } catch (err) {
      if (more) more.disabled = false;
      setStatus("Продолжение тела недоступно: " + err.message, true);
    }
  }

  async function recoverTask(taskId, action, attemptId, reason, allowPaid, candidateUrl, versionDigest) {
    var task = selectedTask();
    var buttons = qsa("[data-task-recover], [data-task-control]");
    buttons.forEach(function (button) { button.disabled = true; });
    try {
      await api(
        "/api/content/tasks/" + encodeURIComponent(taskId) + "/recover",
        {
          method: "POST",
          body: formData({
            action: action,
            attempt_id: attemptId || "",
            reason: reason || "",
            allow_paid: allowPaid ? "1" : "",
            candidate_url: candidateUrl || "",
            version_digest: versionDigest || "",
            expected_job_revision: task ? task.jobRevision : ""
          })
        }
      );
      setStatus("Решение сохранено: " + action + " · worker продолжит с учётом лимита");
      await refresh();
    } catch (err) {
      setStatus("Решение отклонено: " + err.message, true);
    } finally {
      buttons.forEach(function (button) { button.disabled = false; });
      renderDetail();
    }
  }

  async function controlTask(action) {
    var task = selectedTask();
    if (!task) return;
    var buttons = qsa("[data-task-control]");
    buttons.forEach(function (button) { button.disabled = true; });
    try {
      await api(
        "/api/content/tasks/" + encodeURIComponent(task.taskId) + "/" + action,
        { method: "POST", body: formData({}) }
      );
      setStatus("Команда отправлена: " + action + " · подтверждение придёт от worker");
      await refresh();
    } catch (err) {
      setStatus("Ошибка команды: " + err.message, true);
    } finally {
      buttons.forEach(function (button) { button.disabled = false; });
      renderDetail();
    }
  }

  function openMonitor() {
    KA.openModal("content-tasks");
    refresh(true);
  }

  function bind() {
    qsa("[data-task-control]").forEach(function (button) {
      button.addEventListener("click", function () {
        controlTask(button.dataset.taskControl);
      });
    });
    var refreshButton = qs("[data-task-refresh]");
    if (refreshButton) refreshButton.addEventListener("click", function () { refresh(); });
    var more = qs("[data-source-more]");
    if (more) more.addEventListener("click", loadMoreSource);
    state.timer = setInterval(function () {
      if (!document.hidden) refresh();
    }, 1500);
  }

  KA.registerAction("content-tasks", openMonitor);
  bind();
  refresh();
})();
