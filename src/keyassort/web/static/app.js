/* keyassort-oss web UI — minimal vanilla JS, no dependencies, works offline. */
(function () {
  "use strict";

  /* Confirmation dialogs for destructive forms. */
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || !form.dataset || !form.dataset.confirm) {
      return;
    }
    if (!window.confirm(form.dataset.confirm)) {
      event.preventDefault();
    }
  });

  /* Flash messages disappear on their own; they stay readable long enough. */
  var flash = document.querySelector("[data-flash]");
  if (flash) {
    window.setTimeout(function () {
      flash.style.transition = "opacity .4s ease";
      flash.style.opacity = "0";
      window.setTimeout(function () {
        if (flash.parentNode) {
          flash.parentNode.removeChild(flash);
        }
      }, 450);
    }, 6000);
  }

  /* Progressive enhancement: pagination and in-group search reload only the
     phrase table. Without JS the same URLs render a full page. */
  function swapFragment(url, targetSelector) {
    var target = document.querySelector(targetSelector || "#phrases-panel");
    if (!target) {
      window.location.href = url;
      return;
    }
    target.classList.add("loading");
    fetch(url, {
      credentials: "same-origin",
      headers: { "X-Requested-With": "fetch" }
    })
      .then(function (response) {
        if (!response.ok) {
          throw new Error("HTTP " + response.status);
        }
        return response.text();
      })
      .then(function (html) {
        var holder = document.createElement("div");
        holder.innerHTML = html;
        var fresh = holder.querySelector("#phrases-panel") || holder;
        target.replaceWith(fresh);
        if (window.history && window.history.replaceState) {
          window.history.replaceState(null, "", url);
        }
      })
      .catch(function () {
        window.location.href = url;
      });
  }

  document.addEventListener("click", function (event) {
    var link = event.target.closest ? event.target.closest("[data-fragment-link]") : null;
    if (!link) {
      return;
    }
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) {
      return;
    }
    event.preventDefault();
    swapFragment(link.getAttribute("href"));
  });

  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || !form.classList || !form.classList.contains("js-fragment")) {
      return;
    }
    event.preventDefault();
    var params = new URLSearchParams(new FormData(form));
    var action = form.getAttribute("action") || window.location.pathname;
    swapFragment(action + "?" + params.toString(), form.dataset.target);
  });
})();
