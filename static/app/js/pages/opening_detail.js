/* Page script: templates/app/opening_detail.html */
(function () {
    "use strict";
    document.querySelectorAll(".op-crow").forEach(function (row) {
        row.addEventListener("click", function (e) {
            if (e.target.closest("a")) { return; }
            window.location = row.dataset.href;
        });
    });
})();
