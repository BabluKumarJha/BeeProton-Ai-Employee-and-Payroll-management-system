/* Page script: templates/app/employee_filters.html */
(function () {
    "use strict";
    // Click a row to open the employee profile (Ctrl/Cmd-click opens a new tab).
    document.querySelectorAll(".ef-row").forEach(function (row) {
        row.addEventListener("click", function (e) {
            if (e.target.closest("a, button")) { return; }
            if (window.getSelection && String(window.getSelection())) { return; }
            if (e.ctrlKey || e.metaKey) { window.open(row.dataset.href, "_blank", "noopener"); } else { window.location = row.dataset.href; }
        });
    });
})();
