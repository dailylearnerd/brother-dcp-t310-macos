"use strict";

const $ = (selector) => document.querySelector(selector);
const token = $('meta[name="console-token"]').content;
const queueSelect = $("#queue-select");
const printForm = $("#print-form");
const dialog = $("#release-dialog");
const titles = { queue: "Antrean cetak", print: "Cetak PDF", scan: "Pindai dokumen", held: "Job PIN", device: "Perangkat" };
const printerStates = {
    idle: ["Antrean siap", "ready"],
    processing: ["Sedang mencetak", "busy"],
    stopped: ["Antrean dijeda", "stopped"],
};
const jobStates = {
    pending: "Menunggu", "pending-held": "Ditahan", processing: "Mencetak",
    "processing-stopped": "Terhenti", canceled: "Dibatalkan", aborted: "Gagal", completed: "Selesai",
};
const knownReasons = {
    "media-jam": "Kertas macet", "media-empty": "Kertas habis", "media-needed": "Printer memerlukan kertas",
    "cover-open": "Penutup terbuka", "door-open": "Penutup terbuka", "marker-supply-low": "Tinta hampir habis",
    "marker-supply-empty": "Tinta habis", "marker-waste-full": "Wadah limbah tinta penuh", offline: "Printer offline",
    paused: "Antrean dijeda",
};
const optionLabels = {
    A4: "A4", Letter: "Letter", "4x6": "Foto 4 × 6 inci", Draft: "Draft", Normal: "Normal", High: "Photo",
    RGB: "Warna", Gray: "Grayscale", Standard: "Standar", Save: "Ink Save",
    Builtin: "Bawaan", InstalledICC: "ICC CMYK terpasang", None: "Tanpa watermark", Confidential: "Confidential",
};
const completed = new Set(["completed", "canceled", "aborted"]);
const timestamp = new Intl.DateTimeFormat("id-ID", { dateStyle: "medium", timeStyle: "short" });
let snapshot = { queues: [], selected: null, status: null, jobs: [], options: {} };
let view = "queue";
let history = false;
let refreshVersion = 0;
let optionSignature = "";
let releasing = null;
let scannerDevices = [];
let scanning = false;

function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (className) node.className = className;
    return node;
}

function button(label, handler, classes = "quiet") {
    const node = element("button", label, classes);
    node.type = "button";
    node.addEventListener("click", handler);
    return node;
}

function notice(message, failure = false) {
    const panel = $("#notice");
    panel.textContent = message;
    panel.hidden = !message;
    panel.classList.toggle("error", failure);
}

async function request(path, body, method = body === undefined ? "GET" : "POST") {
    const headers = { "X-Console-Token": token };
    if (body !== undefined && !(body instanceof FormData)) {
        headers["Content-Type"] = "application/json";
        body = JSON.stringify(body);
    }
    const response = await fetch("/api/" + path, { method, headers, body, cache: "no-store" });
    if (!response.ok) {
        const detail = await response.json().catch(() => ({}));
        throw new Error(detail.error || "Panel gagal menyelesaikan permintaan.");
    }
    return response;
}

async function json(path, body) {
    return (await request(path, body)).json();
}

