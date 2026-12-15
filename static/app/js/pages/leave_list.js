/* Page script: templates/app/leave_list.html */
(function () {
    "use strict";
    const searchInput = document.getElementById("leaveSearch");
    const statusFilter = document.getElementById("leaveStatusFilter");
    const table = document.getElementById("leaveTable");
    const statusStrip = document.getElementById("statusStrip");
    if (!searchInput || !statusFilter || !table) return;

    const rows = Array.from(table.querySelectorAll("tbody tr[data-status]"));

    const avatarColors = ["av-c0", "av-c1", "av-c2", "av-c3", "av-c4", "av-c5"];
    document.querySelectorAll(".employee-avatar[data-avatar-seed]").forEach(function (el) {
        const seed = el.getAttribute("data-avatar-seed") || "";
        let hash = 0;
        for (let i = 0; i < seed.length; i++) {
            hash = (hash * 31 + seed.charCodeAt(i)) >>> 0;
        }
        el.classList.add(avatarColors[hash % avatarColors.length]);
    });

    function updateCounts() {
        const counts = { PENDING: 0, APPROVED: 0, REJECTED: 0 };
        rows.forEach(function (row) {
            const status = row.getAttribute("data-status");
            if (counts.hasOwnProperty(status)) counts[status]++;
        });
        document.getElementById("countPending").textContent = counts.PENDING;
        document.getElementById("countApproved").textContent = counts.APPROVED;
        document.getElementById("countRejected").textContent = counts.REJECTED;
    }
    updateCounts();

    function applyFilters() {
        const query = searchInput.value.toLowerCase().trim();
        const status = statusFilter.value;

        rows.forEach(function (row) {
            const text = row.textContent.toLowerCase();
            const rowStatus = row.getAttribute("data-status") || "";
            const matchesSearch = !query || text.includes(query);
            const matchesStatus = !status || rowStatus === status;
            row.style.display = (matchesSearch && matchesStatus) ? "" : "none";
        });
    }

    searchInput.addEventListener("input", applyFilters);
    statusFilter.addEventListener("change", applyFilters);

    statusStrip.addEventListener("click", function (e) {
        const tile = e.target.closest(".status-tile");
        if (!tile) return;

        statusStrip.querySelectorAll(".status-tile").forEach(function (t) {
            t.classList.remove("is-active");
        });
        tile.classList.add("is-active");

        statusFilter.value = tile.getAttribute("data-status") || "";
        applyFilters();
    });
})();
