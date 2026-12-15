/* Page script: templates/app/employee_self_dashboard.html */
(function () {
    "use strict";
    // Live clock in office time, kept in step with the server (not the PC clock).
    var clock = document.querySelector("[data-wfh-clock]");
    if (clock) {
        var offset = Number(clock.dataset.serverNow) - Date.now();
        var fmt;
        try {
            fmt = new Intl.DateTimeFormat("en-GB", {
                hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false, timeZone: clock.dataset.tz
            });
        } catch (e) {
            fmt = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
        }
        var tick = function () {
            var parts = fmt.format(new Date(Date.now() + offset)).split(":");
            clock.textContent = parts[0] + ":" + parts[1];
            var sec = document.createElement("span");
            sec.className = "sec";
            sec.textContent = parts[2];
            clock.appendChild(sec);
        };
        tick();
        setInterval(tick, 1000);

        // Time worked so far, while punched in.
        var since = document.querySelector("[data-wfh-since]");
        var elapsed = document.querySelector("[data-wfh-elapsed]");
        if (since && elapsed) {
            var start = Number(since.dataset.wfhSince);
            var update = function () {
                var mins = Math.max(0, Math.floor((Date.now() + offset - start) / 60000));
                elapsed.textContent = Math.floor(mins / 60) + " h " + String(mins % 60).padStart(2, "0") + " min so far.";
            };
            update();
            setInterval(update, 30000);
        }
    }

    // One press = one punch: stop double clicks from sending twice.
    document.querySelectorAll("[data-once]").forEach(function (btn) {
        var form = btn.form || document.getElementById(btn.getAttribute("form"));
        if (!form) return;
        form.addEventListener("submit", function (event) {
            if (event.submitter && event.submitter !== btn) return;
            setTimeout(function () { btn.disabled = true; }, 0);
        });
    });
})();
