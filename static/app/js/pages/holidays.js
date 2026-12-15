/* Page script: templates/app/holidays.html */
(function () {
    "use strict";
    var all = document.getElementById("checkAll");
    if (all) {
        all.addEventListener("change", function () {
            document.querySelectorAll(".row-check").forEach(function (c) { c.checked = all.checked; });
        });
    }
})();
function confirmBulk() {
    var n = document.querySelectorAll(".row-check:checked").length;
    if (!n) { alert("Select at least one holiday."); return false; }
    return confirm("Delete " + n + " selected holiday(s)?");
}

document.querySelectorAll("[data-bulk-delete-form]").forEach(function (form) {
    form.addEventListener("submit", function (e) {
        if (!confirmBulk()) { e.preventDefault(); }
    });
});
