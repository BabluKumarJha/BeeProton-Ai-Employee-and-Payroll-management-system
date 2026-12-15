/* Page script: templates/app/attendance_import.html */
(function () {
    "use strict";
    // Escape text before it goes into innerHTML (stops script injection
    // through employee names, search text or file names).
    function esc(v) {
        var d = document.createElement("div");
        d.textContent = (v == null) ? "" : String(v);
        return d.innerHTML;
    }
    var dropzone = document.getElementById("uploadDropzone");
    var browseBtn = document.getElementById("browseFileButton");
    var selectedFileBox = document.getElementById("selectedFile");
    var submitBtn = document.getElementById("uploadSubmitButton");
    var fileInput = dropzone ? dropzone.querySelector('input[type="file"]') : null;

    if (!dropzone || !fileInput) {
        return;
    }

    function formatBytes(bytes) {
        if (!bytes && bytes !== 0) return "";
        var units = ["B", "KB", "MB", "GB"];
        var i = 0;
        var size = bytes;
        while (size >= 1024 && i < units.length - 1) {
            size /= 1024;
            i++;
        }
        return size.toFixed(size < 10 && i > 0 ? 1 : 0) + " " + units[i];
    }

    function showSelectedFile(file) {
        if (!file) {
            selectedFileBox.classList.remove("is-visible");
            selectedFileBox.innerHTML = "";
            if (submitBtn) submitBtn.disabled = true;
            return;
        }
        selectedFileBox.innerHTML =
            '<span class="sf-icon"><i class="bi bi-file-earmark-check-fill"></i></span>' +
            '<span><span class="sf-name">' + esc(file.name) + '</span><br>' +
            '<span class="sf-size">' + formatBytes(file.size) + '</span></span>';
        selectedFileBox.classList.add("is-visible");
        if (submitBtn) submitBtn.disabled = false;
    }

    // Reflect a file already chosen (e.g. after a validation error re-render)
    if (fileInput.files && fileInput.files.length) {
        showSelectedFile(fileInput.files[0]);
    }

    fileInput.addEventListener("change", function () {
        showSelectedFile(fileInput.files && fileInput.files[0]);
    });

    if (browseBtn) {
        browseBtn.addEventListener("click", function () {
            fileInput.click();
        });
    }

    ["dragenter", "dragover"].forEach(function (evt) {
        dropzone.addEventListener(evt, function (e) {
            e.preventDefault();
            e.stopPropagation();
            dropzone.classList.add("is-dragover");
        });
    });

    ["dragleave", "dragend"].forEach(function (evt) {
        dropzone.addEventListener(evt, function (e) {
            e.preventDefault();
            e.stopPropagation();
            dropzone.classList.remove("is-dragover");
        });
    });

    dropzone.addEventListener("drop", function (e) {
        e.preventDefault();
        e.stopPropagation();
        dropzone.classList.remove("is-dragover");

        var dt = e.dataTransfer;
        if (dt && dt.files && dt.files.length) {
            fileInput.files = dt.files;
            showSelectedFile(dt.files[0]);
        }
    });
})();
