/* Page script: templates/app/payroll.html */
(function () {
    "use strict";
    // Re-open at the row that was just changed (e.g. after "Mark paid").
    var hash = window.location.hash;
    if (hash && hash.indexOf("#row-") === 0) {
        var row = document.getElementById("pay-" + hash.slice(5));
        var box = document.getElementById("payrollScroll");
        if (row && box) {
            row.classList.add("row-target");
            box.scrollIntoView({block: "end"});
            box.scrollTop += row.getBoundingClientRect().top - box.getBoundingClientRect().top - box.clientHeight / 3;
        }
        // The success message is at the top of the page - repeat it as a toast.
        var alert = document.querySelector(".content-wrap > .mb-3 > .alert");
        if (alert) {
            var toast = document.createElement("div");
            toast.className = "payroll-toast " + alert.className.replace("alert-dismissible", "").replace("fade", "");
            toast.textContent = alert.textContent.trim();
            document.body.appendChild(toast);
            setTimeout(function () { toast.remove(); }, 5000);
        }
    }

    var checks = document.querySelectorAll(".pay-check");
    var all = document.getElementById("checkAllPay");
    var count = document.getElementById("selCount");
    var btn = document.getElementById("btnPaySelected");
    function refresh() {
        var n = document.querySelectorAll(".pay-check:checked").length;
        if (count) count.textContent = n;
        if (btn) btn.disabled = n === 0;
    }
    checks.forEach(function (c) { c.addEventListener("change", refresh); });
    if (all) {
        all.addEventListener("change", function () {
            checks.forEach(function (c) { c.checked = all.checked; });
            refresh();
        });
    }
    refresh();
})();

function confirmBulkPaid(event) {
    var scope = event.submitter ? event.submitter.value : "selected";
    if (scope === "filter") {
        return confirm("Mark ALL generated payroll in this view as PAID? They will be locked.");
    }
    var n = document.querySelectorAll(".pay-check:checked").length;
    return confirm("Mark " + n + " selected payroll record(s) as PAID? They will be locked.");
}

document.querySelectorAll("[data-bulk-paid-form]").forEach(function (form) {
    form.addEventListener("submit", function (e) {
        if (!confirmBulkPaid(e)) { e.preventDefault(); }
    });
});
