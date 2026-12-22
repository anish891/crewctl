"use strict";

// Everything shown here can contain text written by a model or a web page, so it
// is only ever inserted as text. The one exception is the final report, which is
// rendered from markdown and cleaned by DOMPurify first.

const POLL_RUNNING_MS = 1500;
const POLL_IDLE_MS = 5000;

const state = {
    selectedRunId: null,
    activeRunId: null,
    running: false,
    lastRuns: "",
    lastDetails: "",
    shownStatus: null,
    timer: null,
};

const $ = (id) => document.getElementById(id);

function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
}

function announce(message) {
    if ($("status").textContent !== message) $("status").textContent = message;
}

async function getJson(url, options) {
    const res = await fetch(url, options);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
    return data;
}

const KNOWN_STATUSES = ["completed", "failed", "running"];

function statusBadge(status) {
    const kind = KNOWN_STATUSES.includes(status) ? status : "other";
    return el("span", `status-badge status-${kind}`, status);
}

function formatTime(value, timeOnly) {
    const date = new Date(value);
    if (!value || Number.isNaN(date.getTime())) return "";
    return timeOnly ? date.toLocaleTimeString() : date.toLocaleString();
}

function renderRuns(runs) {
    const key = JSON.stringify([runs, state.selectedRunId]);
    if (key === state.lastRuns) return;
    state.lastRuns = key;

    const list = $("runsList");
    const focusedId = document.activeElement?.dataset?.runId;
    const items = runs.map((run) => {
        const button = el("button", "run-item");
        button.type = "button";
        button.dataset.runId = run.run_id;
        if (run.run_id === state.selectedRunId) button.setAttribute("aria-current", "true");
        button.addEventListener("click", () => selectRun(run.run_id));

        const header = el("span", "run-header");
        header.append(el("span", "run-name", run.crew_name), statusBadge(run.status));
        button.append(
            header,
            el("span", "run-date", formatTime(run.start_time)),
            el("span", "run-meta", `${run.steps_count} steps · ${run.total_tokens} tokens`),
        );
        const item = el("li");
        item.append(button);
        return item;
    });
    list.replaceChildren(...(items.length ? items : [el("li", "empty", "No runs yet.")]));

    // Rebuilding the list drops keyboard focus, so put it back
    if (focusedId) {
        [...list.querySelectorAll("button")].find((b) => b.dataset.runId === focusedId)?.focus();
    }
}

function statCard(label, value) {
    const card = el("div", "stat-card");
    card.append(el("dt", "stat-label", label), el("dd", "stat-value", value));
    return card;
}

function renderEvent(event, openIds) {
    const item = el("li", `event-card event-${["done", "error", "denied"].includes(event.status) ? event.status : "other"}`);

    const header = el("div", "event-header");
    header.append(
        el("h3", "event-agent", event.agent_name || "Agent"),
        el("span", "event-time", formatTime(event.timestamp, true)),
    );
    item.append(header, el("p", "event-task", event.task));

    if (event.tool_called && event.tool_called !== "None") {
        const outcome = { error: " (failed)", denied: " (denied)" }[event.status] || "";
        item.append(
            el("p", "tool-name", `Tool: ${event.tool_called}${outcome}`),
            el("pre", "code-block", JSON.stringify(event.tool_input, null, 2)),
        );
        const output = el("details");
        output.dataset.eventId = event.id;
        output.open = openIds.has(String(event.id));
        output.append(el("summary", null, "Tool output"), el("pre", "code-block", event.tool_output));
        item.append(output);
    } else if (event.tool_output) {
        item.append(el("p", "event-output", event.tool_output));
    }
    return item;
}

function section(title, content) {
    const node = el("section", "panel");
    node.append(el("h2", null, title), content);
    return node;
}

function renderMarkdown(text) {
    const node = el("div", "output-card");
    if (window.marked && window.DOMPurify) {
        // No images or styles: loading them could report back to another server
        node.innerHTML = DOMPurify.sanitize(marked.parse(text), {
            USE_PROFILES: { html: true },
            FORBID_TAGS: ["img", "picture", "video", "audio", "style", "form", "input", "button"],
            FORBID_ATTR: ["style", "class", "id"],
        });
        for (const link of node.querySelectorAll("a")) {
            link.target = "_blank";
            link.rel = "noopener noreferrer";
        }
    } else {
        node.textContent = text;
    }
    return node;
}

function renderDetails({ run, events }) {
    const key = JSON.stringify([run, events]);
    if (key === state.lastDetails) return;
    state.lastDetails = key;
    state.shownStatus = run.status;

    $("runTitle").textContent = run.crew_name;
    $("runSubtitle").textContent = `Run ID: ${run.run_id}`;

    const details = $("details");
    const openIds = new Set(
        [...details.querySelectorAll("details[open]")].map((d) => d.dataset.eventId),
    );

    const stats = el("dl", "stats-grid");
    stats.append(
        statCard("Status", run.status),
        statCard("Steps", events.length),
        statCard("Tokens", run.total_tokens),
        statCard("Duration", run.status === "running" ? "–" : `${run.elapsed_seconds.toFixed(1)} s`),
    );

    let feed = el("p", "empty", "No steps recorded for this run.");
    if (events.length) {
        feed = el("ol", "timeline");
        feed.append(...events.map((event) => renderEvent(event, openIds)));
    }

    const parts = [stats];
    if (run.final_output) parts.push(section("Result", renderMarkdown(run.final_output)));
    parts.push(section("Steps", feed));
    details.replaceChildren(...parts);
}

async function loadDetails() {
    const runId = state.selectedRunId;
    if (!runId) return;
    const data = await getJson(`/api/runs/${encodeURIComponent(runId)}`);
    // Ignore the answer if another run was selected in the meantime
    if (runId === state.selectedRunId) renderDetails(data);
}

async function refresh() {
    clearTimeout(state.timer);
    try {
        const active = await getJson("/api/active_run");
        const justFinished = state.running && active.status !== "running";
        state.running = active.status === "running";
        state.activeRunId = active.run_id;

        $("btnRun").disabled = state.running;
        $("btnRun").textContent = state.running ? "Running…" : "Run Agent Crew";

        const runs = await getJson("/api/runs");
        renderRuns(runs);

        if (state.running) {
            announce("A run is in progress. Approvals are asked for in the terminal.");
        } else if (justFinished) {
            const finished = runs.find((r) => r.run_id === active.run_id);
            announce(finished ? `Run ${finished.status}.` : "Run finished.");
        }

        const selected = runs.find((r) => r.run_id === state.selectedRunId);
        if (selected && (selected.status === "running" || selected.status !== state.shownStatus)) await loadDetails();
    } catch (err) {
        announce(`Could not update: ${err.message}`);
    }
    // One timer, set after each round, so slow answers never pile up
    clearTimeout(state.timer);
    state.timer = setTimeout(refresh, state.running ? POLL_RUNNING_MS : POLL_IDLE_MS);
}

async function selectRun(runId) {
    state.selectedRunId = runId;
    state.lastDetails = "";
    $("details").replaceChildren();
    try {
        await loadDetails();
    } catch (err) {
        announce(`Could not load the run: ${err.message}`);
    }
    refresh();
}

async function startRun() {
    $("btnRun").disabled = true;
    try {
        const data = await getJson("/api/run", { method: "POST" });
        await selectRun(data.run_id);
    } catch (err) {
        announce(`Could not start: ${err.message}`);
        $("btnRun").disabled = false;
    }
}

$("btnRun").addEventListener("click", startRun);
refresh();
