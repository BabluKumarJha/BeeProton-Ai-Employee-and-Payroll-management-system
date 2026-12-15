/* Page script: templates/app/employee_profile.html */
(function () {
    "use strict";
    // Escape text before it goes into innerHTML (stops script injection
    // through employee names, search text or file names).
    function esc(v) {
        var d = document.createElement("div");
        d.textContent = (v == null) ? "" : String(v);
        return d.innerHTML;
    }
    var input = document.getElementById("employeeSwitcher");
    var results = document.getElementById("switcherResults");
    var dataEl = document.getElementById("employeePickerData");

    if (!input || !results || !dataEl) {
        return;
    }

    var employees = JSON.parse(dataEl.textContent || "[]");
    var currentPk = parseInt(input.dataset.currentPk, 10);
    var currentYear = input.dataset.year;
    var currentMonth = input.dataset.month;

    // Base URL built from the real Django URL for the CURRENT employee,
    // then we swap the pk segment client-side. This means if the URL
    // pattern ever changes (e.g. adds a slug), this still works as long
    // as the pk stays in the same position - no hardcoded path string.
    var baseUrl = input.dataset.baseUrl;
    var urlTemplate = baseUrl.replace(String(currentPk), "__PK__");

    var activeIndex = -1;
    var currentMatches = [];

    function profileUrlFor(pk) {
        var url = urlTemplate.replace("__PK__", pk);
        return url + "?year=" + currentYear + "&month=" + currentMonth;
    }

    function closeResults() {
        results.classList.remove("is-open");
        results.innerHTML = "";
        activeIndex = -1;
        currentMatches = [];
    }

    function renderResults(matches, query) {
        currentMatches = matches;
        activeIndex = -1;

        if (!matches.length) {
            results.innerHTML = '<div class="switcher-empty">No employees match "' + esc(query) + '"</div>';
            results.classList.add("is-open");
            return;
        }

        results.innerHTML = matches.slice(0, 8).map(function (emp, idx) {
            return (
                '<div class="switcher-item" role="option" data-index="' + idx + '">' +
                    '<span class="sw-avatar">' + esc((emp.name.charAt(0) || "?").toUpperCase()) + '</span>' +
                    '<span><span class="sw-name">' + esc(emp.name) + '</span> &middot; ' +
                    '<span class="sw-id">' + esc(emp.emp_id) + '</span></span>' +
                '</div>'
            );
        }).join("");

        results.classList.add("is-open");

        Array.prototype.forEach.call(results.querySelectorAll(".switcher-item"), function (el) {
            el.addEventListener("mousedown", function (e) {
                e.preventDefault();
                var idx = parseInt(el.getAttribute("data-index"), 10);
                goToEmployee(currentMatches[idx]);
            });
        });
    }

    function goToEmployee(emp) {
        if (emp.pk === currentPk) {
            closeResults();
            return;
        }
        window.location.href = profileUrlFor(emp.pk);
    }

    input.addEventListener("input", function () {
        var query = input.value.trim().toLowerCase();

        if (!query) {
            closeResults();
            return;
        }

        var matches = employees.filter(function (emp) {
            return emp.pk !== currentPk && (
                emp.name.toLowerCase().indexOf(query) !== -1 ||
                emp.emp_id.toLowerCase().indexOf(query) !== -1
            );
        });

        renderResults(matches, input.value.trim());
    });

    input.addEventListener("keydown", function (e) {
        var items = results.querySelectorAll(".switcher-item");
        if (!items.length) return;

        if (e.key === "ArrowDown") {
            e.preventDefault();
            activeIndex = Math.min(activeIndex + 1, items.length - 1);
            updateActive(items);
        } else if (e.key === "ArrowUp") {
            e.preventDefault();
            activeIndex = Math.max(activeIndex - 1, 0);
            updateActive(items);
        } else if (e.key === "Enter") {
            if (activeIndex >= 0 && currentMatches[activeIndex]) {
                e.preventDefault();
                goToEmployee(currentMatches[activeIndex]);
            }
        } else if (e.key === "Escape") {
            closeResults();
        }
    });

    function updateActive(items) {
        Array.prototype.forEach.call(items, function (el, idx) {
            el.classList.toggle("is-active", idx === activeIndex);
        });
    }

    document.addEventListener("click", function (e) {
        if (!e.target.closest(".switcher")) {
            closeResults();
        }
    });
})();