async function download(response, name) {
    const url = URL.createObjectURL(await response.blob());
    const link = element("a");
    link.href = url;
    link.download = name;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function busy(control, callback, onError = (error) => notice(error.message, true)) {
    return async () => {
        if (control.disabled || control.dataset.busy === "true") return;
        control.dataset.busy = "true";
        control.disabled = true;
        control.setAttribute("aria-busy", "true");
        try {
            await callback();
        } catch (error) {
            onError(error);
        } finally {
            delete control.dataset.busy;
            control.disabled = false;
            control.removeAttribute("aria-busy");
            updateControls();
        }
    };
}

function updateControls() {
    for (const selector of ["#submit-print", "#save-defaults", "#test-print", "#save-quota"]) {
        const control = $(selector);
        control.disabled = !snapshot.selected || control.dataset.busy === "true";
    }
}

function fillOptions(select, entries, selected) {
    select.replaceChildren(...entries.map(([value, title]) => {
        const option = element("option", title);
        option.value = value;
        return option;
    }));
    if (selected) select.value = selected;
}

function renderOptions() {
    const signature = JSON.stringify([snapshot.selected, snapshot.options]);
    if (optionSignature === signature) return;
    optionSignature = signature;
    for (const select of printForm.querySelectorAll("[data-option]")) {
        const key = select.dataset.option;
        const live = snapshot.options[key];
        const defaultPaper = { choices: ["A4", "Letter", "4x6"], selected: "A4" };
        const values = live || (key === "PageSize" ? defaultPaper : null);
        const field = select.closest("label");
        field.hidden = !values;
        select.disabled = !values;
        if (values) {
            fillOptions(select, values.choices.map((value) => [value, optionLabels[value] || value]), values.selected);
        }
    }
    const testQuality = $("#test-quality");
    const qualities = snapshot.options.cupsPrintQuality?.choices || [""];
    const normalQuality = qualities.includes("Normal") ? "Normal" : qualities[0];
    const selectedQuality = qualities.includes(testQuality.value) ? testQuality.value : normalQuality;
    fillOptions(testQuality, qualities.map((value) => [value, optionLabels[value] || "Default driver"]), selectedQuality);
    testQuality.disabled = !snapshot.options.cupsPrintQuality;
    adjustOptions();
}

function adjustOptions() {
    const fields = printForm.elements;
    const isPhotoPaper = fields.PageSize.value === "4x6";
    const draftOption = fields.cupsPrintQuality.querySelector('option[value="Draft"]');
    if (draftOption) draftOption.disabled = isPhotoPaper;
    if (isPhotoPaper && fields.cupsPrintQuality.value === "Draft") {
        fields.cupsPrintQuality.value = "Normal";
    }
    const draft = fields.cupsPrintQuality.value === "Draft";
    const ink = fields.BR310Ink.querySelector('option[value="Save"]');
    if (ink) ink.disabled = !draft;
    if (!draft && fields.BR310Ink.value === "Save") fields.BR310Ink.value = "Standard";
    const profile = fields.BR310Profile.querySelector('option[value="InstalledICC"]');
    const colorDraft = draft && fields.ColorModel.value === "RGB";
    if (profile) profile.disabled = !colorDraft;
    if (!colorDraft && fields.BR310Profile.value === "InstalledICC") fields.BR310Profile.value = "Builtin";
    const nUpField = $("#n-up-field");
    nUpField.hidden = fields.layout.value !== "n-up";
    fields.n_up.disabled = nUpField.hidden;
    const scaleField = $("#scale-field");
    scaleField.hidden = fields.layout.value !== "poster";
    fields.scale.disabled = scaleField.hidden;
    $("#layout-help").hidden = fields.layout.value !== "booklet" && fields.side.value === "both";
}

function actionButton(label, job, action, priority) {
    const control = button(label, () => {
        if (action === "cancel" && !window.confirm("Batalkan job cetak ini?")) return;
        busy(control, async () => {
            const result = await json("job", { queue: snapshot.selected, id: job.id, action, priority: priority?.value });
            notice(result.message);
            await refresh();
        })();
    }, action === "cancel" ? "ghost danger" : "quiet");
    return control;
}

function renderJobs() {
    const jobs = snapshot.jobs.filter((job) => completed.has(job.state) === history);
    jobs.sort((a, b) => history ? b.id - a.id : a.id - b.id);
    $("#jobs-table").hidden = jobs.length === 0;
    const empty = $("#job-empty");
    empty.hidden = jobs.length > 0;
    empty.textContent = !snapshot.selected ? "Tambahkan antrean DCP-T310 dengan PPD proyek."
        : history ? "Riwayat job belum tersedia." : "Belum ada job aktif.";

    const rows = jobs.map((job) => {
        const row = element("tr");
        const title = element("td");
        const pinJob = /^Held PDF ([a-f0-9]{8})[a-f0-9]{24}$/.exec(job.title || "");
        const name = pinJob ? "PDF PIN " + pinJob[1] : job.title || "Dokumen";
        title.append(element("span", name, "job-title"));
        const date = job.created ? " · " + timestamp.format(new Date(job.created * 1000)) : "";
        title.append(element("span", "#" + job.id + date, "job-meta"));
        const state = element("td");
        const badge = element("span", jobStates[job.state] || job.state || "Tidak diketahui", "job-status");
        badge.dataset.state = job.state;
        state.append(badge);
        const priority = element("td");
        const commands = element("td");
        const actions = element("div", null, "job-actions");
        if (["pending", "pending-held"].includes(job.state)) {
            const input = element("input", null, "priority");
            input.type = "number";
            input.min = 1;
            input.max = 100;
            input.value = job.priority || 50;
            input.setAttribute("aria-label", "Prioritas job " + job.id);
            priority.append(input);
            actions.append(actionButton("Atur prioritas", job, "priority", input));
        } else {
            priority.textContent = job.priority || "—";
        }
        if (job.state === "pending") actions.append(actionButton("Tahan", job, "hold"));
        if (job.state === "pending-held") actions.append(actionButton("Lanjutkan", job, "resume"));
        if (completed.has(job.state)) actions.append(actionButton("Ulangi", job, "restart"));
        else actions.append(actionButton("Batalkan", job, "cancel"));
        commands.append(actions);
        row.append(title, state, priority, commands);
        return row;
    });
    $("#jobs-list").replaceChildren(...rows);
}

function renderQueue() {
    fillOptions(queueSelect, snapshot.queues.length ? snapshot.queues.map((entry) => [entry.name, entry.name])
        : [["", "Belum ada antrean"]], snapshot.selected);
    queueSelect.disabled = !snapshot.selected;
    const state = snapshot.status;
    const [text, tone] = state ? printerStates[state.state] || ["Status tidak diketahui", ""]
        : ["Antrean belum terpasang", ""];
    $("#printer-state").textContent = text;
    $("#state-dot").className = "dot " + tone;
    $("#active-count").textContent = state?.queued ?? "—";
    $("#queue-summary").textContent = snapshot.selected || "Tambahkan printer melalui PPD proyek untuk melihat status CUPS.";
    const toggle = $("#queue-toggle");
    toggle.hidden = !state || !["idle", "processing", "stopped"].includes(state.state);
    toggle.textContent = state?.state === "stopped" ? "Lanjutkan antrean" : "Jeda antrean";
    const supplies = $("#supply-list");
    if (state?.supplies?.length) {
        const list = element("ul");
        for (const [index, supply] of state.supplies.entries()) {
            list.append(element("li", (supply.name || "Tinta " + (index + 1)) + " · " + (supply.level == null ? "Belum tersedia" : supply.level + "%")));
        }
        supplies.replaceChildren(list);
    } else {
        supplies.replaceChildren(element("p", "Level tinta belum tersedia dari antrean ini.", "muted"));
    }
    const reasons = (state?.reasons || []).map((reason) => knownReasons[reason.replace(/-(report|warning|error)$/, "")] || reason);
    const message = state?.message;
    const localized = message && (knownReasons[message.toLowerCase()] || message);
    $("#device-message").textContent = [...new Set([localized, ...reasons].filter(Boolean))].join(" · ") ||
        (state ? "CUPS tidak melaporkan gangguan." : "Status tersedia setelah antrean ditambahkan.");
    renderJobs();
}

async function refresh(showError = true) {
    const version = ++refreshVersion;
    try {
        const selected = queueSelect.value;
        const next = await json("state" + (selected ? "?queue=" + encodeURIComponent(selected) : ""));
        if (version !== refreshVersion) return;
        snapshot = next;
        $("#connection").textContent = "CUPS lokal";
        $("#connection-dot").className = "dot ready";
    } catch (error) {
        if (version !== refreshVersion) return;
        snapshot = { queues: [], selected: null, status: null, jobs: [], options: {} };
        $("#connection").textContent = "CUPS belum tersedia";
        $("#connection-dot").className = "dot stopped";
        if (showError) notice(error.message, true);
    }
    renderQueue();
    renderOptions();
    updateControls();
}

async function refreshHeld() {
    const { jobs } = await json("held");
    $("#held-empty").hidden = jobs.length > 0;
    $("#held-list").replaceChildren(...jobs.map((job) => {
        const row = element("li", null, "held-row");
        const description = element("div");
        const name = element("span", "PDF " + job.id.slice(0, 8), "job-title");
        name.title = job.id;
        description.append(name, element("span", job.uncertain ? "Periksa Print Center sebelum mencoba ulang" : "Tertahan", "job-meta"));
        const actions = element("div", null, "job-actions");
        const release = button(job.uncertain ? "Coba lagi" : "Lepaskan", () => {
            releasing = job;
            $("#release-form").reset();
            $("#release-error").hidden = true;
            $("#release-help").textContent = job.uncertain
                ? "Pastikan job ini belum diterima CUPS sebelum mengirim ulang."
                : "Kirim PDF ke antrean " + snapshot.selected + ".";
            dialog.showModal();
            $("#release-form").elements.pin.focus();
        });
        release.disabled = !snapshot.selected;
        const discard = button("Hapus", () => {
            if (!window.confirm("Hapus salinan PDF yang tertahan?")) return;
            busy(discard, async () => {
                const result = await json("held/action", { action: "discard", id: job.id });
                notice(result.message);
                await refreshHeld();
            })();
        }, "ghost danger");
        actions.append(release, discard);
        row.append(description, actions);
        return row;
    }));
}

function go(next) {
    if (!titles[next]) return;
    view = next;
    for (const section of document.querySelectorAll(".view")) section.hidden = section.id !== "view-" + view;
    for (const item of document.querySelectorAll("[data-view]")) {
        if (item.dataset.view === view) item.setAttribute("aria-current", "page");
        else item.removeAttribute("aria-current");
    }
    $("#view-title").textContent = titles[view];
    $(".toolbar-actions").hidden = view === "scan";
    notice("");
    if (view === "held") refreshHeld().catch((error) => notice(error.message, true));
    if (view === "scan" && !scannerDevices.length && !scanning) $("#list-scanners").click();
    window.scrollTo(0, 0);
}

for (const item of document.querySelectorAll("[data-view], [data-go]")) {
    item.addEventListener("click", () => go(item.dataset.view || item.dataset.go));
}
for (const item of document.querySelectorAll("[data-history]")) {
    item.addEventListener("click", () => {
        history = item.dataset.history === "true";
        for (const control of document.querySelectorAll("[data-history]")) {
            control.setAttribute("aria-pressed", String(control === item));
        }
        renderJobs();
    });
}
queueSelect.addEventListener("change", async () => {
    await refresh();
    if (view === "held") await refreshHeld().catch((error) => notice(error.message, true));
});
$("#refresh").addEventListener("click", busy($("#refresh"), async () => {
    notice("");
    await refresh();
    if (view === "held") await refreshHeld();
}));
$("#queue-toggle").addEventListener("click", busy($("#queue-toggle"), async () => {
    const action = snapshot.status?.state === "stopped" ? "resume" : "pause";
    const result = await json("queue", { queue: snapshot.selected, action });
    notice(result.message);
    await refresh();
}));

printForm.addEventListener("change", adjustOptions);
printForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const control = event.submitter || $("#submit-print");
    const action = control.value === "download" ? "download" : "print";
    const form = new FormData(printForm);
    form.set("action", action);
    form.set("queue", snapshot.selected || "");
    busy(control, async () => {
        const response = await request("document", form);
        if (action === "download") {
            await download(response, "siap-cetak.pdf");
            notice("PDF siap cetak selesai dibuat.");
        } else {
            const result = await response.json();
            const identifier = result.message.match(/request id is (\S+)/)?.[1];
            notice(identifier ? "Job " + identifier + " masuk ke antrean." : result.message);
            await refresh();
        }
    })();
});
$("#save-defaults").addEventListener("click", busy($("#save-defaults"), async () => {
    const settings = { queue: snapshot.selected };
    for (const select of printForm.querySelectorAll("[data-option]:not(:disabled)")) {
        settings[select.dataset.option] = select.value;
    }
    const result = await json("defaults", settings);
    notice(result.message);
    await refresh();
}));

