// Marks the page as scripted: the side menu folds into a panel only when the button that opens it will work.
document.documentElement.classList.add("js");

// HTMX response policy.
// - 4xx with an HTML fragment (validation, conflict, rate limit, wrong password on /login) is swapped in,
//   and so is a 503 with Retry-After (a busy row lock; the fragment says to repeat).
// - 401 elsewhere and 403 carry HX-Redirect, and anything that is not HTML (JSON from the origin check) is never swapped.
// - Everything else that fails (5xx, dropped connection) gets a visible alert.
var ALERT_CLASS = "alert alert-error js-alert";
// the same mark as the server's error alerts (macros.html `alert_icon`)
var ALERT_ICON = '<svg class="ic" viewBox="0 0 20 20" aria-hidden="true" focusable="false" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 1.5h8L18.5 6v8L14 18.5H6L1.5 14V6z"/><path d="m7 7 6 6M13 7l-6 6"/></svg><span></span>';

function showAlert(text) {
  var box = document.querySelector(".js-alert");
  if (!box) {
    box = document.createElement("div");
    box.className = ALERT_CLASS;
    box.setAttribute("role", "alert");
    box.tabIndex = -1;
  }
  box.innerHTML = ALERT_ICON;
  box.querySelector("span").textContent = text;
  toast(box);
  box.focus();
}

// Every alert, from the server or from here, pops up in the #toasts stack (top right) and leaves after 15 seconds
// or on "Закрыть". An alert with an id leaves an empty box in its place: HTMX swaps the next answer into it.
var TOAST_MS = 15000;
var TOAST_LEAVE_MS = 200; // the length of the toast-out animation (main.css)

function toast(box) {
  var stack = document.getElementById("toasts");
  if (!stack) return;
  if (box.id) {
    var place = document.createElement("div");
    place.id = box.id;
    box.before(place);
    box.dataset.source = box.id;
    box.removeAttribute("id");
  }
  if (!box.querySelector("[data-dismiss]")) {
    box.insertAdjacentHTML("beforeend", '<button type="button" class="alert__close" data-dismiss aria-label="Закрыть">&times;</button>');
  }
  // a newer answer of the same place, or the same words again, replaces the old notice
  stack.querySelectorAll(".alert").forEach(function (old) {
    if (old !== box && ((box.dataset.source && old.dataset.source === box.dataset.source) || old.textContent === box.textContent)) old.remove();
  });
  stack.appendChild(box);
  setTimeout(function () { dismiss(box); }, TOAST_MS);
}

function dismiss(box) {
  if (!box.isConnected) return;
  if (box.contains(document.activeElement)) {
    var back = document.getElementById("slots-results") || document.getElementById("main");
    back.tabIndex = -1;
    back.focus({ preventScroll: true });
  }
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return box.remove();
  box.classList.add("is-leaving");
  setTimeout(function () { box.remove(); }, TOAST_LEAVE_MS);
}

function toastAll() {
  document.querySelectorAll("main .alert").forEach(toast);
}

toastAll(); // this script is deferred: the alerts of a full page load are already there

document.addEventListener("click", function (e) {
  var button = e.target.closest("[data-dismiss]");
  if (button) dismiss(button.closest(".alert"));
});

document.addEventListener("htmx:beforeRequest", function () {
  var box = document.querySelector(".js-alert");
  if (box) box.remove();
});

document.addEventListener("htmx:beforeSwap", function (e) {
  var xhr = e.detail.xhr;
  var status = xhr.status;
  var isHtml = (xhr.getResponseHeader("Content-Type") || "").indexOf("text/html") === 0;
  var isLogin = e.detail.pathInfo.requestPath === "/login";
  var busyRow = status === 503 && xhr.getResponseHeader("Retry-After") !== null; // a row lock is busy: the page says so
  var swappable = (status >= 400 && status < 500 && status !== 403 && (status !== 401 || isLogin)) || busyRow;
  if (swappable && isHtml) {
    e.detail.shouldSwap = true;
    e.detail.isError = false;
  } else if (status >= 400) {
    e.detail.shouldSwap = false;
  }
});

var VIEW_ONLY_TEXT = "Режим просмотра: изменения не сохраняются";

// A view-only visit: an ordinary form is not sent at all, so what was typed stays. HTMX forms are sent, the server
// refuses them with X-View-Only and nothing is swapped.
document.addEventListener("submit", function (e) {
  var form = e.target;
  if (!document.body.hasAttribute("data-view-only") || form.method !== "post") return;
  if (form.hasAttribute("data-view-allowed") || form.matches("[hx-post], [hx-put], [hx-patch], [hx-delete]")) return;
  e.preventDefault();
  e.stopImmediatePropagation();
  showAlert(VIEW_ONLY_TEXT);
}, true);

