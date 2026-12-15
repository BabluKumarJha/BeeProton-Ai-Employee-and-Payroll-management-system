/* =====================================================================
   BeeProton PeopleDesk - shared behaviour for every page
   No inline JavaScript is used anywhere: templates describe behaviour
   with data-* attributes and this file wires it up.

     data-confirm="Question?"   on a <form> or a submit button/link:
                                 ask in a pop-up before submitting / following
     data-toast                  pop-up message (partials/messages.html)
     data-autosubmit             on a <select>/<input>: submit its form on change
     data-width="42"             set the element's width to 42 %
     data-left="10 25"           set left to the sum of the numbers in %
     data-sidebar-toggle         open / close the menu on small screens
     data-sidebar-close          close the menu
   ===================================================================== */
(function () {
    "use strict";

    // ---- Confirmations: a styled pop-up instead of the browser's confirm() ----
    var confirmModal = null;
    var pendingAction = null;

    function buildConfirm() {
        var wrap = document.createElement("div");
        wrap.className = "modal fade bp-confirm";
        wrap.tabIndex = -1;
        wrap.setAttribute("aria-hidden", "true");
        wrap.setAttribute("aria-labelledby", "bpConfirmTitle");
        wrap.innerHTML =
            '<div class="modal-dialog modal-dialog-centered"><div class="modal-content">' +
            '<div class="modal-body"><span class="bp-confirm-icon"><i class="bi bi-question-lg"></i></span>' +
            '<div><h2 id="bpConfirmTitle">Please confirm</h2><p data-confirm-text></p></div></div>' +
            '<div class="modal-footer">' +
            '<button type="button" class="btn btn-outline-secondary" data-bs-dismiss="modal">Cancel</button>' +
            '<button type="button" class="btn btn-primary" data-confirm-ok>Yes, continue</button>' +
            "</div></div></div>";
        document.body.appendChild(wrap);
        wrap.querySelector("[data-confirm-ok]").addEventListener("click", function () {
            var action = pendingAction;
            pendingAction = null;
            confirmModal.hide();
            if (action) { action(); }
        });
        wrap.addEventListener("hidden.bs.modal", function () { pendingAction = null; });
        return wrap;
    }

    function isDanger(el) {
        var text = ((el && (el.textContent || el.value)) || "").toLowerCase();
        return !!el && (el.classList.contains("btn-danger") || el.classList.contains("btn-outline-danger") ||
            /delete|remove|disable|reject/.test(text));
    }

    function askConfirm(question, trigger, onYes) {
        if (!window.bootstrap || !window.bootstrap.Modal) {
            if (window.confirm(question)) { onYes(); }
            return;
        }
        var el = document.querySelector(".bp-confirm") || buildConfirm();
        if (!confirmModal) { confirmModal = new window.bootstrap.Modal(el); }
        var danger = isDanger(trigger);
        el.classList.toggle("is-danger", danger);
        el.querySelector("[data-confirm-text]").textContent = question;
        var ok = el.querySelector("[data-confirm-ok]");
        ok.className = "btn " + (danger ? "btn-danger" : "btn-primary");
        ok.textContent = danger ? "Yes, do it" : "Yes, continue";
        el.querySelector(".bp-confirm-icon i").className = danger ? "bi bi-exclamation-triangle" : "bi bi-question-lg";
        pendingAction = onYes;
        confirmModal.show();
        window.setTimeout(function () { ok.focus(); }, 200);
    }

    document.addEventListener("submit", function (event) {
        var form = event.target;
        if (form.dataset.bpConfirmed === "1") {
            delete form.dataset.bpConfirmed;
            return;
        }
        var submitter = event.submitter;
        var question = (submitter && submitter.getAttribute("data-confirm")) || form.getAttribute("data-confirm");
        if (!question) { return; }
        event.preventDefault();
        event.stopImmediatePropagation();
        askConfirm(question, submitter || form.querySelector("[type=submit]"), function () {
            form.dataset.bpConfirmed = "1";
            if (submitter && typeof form.requestSubmit === "function") {
                form.requestSubmit(submitter);
            } else if (typeof form.requestSubmit === "function") {
                form.requestSubmit();
            } else {
                form.submit();
            }
        });
    }, true);

    document.addEventListener("click", function (event) {
        var el = event.target.closest("a[data-confirm], button[data-confirm]:not([type='submit']):not(form button)");
        if (!el) { return; }
        if (el.dataset.bpConfirmed === "1") {
            delete el.dataset.bpConfirmed;
            return;
        }
        event.preventDefault();
        event.stopImmediatePropagation();
        askConfirm(el.getAttribute("data-confirm"), el, function () {
            if (el.tagName === "A" && el.href) {
                window.location.href = el.href;
            } else {
                el.dataset.bpConfirmed = "1";
                el.click();
            }
        });
    }, true);

    // ---- Pop-up messages (toasts) ----
    function closeToast(toast) {
        if (!toast || toast.classList.contains("is-leaving")) { return; }
        toast.classList.add("is-leaving");
        window.setTimeout(function () { toast.remove(); }, 230);
    }

    document.querySelectorAll("[data-toast]").forEach(function (toast, index) {
        var ms = parseInt(toast.getAttribute("data-autohide"), 10) || 0;
        var bar = toast.querySelector(".bp-toast-bar");
        if (ms > 0) {
            ms += index * 400;
            if (bar) { bar.style.animation = "bp-toast-timer " + ms + "ms linear forwards"; }
            var timer = window.setTimeout(function () { closeToast(toast); }, ms);
            toast.addEventListener("mouseenter", function () {
                window.clearTimeout(timer);
                if (bar) { bar.style.animationPlayState = "paused"; }
            });
        } else if (bar) {
            bar.hidden = true;
        }
    });

    document.addEventListener("click", function (event) {
        var close = event.target.closest("[data-toast-close]");
        if (close) { closeToast(close.closest("[data-toast]")); }
    });

    // ---- Auto-submit filters ----
    document.addEventListener("change", function (event) {
        var el = event.target;
        if (el.hasAttribute && el.hasAttribute("data-autosubmit") && el.form) {
            if (typeof el.form.requestSubmit === "function") { el.form.requestSubmit(); } else { el.form.submit(); }
        }
    });

    // ---- Sizes from data attributes ----
    function sum(value) {
        return String(value || "").split(/\s+/).reduce(function (total, part) {
            var n = parseFloat(part);
            return total + (isNaN(n) ? 0 : n);
        }, 0);
    }

    function applySizes(root) {
        (root || document).querySelectorAll("[data-width]").forEach(function (el) {
            el.style.width = Math.max(0, Math.min(100, sum(el.getAttribute("data-width")))) + "%";
        });
        (root || document).querySelectorAll("[data-left]").forEach(function (el) {
            el.style.left = sum(el.getAttribute("data-left")) + "%";
        });
    }
    window.bpApplySizes = applySizes;

    // ---- Sidebar on small screens ----
    function setNav(open) {
        document.body.classList.toggle("bp-nav-open", open);
        document.querySelectorAll("[data-sidebar-toggle]").forEach(function (btn) {
            btn.setAttribute("aria-expanded", open ? "true" : "false");
        });
    }

    document.addEventListener("click", function (event) {
        if (event.target.closest("[data-sidebar-toggle]")) {
            setNav(!document.body.classList.contains("bp-nav-open"));
        } else if (event.target.closest("[data-sidebar-close]")) {
            setNav(false);
        }
    });

    document.addEventListener("keydown", function (event) {
        if (event.key === "Escape") { setNav(false); }
    });

    applySizes(document);
})();
