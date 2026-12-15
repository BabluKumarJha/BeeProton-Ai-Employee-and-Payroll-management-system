/* Page script: templates/app/openings_list.html */
(function () {
    "use strict";
    document.querySelectorAll(".op-row").forEach(function (row) {
        row.addEventListener("click", function (e) {
            if (e.target.closest("a, button, form, input, select, label")) { return; }
            if (window.getSelection && String(window.getSelection())) { return; }
            if (e.ctrlKey || e.metaKey) { window.open(row.dataset.href, "_blank", "noopener"); } else { window.location = row.dataset.href; }
        });
    });
})();
