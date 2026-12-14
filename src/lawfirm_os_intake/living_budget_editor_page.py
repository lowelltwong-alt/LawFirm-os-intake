"""The single HTML page served by ``living_budget_editor`` (no build step, no CDN)."""

EDITOR_PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Living budget editor (synthetic)</title>
<style>
  :root { --ink:#1b2430; --muted:#5d6b7a; --line:#d9dfe6; --bg:#f6f7f9; --card:#fff; --accent:#1f5fa8; --up:#9a3412; --down:#166534; }
  * { box-sizing:border-box; }
  body { margin:0; font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif; color:var(--ink); background:var(--bg); }
  header { background:var(--card); border-bottom:1px solid var(--line); padding:14px 24px; display:flex; gap:24px; align-items:center; flex-wrap:wrap; }
  header h1 { font-size:17px; margin:0; }
  .tag { font-size:12px; color:var(--muted); border:1px solid var(--line); border-radius:999px; padding:2px 10px; }
  .totals { margin-left:auto; display:flex; gap:22px; }
  .totals div { text-align:right; }
  .totals small { display:block; color:var(--muted); font-size:11px; text-transform:uppercase; letter-spacing:.04em; }
  .totals b { font-size:18px; font-variant-numeric:tabular-nums; }
  main { display:grid; grid-template-columns:minmax(0,1fr) 300px; gap:18px; padding:18px 24px 90px; max-width:1500px; margin:0 auto; }
  section { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:14px 16px; }
  h2 { font-size:13px; text-transform:uppercase; letter-spacing:.05em; color:var(--muted); margin:0 0 10px; }
  table { width:100%; border-collapse:collapse; font-variant-numeric:tabular-nums; }
  th { text-align:right; font-weight:600; color:var(--muted); font-size:12px; padding:6px 8px; border-bottom:1px solid var(--line); }
  th:nth-child(-n+2), td:nth-child(-n+2) { text-align:left; }
  td { padding:5px 8px; border-bottom:1px solid #eef1f4; text-align:right; }
  tr.stage td { background:#f1f4f8; font-weight:600; text-align:left; color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.04em; }
  input[type=number] { width:74px; padding:4px 6px; border:1px solid var(--line); border-radius:6px; text-align:right; font:inherit; background:#fff; }
  input.changed { border-color:var(--accent); background:#eef5fd; }
  .drivers { display:grid; grid-template-columns:1fr 84px; gap:6px 10px; align-items:center; }
  .drivers small { color:var(--muted); display:block; font-size:11px; }
  .versions li { display:flex; justify-content:space-between; gap:8px; padding:5px 0; border-bottom:1px solid #eef1f4; }
  .versions { list-style:none; margin:0; padding:0; }
  .versions small { color:var(--muted); }
  footer { position:fixed; left:0; right:0; bottom:0; background:var(--card); border-top:1px solid var(--line); padding:10px 24px; display:flex; gap:12px; align-items:center; }
  button, a.button { font:inherit; padding:8px 16px; border-radius:8px; border:1px solid var(--line); background:#fff; cursor:pointer; text-decoration:none; color:var(--ink); }
  button.primary { background:var(--accent); border-color:var(--accent); color:#fff; }
  button:disabled { opacity:.45; cursor:default; }
  #status { color:var(--muted); }
  .up { color:var(--up); } .down { color:var(--down); }
  dialog { border:1px solid var(--line); border-radius:12px; padding:20px 22px; max-width:440px; }
  dialog h3 { margin:0 0 4px; font-size:16px; }
  dialog p { color:var(--muted); margin:0 0 12px; }
  dialog button { display:block; width:100%; text-align:left; margin:6px 0; }
  .stack { display:flex; flex-direction:column; gap:18px; }
  .inferred li { margin:4px 0; }
  .inferred { margin:0; padding-left:18px; color:var(--muted); }
</style>
</head>
<body>
<header>
  <h1 id="matter">Budget</h1>
  <span class="tag">Synthetic data</span>
  <span class="tag" id="path"></span>
  <span class="tag">Proposed, not adopted or submitted</span>
  <div class="totals">
    <div><small>Automated draft</small><b id="draftTotal"></b></div>
    <div><small>This version</small><b id="total"></b></div>
    <div><small>Change from draft</small><b id="delta"></b></div>
  </div>
</header>
<main>
  <section>
    <h2>Budget by task</h2>
    <table id="grid"><thead></thead><tbody></tbody></table>
  </section>
  <div class="stack">
    <section>
      <h2>Case drivers</h2>
      <div class="drivers" id="drivers"></div>
    </section>
    <section>
      <h2>What the system noticed on the last save</h2>
      <ul class="inferred" id="inferred"><li>Nothing saved yet in this session.</li></ul>
    </section>
    <section>
      <h2>Versions</h2>
      <ul class="versions" id="versions"></ul>
    </section>
  </div>
</main>
<footer>
  <button class="primary" id="save" disabled>Save new version</button>
  <button id="reset" disabled>Discard changes</button>
  <a class="button" href="/export.xlsx">Download Excel</a>
  <span id="status"></span>
</footer>
<dialog id="why"><h3 id="whyQ"></h3><p>One optional question. Your answer helps the first draft improve.</p><div id="whyChoices"></div></dialog>
<script>
const money = n => "$" + Math.round(n).toLocaleString("en-US");
let state = null, work = null;
const el = id => document.getElementById(id);
const clone = o => JSON.parse(JSON.stringify(o));
const lineTotal = l => Object.entries(l.hours).reduce((s,[r,h]) => s + h * work.rates_by_role[r], 0) + l.expenses;
const grandTotal = () => work.lines.reduce((s,l) => s + lineTotal(l), 0);
function dirty() { return JSON.stringify(work.lines) !== JSON.stringify(state.budget.lines) || JSON.stringify(work.drivers) !== JSON.stringify(state.budget.drivers); }
function header() {
  el("matter").textContent = "Budget for " + work.matter_id + " (version " + state.version + ")";
  el("path").textContent = "Path: " + work.scenario_id.replaceAll("_", " ");
  el("draftTotal").textContent = money(state.draft_total);
  const t = grandTotal(), d = t - state.draft_total;
  el("total").textContent = money(t);
  el("delta").textContent = (d >= 0 ? "+" : "-") + money(Math.abs(d)).slice(0);
  el("delta").className = Math.abs(d) < 1 ? "" : (d > 0 ? "up" : "down");
  el("save").disabled = el("reset").disabled = !dirty();
}
function render() {
  const roles = Object.keys(work.rates_by_role).sort();
  el("grid").querySelector("thead").innerHTML = "<tr><th>Code</th><th>Task</th>" + roles.map(r => "<th>" + r + " hrs</th>").join("") + "<th>Expenses</th><th>Total</th></tr>";
  const body = el("grid").querySelector("tbody"); body.innerHTML = "";
  let stage = null;
  const original = Object.fromEntries(state.budget.lines.map(l => [l.line_id, l]));
  work.lines.forEach(line => {
    if (line.stage !== stage) { stage = line.stage; const tr = document.createElement("tr"); tr.className = "stage"; tr.innerHTML = "<td colspan='" + (roles.length + 4) + "'>" + stage.replaceAll("_", " ") + "</td>"; body.appendChild(tr); }
    const tr = document.createElement("tr");
    tr.innerHTML = "<td>" + line.utbms_code + "</td><td>" + line.label + "</td>";
    roles.forEach(role => {
      const td = document.createElement("td");
      if (role in line.hours) {
        const input = document.createElement("input"); input.type = "number"; input.min = "0"; input.step = "0.5"; input.value = line.hours[role];
        input.setAttribute("aria-label", line.line_id + " " + role + " hours");
        if (original[line.line_id] && original[line.line_id].hours[role] !== line.hours[role]) input.className = "changed";
        input.addEventListener("change", () => { line.hours[role] = Math.max(0, parseFloat(input.value) || 0); render(); });
        td.appendChild(input);
      }
      tr.appendChild(td);
    });
    const td = document.createElement("td"); const input = document.createElement("input"); input.type = "number"; input.min = "0"; input.step = "100"; input.value = line.expenses;
    input.setAttribute("aria-label", line.line_id + " expenses");
    if (original[line.line_id] && original[line.line_id].expenses !== line.expenses) input.className = "changed";
    input.addEventListener("change", () => { line.expenses = Math.max(0, parseFloat(input.value) || 0); render(); });
    td.appendChild(input); tr.appendChild(td);
    const total = document.createElement("td"); total.textContent = money(lineTotal(line)); tr.appendChild(total);
    body.appendChild(tr);
  });
  const box = el("drivers"); box.innerHTML = "";
  const used = new Set(work.lines.map(l => l.count_driver).filter(Boolean));
  Object.keys(work.drivers).sort().filter(n => used.has(n) || (n === "opt_in_count" && work.claims.includes("flsa_collective"))).forEach(name => {
    const label = document.createElement("label"); label.innerHTML = name.replaceAll("_", " ") + "<small>" + (work.driver_provenance[name] || "").replaceAll("_", " ") + "</small>";
    const input = document.createElement("input"); input.type = "number"; input.min = "0"; input.step = "1"; input.value = work.drivers[name];
    input.setAttribute("aria-label", name);
    if (state.budget.drivers[name] !== work.drivers[name]) input.className = "changed";
    input.addEventListener("change", async () => {
      const drivers = {...work.drivers, [name]: Math.max(0, parseFloat(input.value) || 0)};
      const res = await fetch("/api/reprice", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({drivers})});
      const fresh = (await res.json()).budget;
      const mine = Object.fromEntries(work.lines.map(l => [l.line_id, l]));
      const base = Object.fromEntries(state.budget.lines.map(l => [l.line_id, l]));
      work.lines = fresh.lines.map(l => (l.count_driver === name || JSON.stringify(mine[l.line_id]) === JSON.stringify(base[l.line_id])) ? l : mine[l.line_id]);
      work.drivers = drivers; render();
    });
    box.appendChild(label); box.appendChild(input);
  });
  el("versions").innerHTML = state.versions.slice().reverse().map(v => "<li><span>v" + v.version + " <small>" + v.author_kind.replaceAll("_", " ") + "</small></span><span>" + money(v.total) + "</span></li>").join("");
  header();
}
function describe(a) {
  const amount = a.dollar_effect == null ? "" : " (" + (a.dollar_effect >= 0 ? "+" : "-") + money(Math.abs(a.dollar_effect)) + ")";
  const subject = (a.driver || a.line_id || "all lines").replaceAll("_", " ");
  return a.cause.replaceAll("_", " ") + ": " + subject + amount;
}
function ask(prompts, version) {
  if (!prompts.length) return;
  const p = prompts[0]; el("whyQ").textContent = p.question.replaceAll("_", " ");
  const box = el("whyChoices"); box.innerHTML = "";
  p.choices.forEach(choice => { const b = document.createElement("button"); b.textContent = choice; b.addEventListener("click", async () => {
    await fetch("/api/why", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({version, prompt_id: p.prompt_id, answer: choice === "Skip" ? null : choice})});
    el("why").close(); el("status").textContent = choice === "Skip" ? "Skipped." : "Thanks, recorded."; }); box.appendChild(b); });
  el("why").showModal();
}
async function load() { state = await (await fetch("/api/state")).json(); work = clone(state.budget); render(); }
el("reset").addEventListener("click", () => { work = clone(state.budget); render(); });
el("save").addEventListener("click", async () => {
  const grid = Object.fromEntries(work.lines.map(l => [l.line_id, {hours: l.hours, expenses: l.expenses}]));
  const res = await fetch("/api/save", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify({drivers: work.drivers, grid})});
  const out = await res.json();
  if (!res.ok) { el("status").textContent = "Not saved: " + out.error; return; }
  state = out.state; work = clone(state.budget); render();
  el("status").textContent = out.saved ? "Saved as version " + out.version + "." : "No changes to save.";
  el("inferred").innerHTML = out.attributions.length ? out.attributions.map(a => "<li>" + describe(a) + "</li>").join("") : "<li>No changes.</li>";
  ask(out.why_prompts, out.version);
});
load();
</script>
</body>
</html>
"""