document.addEventListener("htmx:responseError", function (e) {
  var status = e.detail.xhr.status;
  if (e.detail.xhr.getResponseHeader("X-View-Only")) return showAlert(VIEW_ONLY_TEXT);
  if (e.detail.xhr.getResponseHeader("HX-Redirect")) return;
  showAlert(status >= 500 ? "Ошибка сервера. Повторите попытку позже." : "Запрос отклонён. Обновите страницу и повторите.");
});

document.addEventListener("htmx:sendError", function (e) {
  showAlert("Нет связи с сервером. Проверьте соединение и повторите.");
});

// After a swap the new alerts go to the stack, then focus moves to the first invalid field inside what was swapped in,
// otherwise to the row that was just replaced (it carries data-focus) or to the error alert.
document.addEventListener("htmx:afterSettle", function (e) {
  var scope = e.target;
  if (!scope.querySelector) return toastAll();
  var inside = function (selector) {
    return scope.matches(selector) ? scope : scope.querySelector(selector);
  };
  var target = inside("[aria-invalid='true']") || inside("[data-focus]") || inside(".alert-error");
  toastAll(); // before focusing: moving a focused element would blur it
  if (target) target.focus();
});

// Date fields: keep digits only and put the dots in (дд.мм.гггг) while typing.
document.addEventListener("input", function (e) {
  var el = e.target;
  if (!el.matches || !el.matches("[data-date-mask]")) return;
  var d = el.value.replace(/\D/g, "").slice(0, 8);
  el.value = d.length > 4 ? d.slice(0, 2) + "." + d.slice(2, 4) + "." + d.slice(4) : d.length > 2 ? d.slice(0, 2) + "." + d.slice(2) : d;
});

// Time fields: keep digits only and put the colon in (чч:мм) while typing.
document.addEventListener("input", function (e) {
  var el = e.target;
  if (!el.matches || !el.matches("[data-time-mask]")) return;
  var d = el.value.replace(/\D/g, "").slice(0, 4);
  el.value = d.length > 2 ? d.slice(0, 2) + ":" + d.slice(2) : d;
});

// Athlete picker (registrar, admin): the search results are plain HTML from the server; a click on one fills the hidden
// field that the page sends. `data-apply` names a form to submit once the choice is made.
document.addEventListener("alpine:init", function () {
  Alpine.data("athletePicker", function () {
    return {
      id: "",
      name: "",
      init: function () {
        this.id = this.$refs.id.value;
        this.name = this.$el.dataset.selectedName || "";
      },
      pick: function (e) {
        var item = e.target.closest("[data-athlete-id]");
        if (!item) return;
        this.id = item.dataset.athleteId;
        this.name = item.dataset.athleteName;
        var error = document.getElementById("athlete-error");
        if (error) error.textContent = "";
        this.closeList();
        this.$refs.search.value = this.name;
        this.$refs.search.focus();
        this.apply();
      },
      clear: function () {
        this.id = "";
        this.name = "";
        this.$refs.search.value = "";
        this.$refs.search.readOnly = false;
        this.$refs.search.focus();
        this.apply();
      },
      closeList: function () {
        htmx.trigger(this.$refs.search, "htmx:abort"); // a late answer must not reopen the list
        this.$refs.results.replaceChildren();
      },
      apply: function () {
        var form = this.$root.dataset.apply && document.querySelector(this.$root.dataset.apply);
        if (form) this.$nextTick(function () { htmx.trigger(form, "submit"); });
      }
    };
  });
});

// Long schedules are split by days: the heading of a day opens and closes its rows. The server marks the first
// day as open; without script every row stays visible.
function applyDays() {
  document.querySelectorAll(".day-toggle").forEach(function (button) {
    var open = button.getAttribute("aria-expanded") === "true";
    var rows = Array.from(button.closest("table").querySelectorAll("tbody tr"));
    for (var i = rows.indexOf(button.closest("tr")) + 1; i < rows.length; i++) {
      if (rows[i].classList.contains("ledger__day") || rows[i].id === "load-more-row") break;
      rows[i].hidden = !open;
    }
  });
}
applyDays();
document.addEventListener("click", function (e) {
  var button = e.target.closest(".day-toggle");
  if (!button) return;
  button.setAttribute("aria-expanded", button.getAttribute("aria-expanded") === "true" ? "false" : "true");
  applyDays();
});
document.addEventListener("htmx:afterSettle", applyDays);
