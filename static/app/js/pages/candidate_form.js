/* Page script: templates/app/candidate_form.html */
(function () {
    "use strict";
    var form = document.getElementById("candidateForm");

    // Picking an opening fills in position and location.
    var openings = JSON.parse(document.getElementById("opening-data").textContent || "{}");
    var openingSel = form.elements["opening"];
    if (openingSel) {
        openingSel.addEventListener("change", function () {
            var o = openings[openingSel.value];
            if (!o) { return; }
            form.elements["position"].value = o.title;
            if (o.location) { form.elements["location"].value = String(o.location); }
        });
    }
    var STAGES = JSON.parse(document.getElementById("stage-fields").textContent || "[]");

    function radios(name) { return form.querySelectorAll('input[name="' + name + '"]'); }
    function value(name) {
        var checked = form.querySelector('input[name="' + name + '"]:checked');
        if (checked) { return checked.value; }
        var el = form.elements[name];
        return el ? el.value : "";
    }
    function setValue(name, v) {
        radios(name).forEach(function (r) { r.checked = (r.value === v); });
    }
    function rupees(v) {
        if (v === "" || isNaN(v)) { return "-"; }
        return "₹" + Number(v).toLocaleString("en-IN");
    }

    // Notice period box only for "Notice period".
    var noticeBox = document.getElementById("notice-box");
    function toggleNotice() { noticeBox.classList.toggle("rec-off", value("availability") !== "NOTICE"); }

    // A stage opens only after the previous stage is Selected.
    function lockStages() {
        var open = true;
        STAGES.forEach(function (name) {
            var row = form.querySelector('[data-stage="' + name + '"]');
            if (!open && value(name) !== "PENDING") { setValue(name, "PENDING"); }
            radios(name).forEach(function (r) { r.disabled = !open; });
            var v = value(name);
            row.classList.toggle("is-locked", !open);
            row.classList.toggle("is-selected", v === "SELECTED");
            row.classList.toggle("is-rejected", v === "REJECTED");
            row.classList.remove("is-current");
            if (open && v === "PENDING") { row.classList.add("is-current"); }
            open = open && v === "SELECTED";
        });
    }

    // Right-hand pipeline.
    function paint(step, state, note, icon) {
        var li = document.querySelector('#recFlow [data-step="' + step + '"]');
        li.className = state;
        li.querySelector(".dot").innerHTML = icon ? '<i class="bi ' + icon + '"></i>' : "";
        li.querySelector("small").textContent = note || "";
    }
    function drawFlow() {
        var blocked = false, currentSet = false;
        STAGES.forEach(function (name) {
            var v = value(name);
            if (blocked) { paint(name, "upcoming", ""); return; }
            if (v === "SELECTED") { paint(name, "done", "Selected", "bi-check-lg"); }
            else if (v === "REJECTED") { paint(name, "bad", "Rejected", "bi-x-lg"); blocked = true; }
            else { paint(name, currentSet ? "upcoming" : "current", currentSet ? "" : "Waiting", ""); currentSet = true; blocked = true; }
        });
        var offer = value("status"), final = value("final_status");
        var allClear = !blocked;
        if (!allClear && offer === "NOT_OFFERED") { paint("offer", "upcoming", ""); }
        else if (offer === "ACCEPTED") { paint("offer", "done", "Offer accepted", "bi-check-lg"); }
        else if (offer === "OFFERED") { paint("offer", "warn", "Offer made - awaiting reply", "bi-envelope"); }
        else if (offer === "DECLINED") { paint("offer", "bad", "Offer declined", "bi-x-lg"); }
        else if (offer === "ON_HOLD") { paint("offer", "warn", "On hold", "bi-pause"); }
        else { paint("offer", "current", "Ready to make an offer", ""); }

        var doj = form.elements["date_of_joining"].value;
        var dojText = doj ? new Date(doj + "T00:00:00").toLocaleDateString("en-GB", {day: "2-digit", month: "short", year: "numeric"}) : "";
        if (final === "JOINED" && blocked) { paint("joined", "warn", "Marked Joined, but stages are not complete", "bi-exclamation-lg"); }
        else if (final === "JOINED") { paint("joined", "done", "Joined" + (dojText ? " on " + dojText : ""), "bi-person-check"); }
        else if (final === "NOT_JOINED") { paint("joined", "bad", "Did not join", "bi-x-lg"); }
        else if (final === "REJECTED") { paint("joined", "bad", "Rejected", "bi-x-lg"); }
        else if (final === "ON_HOLD") { paint("joined", "warn", "On hold", "bi-pause"); }
        else if (offer === "ACCEPTED") { paint("joined", "current", dojText ? "Expected " + dojText : "Joining date not set", ""); }
        else { paint("joined", "upcoming", ""); }
    }

    function drawFacts() {
        var exp = form.elements["expected_salary"].value, off = form.elements["offered_salary"].value;
        document.getElementById("factExpected").textContent = rupees(exp);
        document.getElementById("factOffered").textContent = rupees(off);
        var diff = document.getElementById("factDiff");
        if (exp && off && !isNaN(exp) && !isNaN(off) && Number(exp) > 0) {
            var d = Number(off) - Number(exp), pct = Math.round(d * 100 / Number(exp));
            diff.textContent = d === 0 ? "Offer matches the expectation."
                : (d > 0 ? "Offer is " + rupees(d) + " (" + pct + "%) above expectation."
                         : "Offer is " + rupees(-d) + " (" + (-pct) + "%) below expectation.");
        } else { diff.textContent = ""; }
    }

    function refresh() { toggleNotice(); lockStages(); drawFlow(); drawFacts(); }
    form.addEventListener("change", refresh);
    form.addEventListener("input", function (e) {
        if (e.target.name === "expected_salary" || e.target.name === "offered_salary") { drawFacts(); }
    });
    // Disabled radios are not submitted - re-enable them just before saving.
    form.addEventListener("submit", function () {
        form.querySelectorAll(".btn-check:disabled").forEach(function (r) { r.disabled = false; });
    });
    refresh();
})();