$("#hold-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    busy(event.submitter, async () => {
        const result = await json("held", form);
        $("#hold-form").reset();
        notice(result.message);
        await refreshHeld();
    })();
});
$("#close-release").addEventListener("click", () => dialog.close());
dialog.addEventListener("close", () => {
    releasing = null;
    $("#release-form").reset();
});
$("#release-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const pin = event.currentTarget.elements.pin.value;
    const job = releasing;
    $("#release-error").hidden = true;
    if (!job) return;
    busy(event.submitter, async () => {
        const result = await json("held/action", { id: job.id, queue: snapshot.selected, pin, action: "release", retry: job.uncertain });
        dialog.close();
        notice(result.message);
        await refreshHeld();
        await refresh();
    }, (error) => {
        const message = $("#release-error");
        message.textContent = error.message;
        message.hidden = false;
    })();
});

$("#usb-check").addEventListener("click", busy($("#usb-check"), async () => {
    const result = await json("usb");
    $("#usb-result").textContent = result.message;
    $("#usb-result").hidden = false;
}));
$("#lcd-code").addEventListener("change", (event) => {
    const result = $("#lcd-diagnosis");
    result.textContent = event.target.selectedOptions[0]?.dataset.guidance || "";
    result.hidden = !result.textContent;
});
$("#test-print").addEventListener("click", busy($("#test-print"), async () => {
    const result = await json("test-sheet", { queue: snapshot.selected, quality: $("#test-quality").value });
    notice(result.message);
    await refresh();
}));
function scanFields() {
    const selected = scannerDevices.find(({ id }) => id === $("#scanner-select").value);
    for (const label of $("#scan-form").querySelectorAll("[data-direct], [data-sane]")) {
        label.hidden = label.hasAttribute("data-direct") !== Boolean(selected?.direct);
        label.querySelector("select, input").disabled = label.hidden;
    }
    return selected;
}

