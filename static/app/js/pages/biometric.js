/* Page script: templates/app/biometric.html */
(function () {
    "use strict";
    // "Rebuild attendance" uses the From / To dates typed for the period sync form.
    document.querySelectorAll("[data-copy-period-from]").forEach(function (form) {
        form.addEventListener("submit", function () {
            var src = form.getAttribute("data-copy-period-from");
            ["from_date", "to_date"].forEach(function (name) {
                var field = document.querySelector('[form="' + src + '"][name="' + name + '"]');
                if (field && form.elements[name]) { form.elements[name].value = field.value; }
            });
        });
    });
})();
