"use strict";

const form = document.getElementById("expand-form");
const errorBox = document.getElementById("error");
const runButton = document.getElementById("run");
let lastTrace = [];
let traceFilter = "all";
let traceExpanded = false;
const TRACE_PAGE = 80;

function field(id) {
  return document.getElementById(id).value.trim();
}

function lines(id) {
  return field(id).split("\n").map((item) => item.trim()).filter(Boolean);
}

async function loadPresets() {
  const holder = document.getElementById("presets");
  try {
    const response = await fetch("/api/examples");
    const data = await response.json();
    for (const example of data.examples) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = example.name;
      button.addEventListener("click", () => {
        document.getElementById("dtstart").value = example.dtstart;
        document.getElementById("tzid").value = example.tzid;
        document.getElementById("rrule").value = example.rrule;
        document.getElementById("exdates").value = "";
        document.getElementById("rdates").value = "";
        run();
      });
      holder.appendChild(button);
    }
  } catch (err) {
    holder.textContent = "";
  }
}

async function run() {
  errorBox.hidden = true;
  runButton.disabled = true;
  runButton.textContent = "Expanding...";
  try {
    const response = await fetch("/api/expand", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        dtstart: field("dtstart"),
        tzid: field("tzid"),
        rrule: field("rrule"),
        exdates: lines("exdates"),
        rdates: lines("rdates"),
        limit: 60,
      }),
    });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.error || "The rule was rejected.");
    }
    renderOccurrences(data);
    lastTrace = data.trace || [];
    traceExpanded = false;
    renderTrace();
  } catch (err) {
    errorBox.textContent = "Rejected: " + err.message;
    errorBox.hidden = false;
  } finally {
    runButton.disabled = false;
    runButton.textContent = "Expand rule";
  }
}

function renderOccurrences(data) {
  const list = document.getElementById("occurrences");
  const empty = document.getElementById("occ-empty");
  const summary = document.getElementById("summary");
  list.textContent = "";
  empty.hidden = data.occurrences.length > 0;
  summary.textContent =
    data.occurrences.length + " occurrence" +
    (data.occurrences.length === 1 ? "" : "s") +
    (data.tzid ? " in " + data.tzid : " floating local time") +
    (data.truncated ? ", truncated, more exist" : "");
  for (const occurrence of data.occurrences) {
    const item = document.createElement("li");
    const when = document.createElement("span");
    when.className = "when";
    when.textContent = occurrence.start;
    const source = document.createElement("span");
    source.className = "source";
    source.textContent = occurrence.source;
    item.append(when, source);
    for (const note of occurrence.notes || []) {
      const noteEl = document.createElement("span");
      noteEl.className = "note";
      noteEl.textContent = note;
      item.appendChild(noteEl);
    }
    list.appendChild(item);
  }
}

function renderTrace() {
  const body = document.getElementById("trace");
  const empty = document.getElementById("trace-empty");
  body.textContent = "";
  const rows = lastTrace.filter(
    (entry) => traceFilter === "all" || entry.status === traceFilter
  );
  empty.hidden = rows.length > 0;
  const visible = traceExpanded ? rows : rows.slice(0, TRACE_PAGE);
  const more = document.getElementById("trace-more");
  more.hidden = rows.length <= TRACE_PAGE || traceExpanded;
  document.getElementById("trace-count").textContent =
    rows.length > TRACE_PAGE
      ? "Showing " + visible.length + " of " + rows.length + " candidates."
      : "";
  empty.textContent = lastTrace.length
    ? "No candidates with this verdict."
    : "The trace appears here after a run.";
  for (const entry of visible) {
    const row = document.createElement("tr");
    const candidate = document.createElement("td");
    candidate.className = "candidate";
    candidate.textContent = entry.candidate;
    const verdict = document.createElement("td");
    verdict.className = "verdict " + entry.status;
    verdict.textContent = entry.status === "accepted" ? "Kept" : "Dropped";
    const reason = document.createElement("td");
    reason.className = "reason";
    reason.textContent = entry.reason;
    const why = document.createElement("td");
    why.className = "why";
    why.textContent = entry.detail;
    row.append(candidate, verdict, reason, why);
    body.appendChild(row);
  }
}

document.querySelectorAll('.chip[data-filter]').forEach((chip) => {
  chip.addEventListener("click", () => {
    document.querySelectorAll('.chip[data-filter]').forEach((item) =>
      item.classList.remove("is-on")
    );
    chip.classList.add("is-on");
    traceFilter = chip.dataset.filter;
    renderTrace();
  });
});

document.getElementById("trace-more").addEventListener("click", () => {
  traceExpanded = true;
  renderTrace();
});

const whyForm = document.getElementById("why-form");
const whyAnswer = document.getElementById("why-answer");

whyForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  whyAnswer.textContent = "Asking...";
  try {
    const response = await fetch("/api/why", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        dtstart: field("dtstart"),
        tzid: field("tzid"),
        rrule: field("rrule"),
        exdates: lines("exdates"),
        rdates: lines("rdates"),
        candidate: field("candidate"),
      }),
    });
    const data = await response.json();
    if (!response.ok) {
      throw new Error(data.error || "The question was rejected.");
    }
    const mark = data.status === "accepted" ? "Kept" : "Dropped";
    whyAnswer.textContent =
      mark + ": " + data.candidate + " [" + data.reason + "] " + data.detail;
    whyAnswer.className = "why-answer " + data.status;
  } catch (err) {
    whyAnswer.textContent = "Rejected: " + err.message;
    whyAnswer.className = "why-answer rejected";
  }
});

form.addEventListener("submit", (event) => {
  event.preventDefault();
  run();
});

loadPresets();
run();
