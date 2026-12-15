/* 429 page: count down, then enable "Try again". */
(function () {
    "use strict";
    var box = document.querySelector("[data-countdown]");
    var value = document.querySelector("[data-countdown-value]");
    var ready = document.querySelector("[data-countdown-ready]");
    if (!box || !value) { return; }
    var left = parseInt(box.getAttribute("data-countdown"), 10) || 0;
    function lock(on) {
        if (!ready) { return; }
        ready.classList.toggle("disabled", on);
        ready.setAttribute("aria-disabled", on ? "true" : "false");
    }
    lock(left > 0);
    var timer = window.setInterval(function () {
        left -= 1;
        value.textContent = String(Math.max(left, 0));
        if (left <= 0) { window.clearInterval(timer); lock(false); }
    }, 1000);
})();
