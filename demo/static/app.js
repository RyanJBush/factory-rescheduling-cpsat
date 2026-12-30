"use strict";
(() => {
  const DATA = window.FRS_DATA || { scenarios: [], summary: null };
  const NAMES = { A: "Right-shift repair", B: "Earliest due date (EDD)", cpsat: "CP-SAT optimizer" };
  const $ = (id) => document.getElementById(id);
  const plural = (n, word) => `${n.toLocaleString("en-US")} ${word}${n === 1 ? "" : "s"}`;
  const num = (x, d = 0) => x.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });

  function el(tag, props = {}, ...children) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) k in e && k !== "list" ? (e[k] = v) : e.setAttribute(k, v);
    e.append(...children);
    return e;
  }
  function svg(tag, attrs = {}, text) {
    const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (text !== undefined) e.textContent = text;
    return e;
  }

  // ---- facts about one scenario -------------------------------------------------------------------------------------
  const jobOf = (op) => op.split(".")[0];
  const endOf = (rows) => new Map(rows.map((r) => [r[0], r[3]]));
  function lateness(s, rows) {
    const end = endOf(rows);
    return new Map(s.jobs.map((j) => [j.id, end.get(j.last) - j.due]));
  }
  const lateJobs = (s, rows) => [...lateness(s, rows).values()].filter((v) => v > 0).length;
  function group(s) {
    if (s.gain === null) return "excluded";
    if (s.gain > 0) return "improved";
    return s.solver.status === "OPTIMAL" ? "optimal" : "unproven";
  }
  const GROUPS = {
    all: "All scenarios", improved: "Optimizer found a better schedule", optimal: "Heuristic already optimal (proven)",
    unproven: "Rule kept, not proven optimal", excluded: "Excluded from the statistics",
  };

  // ---- tooltip ------------------------------------------------------------------------------------------------------
  const tip = $("tip");
  function showTip(e, text) {
    tip.textContent = text;
    tip.hidden = false;
    const r = tip.getBoundingClientRect(), pad = 14;
    tip.style.left = Math.max(8, Math.min(e.clientX + pad, innerWidth - r.width - 8)) + "px";
    tip.style.top = (e.clientY + pad + r.height > innerHeight ? e.clientY - r.height - pad : e.clientY + pad) + "px";
  }
  function interactive(node, text, root) {
    const job = node.dataset.job;
    const mark = (on) => root.querySelectorAll("[data-job]").forEach((n) => n.classList.toggle("dim", on && n.dataset.job !== job));
    node.addEventListener("pointermove", (e) => showTip(e, text));
    node.addEventListener("pointerenter", () => mark(true));
    node.addEventListener("pointerleave", () => { tip.hidden = true; mark(false); });
  }

  // The same data as a table, for keyboard and screen reader users and for exact values.
  function asTable(title, heads, rows) {
    const line = (cells, tag) => el("tr", {}, ...cells.map((c) => el(tag, {}, String(c))));
    return el("details", {}, el("summary", {}, title), el("div", { className: "scroll", tabIndex: 0 }, el("table", {}, el("thead", {}, line(heads, "th")), el("tbody", {}, ...rows.map((r) => line(r, "td"))))));
  }
  const dueText = (w) => (w > 0 ? `${plural(w, "minute")} late` : w < 0 ? `${plural(-w, "minute")} early` : "on time");
  function operations(s, rows, plain) {
    const late = lateness(s, rows), before = new Map(s.original.rows.map((r) => [r[0], r]));
    const note = ([op, m, , , kind]) => (plain ? "" : kind !== 2 ? "cannot change" : before.get(op)[1] !== m ? `moved from ${s.machines[before.get(op)[1]]}` : "");
    return asTable("Show as a table", ["Operation", "Machine", "Start", "End", "Job", ...(plain ? [] : ["Note"])],
      [...rows].sort((p, q) => p[1] - q[1] || p[2] - q[2]).map((r) => [r[0], s.machines[r[1]], r[2], r[3], dueText(late.get(jobOf(r[0]))), ...(plain ? [] : [note(r)])]));
  }

  // ---- time axis ----------------------------------------------------------------------------------------------------
  const niceStep = (span, target) => [5, 10, 20, 25, 50, 100, 200].find((s) => span / s <= target) || 500;
  function hatch(id) {
    const p = svg("pattern", { id, width: 6, height: 6, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" });
    p.append(svg("rect", { width: 6, height: 6, fill: "#fff" }), svg("rect", { width: 3, height: 6, fill: "var(--down)" }));
    const defs = svg("defs");
    defs.append(p);
    return defs;
  }

  // ---- Gantt chart --------------------------------------------------------------------------------------------------
  let serial = 0;
  function gantt(s, rows, { width, tMax, plain, label }) {
    const left = 40, right = 12, top = 24, row = 34, bar = 24, H = top + row * s.machines.length + 26;
    const x = (t) => left + (t / tMax) * (width - left - right), y = (m) => top + m * row + (row - bar) / 2;
    const g = svg("svg", { class: "chart", width, height: H, viewBox: `0 0 ${width} ${H}`, role: "img", "aria-label": label });
    const pattern = `hatch${++serial}`;
    g.append(hatch(pattern));
    const step = niceStep(tMax, width / 70), [om, o0, o1] = s.outage;
    for (let t = 0; t <= tMax; t += step) {
      g.append(svg("line", { x1: x(t), x2: x(t), y1: top, y2: H - 26, stroke: "var(--grid)" }), svg("text", { x: x(t), y: H - 9, "text-anchor": "middle" }, t));
    }
    s.machines.forEach((m, i) => g.append(svg("text", { class: "m", x: 4, y: y(i) + 17 }, m)));
    const late = lateness(s, rows), before = new Map(s.original.rows.map((r) => [r[0], r]));
    const down = () => {
      const w = Math.max(3, x(o1) - x(o0));
      const n = svg("rect", { x: x(o0), y: y(om) - 3, width: w, height: bar + 6, fill: `url(#${pattern})`, stroke: "var(--down)" });
      n.dataset.job = "outage";
      interactive(n, `${s.machines[om]} is down from minute ${o0} to ${o1}`, g);
      g.append(n);
    };
    if (!plain) down();
    for (const [op, m, a, b, kind] of rows) {
      const job = jobOf(op), v = late.get(job), was = before.get(op), fixed = !plain && kind !== 2;
      const n = svg("rect", { x: x(a) + .75, y: y(m), width: Math.max(2, x(b) - x(a) - 1.5), height: bar, rx: 2, fill: fixed ? "var(--fixed)" : v > 0 ? "var(--late)" : "var(--ontime)" });
      if (!fixed && v > 0) { n.setAttribute("stroke", "#1a2230"); n.setAttribute("stroke-width", 1.5); } // late: not by colour alone
      n.dataset.job = job;
      let text = `${op} on ${s.machines[m]}: minute ${a} to ${b}\nJob ${job}: ${v > 0 ? plural(v, "minute") + " late" : v < 0 ? plural(-v, "minute") + " early" : "exactly on time"}`;
      if (!plain) text += fixed ? "\nDone or running at the outage: cannot change" : was[1] !== m ? `\nMoved from ${s.machines[was[1]]}, start ${was[2]}` : was[2] !== a ? `\nOriginal start: ${was[2]}` : "\nStart unchanged";
      interactive(n, text, g);
      g.append(n);
      if (!plain && !fixed && was[1] !== m) { const u = svg("rect", { x: x(a) + .75, y: y(m) + bar - 4, width: Math.max(2, x(b) - x(a) - 1.5), height: 4, fill: "#111827" }); u.dataset.job = job; u.style.pointerEvents = "none"; g.append(u); }
      const hidden = plain && m === om && a < o1 && b > o0; // the outage is drawn over this operation
      if (!hidden && x(b) - x(a) > job.length * 7 + 5) { const q = svg("text", { class: fixed ? "in dark" : "in", x: (x(a) + x(b)) / 2, y: y(m) + 16, "text-anchor": "middle" }, job); q.dataset.job = job; g.append(q); }
    }
    for (const [op, m, a, b] of plain ? [] : s.lost) {
      const n = svg("rect", { x: x(a) + .75, y: y(m) + 1, width: Math.max(2, x(b) - x(a) - 1.5), height: bar - 2, fill: "#fff", stroke: "var(--down)", "stroke-dasharray": "3 2" });
      n.dataset.job = jobOf(op);
      interactive(n, `${op} was interrupted here.\nThe work is lost and starts again.`, g);
      g.append(n);
    }
    if (plain) down();
    g.append(svg("line", { x1: x(o0), x2: x(o0), y1: top - 6, y2: H - 26, stroke: "var(--ink)", "stroke-width": 1.5 }));
    const nearEnd = x(o0) > width - 150;
    g.append(svg("text", { x: x(o0) + (nearEnd ? -6 : 6), y: 14, "text-anchor": nearEnd ? "end" : "start", style: "fill:var(--ink);font-weight:600" }, `${s.machines[om]} fails at minute ${o0}`));
    return g;
  }
  function key(kind) {
    const k = svg("svg", { viewBox: "0 0 22 14", "aria-hidden": "true" });
    if (kind === "down") { const id = `hatch${++serial}`; k.append(hatch(id), svg("rect", { x: .5, y: .5, width: 21, height: 13, fill: `url(#${id})`, stroke: "var(--down)" })); }
    else if (kind === "lost") k.append(svg("rect", { x: .5, y: .5, width: 21, height: 13, fill: "#fff", stroke: "var(--down)", "stroke-dasharray": "3 2" }));
    else if (kind === "moved") k.append(svg("rect", { width: 22, height: 14, rx: 2, fill: "var(--ontime)" }), svg("rect", { y: 10, width: 22, height: 4, fill: "#111827" }));
    else k.append(svg("rect", { x: .75, y: .75, width: 20.5, height: 12.5, rx: 2, fill: `var(--${kind})`, ...(kind === "late" ? { stroke: "#1a2230", "stroke-width": 1.5 } : {}) }));
    return k;
  }
  const legend = (items) => el("ul", { className: "legend" }, ...items.map(([k, t]) => el("li", {}, key(k), t)));

  // ---- finish against due date of every job, before and after -----------------------------------------------------------------------
  function latenessChart(s, width) {
    const a = lateness(s, s.methods[s.best].rows), b = lateness(s, s.methods.final.rows), same = s.source === s.best;
    const all = [...a.values(), ...b.values(), 0], lo = Math.min(...all), hi = Math.max(...all);
    const left = 44, right = 16, top = 26, row = 20, H = top + row * s.jobs.length + 26;
    const x = (v) => left + 8 + ((v - lo) / Math.max(1, hi - lo)) * (width - left - right - 16);
    const g = svg("svg", { class: "chart", width, height: H, viewBox: `0 0 ${width} ${H}`, role: "img", "aria-label": "Completion time of every job relative to its due date" });
    const step = niceStep(hi - lo, width / 60);
    for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) g.append(svg("line", { x1: x(t), x2: x(t), y1: top, y2: H - 26, stroke: "var(--grid)" }), svg("text", { x: x(t), y: H - 9, "text-anchor": "middle" }, t > 0 ? `+${t}` : t));
    g.append(svg("line", { x1: x(0), x2: x(0), y1: top - 6, y2: H - 26, stroke: "var(--ink)", "stroke-width": 1.5 }));
    const flip = x(0) > width - 80;
    g.append(svg("text", { x: x(0), y: 14, "text-anchor": flip ? "end" : x(0) < 80 ? "start" : "middle", style: "fill:var(--ink);font-weight:600" }, "due"));
    s.jobs.forEach((j, i) => {
      const y = top + row * i + row / 2, u = a.get(j.id), v = b.get(j.id), c = v > 0 ? "var(--late)" : "var(--ontime)";
      const line = svg("g");
      line.dataset.job = j.id;
      line.append(svg("rect", { x: 0, y: y - row / 2, width, height: row, fill: "transparent" }), svg("text", { x: 4, y: y + 4 }, j.id));
      if (!same) line.append(svg("line", { x1: x(u), x2: x(v), y1: y, y2: y, stroke: "#9aa4b2", "stroke-width": 2 }), svg("circle", { cx: x(u), cy: y, r: 4.5, fill: "#fff", stroke: "#68727f", "stroke-width": 2 }));
      line.append(svg("circle", { cx: x(v), cy: y, r: 5, fill: c, stroke: "#fff", "stroke-width": 1 }));
      interactive(line, `${j.id}, due at minute ${j.due}\n` + (same ? `Selected schedule: ${dueText(v)}` : `Best allowed heuristic: ${dueText(u)}\nSelected schedule: ${dueText(v)}`), g);
      g.append(line);
    });
    return g;
  }

  // ---- text ---------------------------------------------------------------------------------------------------------
  function headline(s) {
    const f = s.methods.final.T, h = s.methods[s.best].T;
    if (s.source === "cpsat") return `The optimizer cuts total tardiness from ${num(h)} to ${plural(f, "minute")}.`;
    if (h === 0) return `${NAMES[s.best]} already keeps every job on time.`;
    return s.solver.status === "OPTIMAL" ? `${NAMES[s.best]} is already optimal within the budget: ${plural(h, "minute")} of total tardiness.` : `The system keeps the ${NAMES[s.best]} schedule: ${plural(h, "minute")} of total tardiness.`;
  }
  function explain(s) {
    const { A, B, final: F } = s.methods, items = [], was = new Map(s.original.rows.map((r) => [r[0], r[1]]));
    const changed = F.rows.filter(([op, m, , , kind]) => kind === 2 && was.get(op) !== m).length;
    items.push(`Right-shift repair keeps every machine and sequence, and only delays work. It moves start times by ${num(s.budget)} minutes in total. That becomes the disruption budget for every other schedule.`);
    items.push(!B.valid ? "The EDD schedule failed the independent check and was excluded." : B.admissible ? `EDD needs ${num(B.D)} minutes of movement, so it is allowed.` : `EDD needs ${num(B.D)} minutes of movement. That is over the budget, so it is not allowed, whatever its tardiness.`);
    items.push(`The best allowed heuristic is ${NAMES[s.best]}, with ${plural(s.methods[s.best].T, "minute")} of total tardiness.`);
    const sol = s.solver, took = `${num(sol.seconds, sol.seconds < 1 ? 3 : 1)} seconds`;
    if (sol.status === "OPTIMAL") items.push(`CP-SAT searched all allowed schedules and proved its answer optimal in ${took}.`);
    else if (sol.status === "FEASIBLE") items.push(`CP-SAT reached its ${num(sol.limit)}-second limit. Its schedule is valid, but a better one may exist. No allowed schedule can have less than ${plural(sol.bound, "minute")} of tardiness.`);
    else items.push(`CP-SAT returned no schedule (${sol.status}).`);
    if (s.exception) items.push("The solver stopped early and reported a total slightly above the tardiness of its own schedule. The independently recalculated value is used here.");
    if (s.source === "cpsat") items.push(`Its schedule passed the independent check, uses ${num(F.D)} of ${num(s.budget)} budget minutes and is strictly better than the best allowed heuristic. It is selected. It moves ${plural(changed, "operation")} to another machine, which the budget does not limit.`);
    else if (s.reason === "not_improved") items.push("It found nothing strictly better than the best allowed heuristic, so that heuristic's schedule is used.");
    else items.push(`The optimizer's result was not used (${s.reason}). The heuristic's schedule is used instead.`);
    return items;
  }

  // ---- scenario page --------------------------------------------------------------------------------------------------
  let current = null, shown = "final";
  function comparison(s) {
    const body = el("tbody");
    const line = (id, name, m, role) => {
      const share = s.budget ? m.D / s.budget : m.D ? 2 : 0, chosen = role === "Selected";
      const bar = el("div", { className: "bar" + (share > 1 ? " over" : "") }, el("i", { style: `width:${Math.min(100, share * 100)}%` }));
      body.append(el("tr", { className: chosen ? "chosen" : "" }, el("td", {}, name), el("td", { className: "n" }, `${num(m.T)} min`), el("td", { className: "n" }, `${lateJobs(s, m.rows)} of ${s.jobs.length}`),
        el("td", {}, el("div", { className: "budget" }, bar, el("span", {}, `${num(m.D)} of ${num(s.budget)} min${share > 1 ? " (over)" : ""}`))), el("td", {}, m.valid ? "Passed" : "Failed"), el("td", {}, role)));
    };
    line("A", NAMES.A, s.methods.A, s.source === "A" ? "Selected" : s.best === "A" ? "Best allowed" : "");
    line("B", NAMES.B, s.methods.B, s.source === "B" ? "Selected" : s.best === "B" ? "Best allowed" : s.methods.B.admissible ? "" : "Not allowed");
    if (s.source === "cpsat") line("final", NAMES.cpsat, s.methods.final, "Selected");
    const head = el("tr", {}, ...[["Schedule"], ["Total tardiness", 1], ["Late jobs", 1], ["Start times moved, against the budget"], ["Independent check"], ["Decision"]].map(([t, n]) => el("th", { className: n ? "n" : "", scope: "col" }, t)));
    return el("div", { className: "scroll" }, el("table", {}, el("thead", {}, head), body));
  }
  function draw(s) {
    current = s;
    const root = $("scenario");
    root.hidden = false;
    const inner = root.clientWidth - (innerWidth <= 560 ? 34 : 42), wide = Math.max(620, inner);
    const tMax = Math.max(...["A", "B", "final"].flatMap((k) => s.methods[k].rows.map((r) => r[3])), ...s.original.rows.map((r) => r[3]), s.outage[2]) + 2;
    const options = { width: wide, tMax };
    const hit = s.original.rows.filter(([, m, a, b]) => m === s.outage[0] && a < s.outage[2] && b > s.outage[1]).length;
    const decision = el("section", { className: "panel decision" }, el("h2", {}, headline(s)),
      el("p", {}, `${s.jobs.length} jobs on ${s.machines.length} machines. ${s.machines[s.outage[0]]} is down for ${plural(s.outage[2] - s.outage[1], "minute")}. Before the outage the plan had ${plural(s.original.T, "minute")} of total tardiness.`));
    const plan = el("section", { className: "panel" }, el("h3", {}, "1. The plan when the machine fails"),
      el("p", { className: "sub" }, `The outage collides with ${plural(hit, "planned operation")} on ${s.machines[s.outage[0]]}. Later steps of those jobs may have to move too.`),
      legend([["ontime", "Job on time"], ["late", "Job late"], ["down", "Machine down"]]),
      el("div", { className: "scroll" }, gantt(s, s.original.rows, { ...options, plain: true, label: "Original schedule with the outage" })), operations(s, s.original.rows, true));
    const table = el("section", { className: "panel" }, el("h3", {}, "2. The options"), el("p", { className: "sub" }, "Tardiness is the number of minutes a job finishes past its due date, added over all jobs. The budget limits how far start times may move from the plan."), comparison(s));
    const names = { A: NAMES.A, B: NAMES.B, final: s.source === "cpsat" ? "Selected: CP-SAT" : `Selected: ${NAMES[s.source]}` };
    const chart = el("div", { className: "scroll" }), rows = el("div"), tabs = el("div", { className: "tabs", role: "group", "aria-label": "Schedule shown" });
    const show = (k) => {
      shown = k;
      chart.replaceChildren(gantt(s, s.methods[k].rows, { ...options, label: `Schedule after the outage: ${names[k]}` }));
      rows.replaceChildren(operations(s, s.methods[k].rows, false));
      [...tabs.children].forEach((b) => b.setAttribute("aria-pressed", b.value === k));
    };
    for (const k of ["final", "A", "B"]) if (k !== s.source) tabs.append(el("button", { type: "button", value: k, onclick: () => show(k) }, names[k]));
    const after = el("section", { className: "panel" }, el("h3", {}, "3. The schedule after the outage"), tabs,
      legend([["fixed", "Done or running, cannot change"], ["ontime", "Job on time"], ["late", "Job late"], ["moved", "Moved to another machine"], ["lost", "Interrupted work, lost"], ["down", "Machine down"]]), chart, rows);
    const why = el("section", { className: "panel" }, el("h3", {}, "4. Why this schedule was selected"), el("ol", { className: "why" }, ...explain(s).map((t) => el("li", {}, t))),
      el("dl", { className: "facts" }, ...[["Solver status", s.solver.status], ["Total decision time", `${num(s.seconds, 3)} seconds`], ["Independent check", s.methods.final.valid ? "Passed" : "Failed"], ["Scenario", s.id]].flatMap(([a, b]) => [el("dt", {}, a), el("dd", {}, b)])));
    const late = el("section", { className: "panel" }, el("h3", {}, "5. Finish time of every job, relative to its due date"),
      el("p", { className: "sub" }, s.source === "cpsat" ? "Minutes. Hollow circle: best allowed heuristic. Filled circle: selected schedule, blue on time, brown late." : "Minutes. Blue: on time. Brown: late."));
    const pair = el("div", { className: "columns" }, why, late);
    root.replaceChildren(decision, plan, table, after, pair);
    late.append(el("div", { className: "scroll" }, latenessChart(s, Math.max(300, late.clientWidth - (innerWidth <= 560 ? 34 : 42)))));
    const u = lateness(s, s.methods[s.best].rows), w = lateness(s, s.methods.final.rows);
    late.append(asTable("Show as a table", ["Job", "Due", "Best allowed", "Selected"], s.jobs.map((j) => [j.id, j.due, dueText(u.get(j.id)), dueText(w.get(j.id))])));
    show(shown === s.source ? "final" : shown);
  }

  // ---- results page ---------------------------------------------------------------------------------------------------
  function histogram(width) {
    const v = DATA.scenarios.filter((s) => s.gain !== null).map((s) => s.gain), S = DATA.summary;
    const size = 2, bins = Math.floor(Math.max(...v) / size) + 1, count = new Array(bins + 1).fill(0);  // bin 0: exactly zero
    v.forEach((g) => count[g === 0 ? 0 : Math.max(1, Math.ceil(g / size))]++);
    while (count.length > 2 && !count[count.length - 1]) count.pop();
    const left = 40, bottom = 46, top = 34, H = 300, high = Math.max(...count), n = count.length, w = (width - left - 12) / n;
    const y = (c) => top + (1 - c / high) * (H - top - bottom), x = (g) => left + w * (1 + g / size);
    const g = svg("svg", { class: "chart", width, height: H, viewBox: `0 0 ${width} ${H}`, role: "img", "aria-label": "Distribution of the improvement in 96 scenarios" });
    for (let c = 0; c <= high; c += niceStep(high, 5)) g.append(svg("line", { x1: left, x2: width - 12, y1: y(c), y2: y(c), stroke: "var(--grid)" }), svg("text", { x: left - 8, y: y(c) + 4, "text-anchor": "end" }, c));
    g.append(svg("text", { x: 4, y: 14 }, "Scenarios"));
    const rangeOf = (i) => (i ? `more than ${(i - 1) * size}, up to ${i * size} minutes per job` : "no improvement");
    count.forEach((c, i) => {
      const range = rangeOf(i);
      const b = svg("rect", { x: left + w * i + 1, y: y(c), width: w - 2, height: H - bottom - y(c), fill: i ? "var(--ontime)" : "#8d97a5" });
      b.dataset.job = `bin${i}`;
      interactive(b, `${plural(c, "scenario")}: ${range}`, g);
      g.append(b);
      if (!i || n < 20 || i % 2 === 0) g.append(svg("text", { x: i ? left + w * (i + 1) : left + w / 2, y: H - 26, "text-anchor": "middle" }, i ? i * size : "none"));
    });
    g.append(svg("text", { x: left + (width - left) / 2, y: H - 6, "text-anchor": "middle" }, "Improvement over the best heuristic within the budget, minutes per job"));
    const [lo, hi] = S.ci95;
    g.append(svg("line", { x1: x(S.mean), x2: x(S.mean), y1: 22, y2: H - bottom, stroke: "var(--ink)", "stroke-width": 1.5 }), svg("line", { x1: x(lo), x2: x(hi), y1: 24, y2: 24, stroke: "var(--ink)", "stroke-width": 4 }),
      svg("text", { x: x(hi) + 8, y: 28, style: "fill:var(--ink);font-weight:600" }, `mean ${num(S.mean, 2)}, 95% interval ${num(lo, 2)} to ${num(hi, 2)}`));
    return [g, asTable("Show as a table", ["Improvement", "Scenarios"], count.map((c, i) => [rangeOf(i), c]))];
  }
  function results() {
    const S = DATA.summary, root = $("view-results");
    root.hidden = false;
    if (!S) return root.replaceChildren(el("p", {}, "The saved results are missing. Run python demo/build_data.py."));
    const verdict = { met: "The success criterion, fixed before the experiment, was met.", not_met: "The success criterion, fixed before the experiment, was not met.", indeterminate_pending_review: "The success criterion could not be judged." }[S.verdict];
    const labels = { size: ["Factory size", { small: "8 jobs, 4 machines", medium: "16 jobs, 6 machines" }], flexibility: ["Machine choice", { low: "1 to 2 per operation", high: "2 to 4 per operation" }], outage_level: ["Outage", { short: "Short", long: "Long" }], due_profile: ["Due dates", { standard: "Standard", tight: "Tight" }] };
    const body = el("tbody");
    for (const [f, [name, values]] of Object.entries(labels)) for (const [k, text] of Object.entries(values)) {
      const r = S.by_factor[f][k];
      body.append(el("tr", {}, el("td", {}, name), el("td", {}, text), el("td", { className: "n" }, num(r.mean, 2)), el("td", { className: "n" }, num(r.median, 2)), el("td", { className: "n" }, `${r.n_improved} of ${r.n}`)));
    }
    const head = el("tr", {}, ...[["Factor"], ["Level"], ["Mean improvement", 1], ["Median", 1], ["Improved", 1]].map(([t, n]) => el("th", { className: n ? "n" : "", scope: "col" }, t)));
    const box = el("div", { className: "scroll" });
    const edd = DATA.scenarios.filter((s) => !s.methods.B.admissible && s.methods.B.T < s.methods.final.T);
    root.replaceChildren(
      el("section", { className: "panel" }, el("h2", {}, `Held-out benchmark: ${S.n} synthetic scenarios`),
        el("p", { className: "answer" }, `The selected schedule had ${num(S.mean, 2)} minutes less tardiness per job than the best heuristic within the budget, on average. The median was ${num(S.median, 2)}.`),
        el("p", { className: "sub" }, `${verdict} It required a mean of at least 1 minute and a 95% interval above 0. The optimizer was strictly better in ${S.n_improved} scenarios and no better in ${S.n_tied}. The system can never have more tardiness than the best heuristic within the budget, because it falls back to it.`), box),
      el("section", { className: "panel" }, el("h3", {}, "Where it helps"), el("p", { className: "sub" }, "Minutes of tardiness saved per job. Descriptive only: the experiment was not designed to test these groups separately."), el("div", { className: "scroll" }, el("table", {}, el("thead", {}, head), body))),
      el("section", { className: "panel" }, el("h3", {}, "How far this goes"), el("p", { className: "sub", style: "margin-bottom:0" }, `The scenarios are generated, with one outage each, and the comparison covers two simple heuristics. In ${edd.length} scenarios, EDD had less tardiness than the selected schedule, but only by going over the budget. No real factory was involved. Decisions took a median of ${num(S.median_seconds, 2)} seconds and at most ${num(S.max_seconds, 2)}. In ${S.solver_status.FEASIBLE || 0} scenarios the solver reached its 2-second limit without proving optimality.`)));
    box.replaceChildren(...histogram(Math.max(560, box.clientWidth)));
  }

  // ---- navigation and controls ------------------------------------------------------------------------------------------
  const filter = $("filter"), pick = $("pick"), form = $("form"), note = $("live-note");
  let live = null, view = null;
  const describe = (s) => `${String(DATA.scenarios.indexOf(s) + 1).padStart(2, "0")}: ${s.jobs.length} jobs, ${s.flexibility} machine choice, ${s.outage_level} outage, ${s.due} due dates (${s.gain > 0 ? num(s.gain, 2) + " min per job saved" : "no improvement"})`;
  function fill(keep) {
    const rows = DATA.scenarios.filter((s) => filter.value === "all" || group(s) === filter.value);
    pick.replaceChildren(...rows.map((s) => el("option", { value: s.id }, describe(s))));
    if (rows.some((s) => s.id === keep)) pick.value = keep;
    draw(DATA.scenarios.find((s) => s.id === pick.value));
  }
  for (const [k, t] of Object.entries(GROUPS)) {
    const n = k === "all" ? DATA.scenarios.length : DATA.scenarios.filter((s) => group(s) === k).length;
    if (n) filter.append(el("option", { value: k }, `${t} (${n})`));
  }
  filter.onchange = () => fill(pick.value);
  pick.onchange = () => draw(DATA.scenarios.find((s) => s.id === pick.value));
  const move = (d) => { const n = pick.options.length; pick.selectedIndex = (pick.selectedIndex + d + n) % n; pick.onchange(); };
  $("prev").onclick = () => move(-1);
  $("next").onclick = () => move(1);

  const say = (text, error) => { note.textContent = text; note.classList.toggle("error", !!error); };
  form.onsubmit = async (e) => {
    e.preventDefault();
    const button = form.querySelector("button");
    button.disabled = true;
    say("Building an original plan and rescheduling it. This takes up to 12 seconds.");
    try {
      const r = await fetch("api/solve?" + new URLSearchParams(new FormData(form)));
      const body = await r.json();
      if (!r.ok) throw new Error(body.error);
      live = body;
      say("New demo scenario. It is not part of the benchmark and nothing is saved.");
      if (view === "live") draw(live);
    } catch (err) {
      say(err instanceof SyntaxError || err instanceof TypeError ? "The demo server did not answer. Start it with: python demo/server.py" : err.message, true);
    } finally {
      button.disabled = false;
    }
  };
  function route() {
    view = ["explore", "results", "live"].includes(location.hash.slice(1)) ? location.hash.slice(1) : "explore";
    document.querySelectorAll("nav a").forEach((a) => (a.hash === "#" + view ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
    for (const v of ["explore", "results", "live"]) $("view-" + v).hidden = v !== view;
    $("scenario").hidden = true;
    tip.hidden = true;
    if (view === "results") results();
    else if (view === "live") {
      if (live) draw(live);
      else if (location.protocol === "file:") say("This view needs the local server. Start it with: python demo/server.py", true);
      else if (!note.textContent) say("Choose the settings, then select Solve it. The scenario is new and separate from the benchmark.");
    } else if (DATA.scenarios.length) fill(pick.value || DATA.opening);
    else $("view-explore").replaceChildren(el("p", { className: "note error" }, "The saved scenarios are missing. Run python demo/build_data.py."));
  }
  addEventListener("hashchange", route);
  let timer, last = innerWidth;
  addEventListener("resize", () => { if (innerWidth === last) return; last = innerWidth; clearTimeout(timer); timer = setTimeout(() => (view === "results" ? results() : current && !$("scenario").hidden && draw(current)), 150); });
  route();
})();