$("#scanner-select").addEventListener("change", scanFields);
$("#list-scanners").addEventListener("click", busy($("#list-scanners"), async () => {
    const result = await json("scanners");
    const menu = $("#scanner-select");
    scannerDevices = result.devices;
    $("#scan-form").hidden = !scannerDevices.length;
    fillOptions(menu, scannerDevices.map(({ id, label }) => [id, label || id]),
        scannerDevices.some(({ id }) => id === menu.value) ? menu.value : null);
    scanFields();
    $("#scanner-message").textContent = scannerDevices.length
        ? "Letakkan dokumen menghadap ke bawah di sudut kiri atas kaca pemindai."
        : result.usb_error || "DCP-T310 belum terdeteksi. Nyalakan printer dan periksa kabel USB.";
}));
$("#scan-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(event.currentTarget));
    busy(event.submitter, async () => {
        scanning = true;
        const cancel = $("#cancel-scan");
        const list = $("#list-scanners");
        cancel.hidden = !scannerDevices.find(({ id }) => id === values.device)?.direct;
        list.disabled = true;
        try {
            notice("Memindai dokumen…");
            const result = await request("scanners", values);
            await download(result, "hasil-scan." + values.format);
            notice("Hasil pemindaian siap disimpan.");
        } finally {
            scanning = false;
            cancel.hidden = true;
            list.disabled = false;
        }
    })();
});
$("#cancel-scan").addEventListener("click", busy($("#cancel-scan"), async () => {
    const result = await json("scanners/cancel", {});
    if (scanning) notice(result.message);
}));
$("#quota-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const settings = Object.fromEntries(new FormData(event.currentTarget));
    settings.queue = snapshot.selected;
    busy(event.submitter, async () => {
        notice((await json("quota", settings)).message);
    })();
});

renderOptions();
updateControls();
refresh();
setInterval(() => {
    if (view === "queue" && !document.hidden && !document.activeElement?.closest("#jobs-list, #queue-select")) {
        refresh(false);
    }
}, 7000);
