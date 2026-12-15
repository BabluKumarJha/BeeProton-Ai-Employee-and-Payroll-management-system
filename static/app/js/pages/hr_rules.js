/* Page script: templates/app/hr_rules.html */
(function () {
    "use strict";
    var tabs = document.querySelectorAll(".hr-rules .rules-tab");
    var panes = document.querySelectorAll(".hr-rules .rules-pane");
    var form = document.getElementById("rulesForm");
    var tabInput = document.getElementById("activeTabInput");
    var saveBar = document.getElementById("saveBar");
    var root = document.querySelector(".hr-rules");
    var formTabs = (root.dataset.formTabs || "").split(",").filter(Boolean);
    var dirty = false;

    function show(key) {
        var found = false;
        panes.forEach(function (p) {
            var on = p.getAttribute("data-pane") === key;
            p.hidden = !on;
            if (on) found = true;
        });
        if (!found) return;
        tabs.forEach(function (t) {
            var on = t.getAttribute("data-tab") === key;
            t.classList.toggle("active", on);
            t.setAttribute("aria-selected", on ? "true" : "false");
            if (on && window.innerWidth < 992) t.scrollIntoView({ block: "nearest", inline: "center" });
        });
        if (tabInput && formTabs.indexOf(key) !== -1) tabInput.value = key;
        if (saveBar) saveBar.hidden = formTabs.indexOf(key) === -1;
        var url = new URL(window.location.href);
        url.searchParams.set("tab", key);
        window.history.replaceState(null, "", url);
    }

    tabs.forEach(function (t) {
        t.addEventListener("click", function () {
            show(t.getAttribute("data-tab"));
            if (window.innerWidth < 992) {
                document.querySelector(".hr-rules .col-lg-9").scrollIntoView({ behavior: "smooth", block: "start" });
            }
        });
    });
    document.querySelectorAll("[data-tab-link]").forEach(function (a) {
        a.addEventListener("click", function (e) { e.preventDefault(); show(a.getAttribute("data-tab-link")); });
    });

    show(root.dataset.activeTab);

    // Fields that only matter for one choice of another field
    // (e.g. "Fixed payout month" only when bonus is paid in a fixed month).
    document.querySelectorAll("[data-show-if]").forEach(function (box) {
        var ctrl = document.querySelector('[name="' + box.getAttribute("data-show-if") + '"]');
        if (!ctrl) return;
        function sync() { box.hidden = ctrl.value !== box.getAttribute("data-show-value"); }
        ctrl.addEventListener("change", sync);
        sync();
    });

    if (form) {
        // A wrong value in a hidden tab: open that tab so the browser can show the message.
        form.addEventListener("invalid", function (e) {
            var pane = e.target.closest(".rules-pane");
            if (pane && pane.hidden) show(pane.getAttribute("data-pane"));
        }, true);
        form.removeAttribute("novalidate");

        function markDirty() {
            if (dirty) return;
            dirty = true;
            var d = document.getElementById("dirtyFlag"), c = document.getElementById("cleanFlag");
            if (d) d.classList.remove("d-none");
            if (c) c.classList.add("d-none");
        }
        form.addEventListener("input", markDirty);
        form.addEventListener("change", markDirty);
        form.addEventListener("submit", function () { dirty = false; });
        window.addEventListener("beforeunload", function (e) {
            if (dirty) { e.preventDefault(); e.returnValue = ""; }
        });
    }
})();
