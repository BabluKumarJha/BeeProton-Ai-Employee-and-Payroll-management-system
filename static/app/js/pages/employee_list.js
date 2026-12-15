/* Page script: templates/app/employee_list.html */
(function () {
    "use strict";
    // Escape text before it goes into innerHTML (stops script injection
    // through employee names, search text or file names).
    function esc(v) {
        var d = document.createElement("div");
        d.textContent = (v == null) ? "" : String(v);
        return d.innerHTML;
    }
    var searchInput = document.getElementById("employeeSearch");
    var searchClear = document.getElementById("employeeSearchClear");
    var suggestionsBox = document.getElementById("employeeSuggestions");
    var statusFilter = document.getElementById("employeeStatusFilter");
    var table = document.getElementById("employeeTable");
    var filterSummary = document.getElementById("filterSummary");

    if (!searchInput || !statusFilter || !table) {
        return;
    }

    var rows = Array.prototype.slice.call(table.querySelectorAll("tbody tr[data-name]"));
    var activeSuggestionIndex = -1;
    var currentSuggestions = [];

    function rowData(row) {
        return {
            row: row,
            name: (row.getAttribute("data-name") || "").trim(),
            empId: (row.getAttribute("data-emp-id") || "").trim(),
            status: row.getAttribute("data-status") || "",
        };
    }

    var allRows = rows.map(rowData);

    function showAllRows() {
        allRows.forEach(function (r) { r.row.classList.remove("is-hidden"); });
    }

    function filterRowsByStatus(status) {
        allRows.forEach(function (r) {
            r.row.classList.toggle("is-hidden", !!status && r.status !== status);
        });
    }

    function filterRowsByExactName(name) {
        allRows.forEach(function (r) {
            r.row.classList.toggle("is-hidden", r.name !== name);
        });
    }

    function updateSummary(text) {
        if (!text) {
            filterSummary.classList.add("d-none");
            filterSummary.innerHTML = "";
            return;
        }
        filterSummary.classList.remove("d-none");
        filterSummary.innerHTML = text;
    }

    function resetAll() {
        searchInput.value = "";
        statusFilter.value = "";
        searchInput.disabled = false;
        statusFilter.disabled = false;
        searchClear.classList.remove("is-visible");
        closeSuggestions();
        showAllRows();
        updateSummary("");
    }

    function closeSuggestions() {
        suggestionsBox.classList.remove("is-open");
        suggestionsBox.innerHTML = "";
        activeSuggestionIndex = -1;
        currentSuggestions = [];
    }

    function renderSuggestions(matches, query) {
        currentSuggestions = matches;
        activeSuggestionIndex = -1;

        if (!matches.length) {
            suggestionsBox.innerHTML = '<div class="suggestion-empty">No employees match "' + esc(query) + '"</div>';
            suggestionsBox.classList.add("is-open");
            return;
        }

        suggestionsBox.innerHTML = matches.slice(0, 8).map(function (r, idx) {
            return (
                '<div class="suggestion-item" role="option" data-index="' + idx + '">' +
                    '<span class="suggestion-avatar">' + esc((r.name.charAt(0) || "?").toUpperCase()) + '</span>' +
                    '<span><span class="suggestion-name">' + esc(r.name) + '</span> &middot; ' +
                    '<span class="suggestion-id">' + esc(r.empId) + '</span></span>' +
                '</div>'
            );
        }).join("");

        suggestionsBox.classList.add("is-open");

        Array.prototype.forEach.call(suggestionsBox.querySelectorAll(".suggestion-item"), function (el) {
            el.addEventListener("mousedown", function (e) {
                e.preventDefault();
                var idx = parseInt(el.getAttribute("data-index"), 10);
                selectSuggestion(currentSuggestions[idx]);
            });
        });
    }

    function selectSuggestion(match) {
        searchInput.value = match.name;
        closeSuggestions();
        filterRowsByExactName(match.name);
        searchClear.classList.add("is-visible");
        updateSummary('Showing results for <strong>' + esc(match.name) + '</strong> (' + esc(match.empId) + ')' +
            ' <a href="#" id="clearFilterLink">Clear</a>');
        bindClearLink();
    }

    function bindClearLink() {
        var link = document.getElementById("clearFilterLink");
        if (link) {
            link.addEventListener("click", function (e) {
                e.preventDefault();
                resetAll();
            });
        }
    }

    // ---- Search: typing enables suggestions, disables the dropdown ----
    searchInput.addEventListener("input", function () {
        var query = searchInput.value.trim().toLowerCase();

        searchClear.classList.toggle("is-visible", query.length > 0);

        if (!query) {
            statusFilter.disabled = false;
            statusFilter.value = "";
            closeSuggestions();
            showAllRows();
            updateSummary("");
            return;
        }

        // Search takes over: lock the dropdown until search is cleared.
        statusFilter.disabled = true;
        statusFilter.value = "";

        var matches = allRows.filter(function (r) {
            return r.name.toLowerCase().indexOf(query) !== -1 ||
                   r.empId.toLowerCase().indexOf(query) !== -1;
        });

        renderSuggestions(matches, searchInput.value.trim());

        // Live-filter the table as you type too, not just on selection.
        allRows.forEach(function (r) {
            var isMatch = r.name.toLowerCase().indexOf(query) !== -1 ||
                          r.empId.toLowerCase().indexOf(query) !== -1;
            r.row.classList.toggle("is-hidden", !isMatch);
        });

        updateSummary(matches.length + ' employee' + (matches.length === 1 ? "" : "s") + ' match "' + esc(searchInput.value.trim()) + '"' +
            ' <a href="#" id="clearFilterLink">Clear</a>');
        bindClearLink();
    });

    searchInput.addEventListener("keydown", function (e) {
        var items = suggestionsBox.querySelectorAll(".suggestion-item");
        if (!items.length) return;

        if (e.key === "ArrowDown") {
            e.preventDefault();
            activeSuggestionIndex = Math.min(activeSuggestionIndex + 1, items.length - 1);
            updateActiveSuggestion(items);
        } else if (e.key === "ArrowUp") {
            e.preventDefault();
            activeSuggestionIndex = Math.max(activeSuggestionIndex - 1, 0);
            updateActiveSuggestion(items);
        } else if (e.key === "Enter") {
            if (activeSuggestionIndex >= 0 && currentSuggestions[activeSuggestionIndex]) {
                e.preventDefault();
                selectSuggestion(currentSuggestions[activeSuggestionIndex]);
            }
        } else if (e.key === "Escape") {
            closeSuggestions();
        }
    });

    function updateActiveSuggestion(items) {
        Array.prototype.forEach.call(items, function (el, idx) {
            el.classList.toggle("is-active", idx === activeSuggestionIndex);
        });
    }

    searchInput.addEventListener("focus", function () {
        if (searchInput.value.trim() && currentSuggestions.length) {
            suggestionsBox.classList.add("is-open");
        }
    });

    document.addEventListener("click", function (e) {
        if (!e.target.closest(".search-box")) {
            closeSuggestions();
        }
    });

    searchClear.addEventListener("click", function () {
        resetAll();
        searchInput.focus();
    });

    // ---- Dropdown: choosing a status locks and clears search ----
    statusFilter.addEventListener("change", function () {
        var status = statusFilter.value;

        if (!status) {
            searchInput.disabled = false;
            showAllRows();
            updateSummary("");
            return;
        }

        searchInput.value = "";
        searchInput.disabled = true;
        searchClear.classList.remove("is-visible");
        closeSuggestions();

        filterRowsByStatus(status);

        var count = allRows.filter(function (r) { return r.status === status; }).length;
        var label = status === "active" ? "Active" : "Inactive";
        updateSummary('Showing <strong>' + count + '</strong> ' + label.toLowerCase() + ' employee' + (count === 1 ? "" : "s") +
            ' <a href="#" id="clearFilterLink">Clear</a>');
        bindClearLink();
    });
})();
