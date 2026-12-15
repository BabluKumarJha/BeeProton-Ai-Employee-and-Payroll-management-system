/* Attendance calendar: click a day cell -> pop-up with that day's details. */
(function () {
    "use strict";

    var modalEl = document.getElementById("calDayModal");
    if (!modalEl || !window.bootstrap) { return; }
    var modal = new window.bootstrap.Modal(modalEl);

    function fill(name, value) {
        var el = modalEl.querySelector('[data-fill="' + name + '"]');
        if (el) { el.textContent = value || "–"; }
    }

    function showRow(name, value) {
        var row = modalEl.querySelector('[data-row="' + name + '"]');
        if (row) { row.hidden = !value; }
    }

    document.addEventListener("click", function (event) {
        var cell = event.target.closest("[data-cal-cell]");
        if (!cell) { return; }
        var d = cell.dataset;

        fill("day", d.day);
        fill("person", d.person);
        fill("label", d.label);
        fill("in", d["in"]);
        fill("out", d.out);
        fill("hours", d.hours ? d.hours + " h" : "");
        fill("punches", d.punches);
        fill("flags", d.flags);
        fill("remarks", d.remarks);
        showRow("punches", d.punches);
        showRow("flags", d.flags);
        showRow("remarks", d.remarks);

        var chip = modalEl.querySelector("[data-fill-class]");
        if (chip) {
            chip.className = "cal-chip " + (Array.prototype.find.call(cell.classList, function (c) {
                return c.indexOf("st-") === 0;
            }) || "");
            chip.textContent = cell.firstChild ? cell.firstChild.textContent.trim() : "";
        }

        var edit = modalEl.querySelector('[data-fill-href="edit"]');
        if (edit) {
            edit.hidden = !d.edit;
            edit.setAttribute("href", d.edit || "#");
        }
        modal.show();
    });
})();
