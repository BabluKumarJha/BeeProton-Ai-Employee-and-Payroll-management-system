/* Page script: templates/app/employee_status_form.html */
(function () {
    "use strict";
    var box = document.getElementById("rejoinBox");
    function sync() {
        var checked = document.querySelector("input[name=mode]:checked");
        box.style.display = checked && checked.value === "RESTORE" ? "none" : "";
    }
    document.querySelectorAll("input[name=mode]").forEach(function (r) { r.addEventListener("change", sync); });
    sync();
})();

(function () {
    var map = JSON.parse(document.getElementById("rehireDefaults").textContent);
    var reason = document.querySelector('[name="reason"]');
    var rehire = document.querySelector('[name="rehire_eligible"]');
    if (!reason || !rehire) { return; }
    var touched = rehire.value !== "";
    rehire.addEventListener("change", function () { touched = true; });
    reason.addEventListener("change", function () {
        if (!touched || !rehire.value) {
            rehire.value = map[reason.value] || (reason.value ? "YES" : "");
        }
    });
})();
