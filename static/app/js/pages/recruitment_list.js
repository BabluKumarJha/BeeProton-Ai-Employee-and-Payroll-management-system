/* Page script: templates/app/recruitment_list.html */
(function () {
    "use strict";
    // Click anywhere on a row to open the candidate profile (buttons / links in the row keep working).
    document.querySelectorAll(".rec-row").forEach(function (row) {
        row.addEventListener("click", function (e) {
            if (e.target.closest("a, button, form, input, select, label")) { return; }
            if (window.getSelection && String(window.getSelection())) { return; } // selecting text
            if (e.ctrlKey || e.metaKey) { window.open(row.dataset.href, "_blank", "noopener"); }
            else { window.location = row.dataset.href; }
        });
    });
})();
