/* Page script: templates/app/opening_close.html */
(function () {
    "use strict";
    var form = document.getElementById("closeForm");
    // Candidate -> agency map so picking the hired candidate fills "Closed by agency".
    var agencyOf = {};
    document.querySelectorAll("[data-candidate-agency]").forEach(function (el) {
        agencyOf[el.dataset.candidate] = el.dataset.agency;
    });
    var agencySel = form.elements["closed_by_agency"], candSel = form.elements["closed_by_candidate"];
    candSel.addEventListener("change", function () {
        if (candSel.value in agencyOf) { agencySel.value = agencyOf[candSel.value]; }
    });
    function toggle() {
        var filled = (form.querySelector('input[name="outcome"]:checked') || {}).value !== "CANCELLED";
        form.querySelectorAll(".js-filled").forEach(function (el) { el.classList.toggle("d-none", !filled); });
    }
    form.addEventListener("change", toggle);
    toggle();
})();
