const { useState, useEffect, useCallback } = React;
const html = htm.bind(React.createElement);

const MODELS = ["openai/gpt-oss-20b", "openai/gpt-oss-120b", "gemini-3.5-flash-lite", "gemini-3.8-flash"];
const POLICIES = ["cheapest", "fastest", "best_quality"];
const rupees = (v) => "₹" + Number(v || 0).toFixed(4);
const percent = (v) => (v === null || v === undefined ? "–" : (v * 100).toFixed(1) + "%");
const ms = (v) => (v === null || v === undefined ? "–" : v.toLocaleString() + " ms");
const when = (v) => new Date(v).toLocaleTimeString();

async function request(token, path, method = "GET", body) {
  const res = await fetch("/api/admin" + path, {
    method,
    headers: { "X-Admin-Token": token, "Content-Type": "application/json" },
    body: body && JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = data.detail || (data.error && data.error.message) || res.statusText;
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return data;
}

// Reload a GET endpoint now and then every `every` milliseconds.
function useData(api, path, every) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const reload = useCallback(() => api(path).then((d) => { setData(d); setError(""); }, (e) => setError(e.message)), [api, path]);
  useEffect(() => {
    reload();
    if (!every) return;
    const timer = setInterval(reload, every);
    return () => clearInterval(timer);
  }, [reload, every]);
  return [data, reload, error];
}

const Card = ({ title, children }) => html`<section className="card">${title && html`<h2>${title}</h2>`}${children}</section>`;
const Stat = ({ label, value }) => html`<div className="stat"><span>${label}</span><strong>${value}</strong></div>`;
const Tag = ({ kind, children }) => html`<span className=${"tag " + (kind || "")}>${children}</span>`;

function Table({ columns, rows, empty = "No data yet" }) {
  if (!rows || !rows.length) return html`<p className="muted">${empty}</p>`;
  return html`<div className="wrap"><table>
    <thead><tr>${columns.map((c) => html`<th key=${c[0]}>${c[0]}</th>`)}</tr></thead>
    <tbody>${rows.map((row, i) => html`<tr key=${i}>${columns.map((c) => html`<td key=${c[0]} className=${c[2]}>${c[1](row)}</td>`)}</tr>`)}</tbody>
  </table></div>`;
}

function Bars({ items, format }) {
  if (!items.length) return html`<p className="muted">No data yet</p>`;
  const top = Math.max(...items.map((i) => i.value), 0) || 1;
  return items.map((i) => html`<div className="bar" key=${i.label}>
    <span>${i.label}</span><div><i style=${{ width: (i.value / top) * 100 + "%" }}></i></div><em>${format(i.value)}</em></div>`);
}

function Dashboard({ api }) {
  const [hours, setHours] = useState(24);
  const [stats, , error] = useData(api, "/stats?hours=" + hours, 5000);
  const [teams] = useData(api, "/teams", 15000);
  if (!stats) return html`<p className="muted">${error || "Loading…"}</p>`;
  const names = Object.fromEntries((teams || []).map((t) => [t.id, `${t.name} #${t.id}`]));
  const team = (id) => names[id] || "#" + id;
  const o = stats.overall;
  return html`<div>
    <div className="row" style=${{ marginBottom: 14 }}>
      <span className="muted">Refreshes every 5 seconds</span>
      <select style=${{ width: "auto" }} value=${hours} onChange=${(e) => setHours(+e.target.value)}>
        <option value="1">Last hour</option><option value="24">Last 24 hours</option><option value="168">Last 7 days</option>
      </select>
    </div>
    <div className="stats">
      <${Stat} label="Requests" value=${o.requests} />
      <${Stat} label="Latency p50" value=${ms(o.p50_ms)} />
      <${Stat} label="Latency p95" value=${ms(o.p95_ms)} />
      <${Stat} label="Error rate" value=${percent(o.error_rate)} />
      <${Stat} label="Cache hit rate" value=${percent(o.cache_hit_rate)} />
      <${Stat} label="Fallback rate" value=${percent(o.fallback_rate)} />
      <${Stat} label="Spend" value=${rupees(o.spend_inr)} />
    </div>
    <div className="two">
      <${Card} title="Spend by team"><${Bars} format=${rupees}
        items=${stats.by_team.map((t) => ({ label: team(t.team_id), value: t.spend_inr || 0 }))} /><//>
      <${Card} title="A/B variants"><${Table} rows=${stats.ab} empty="Turn on A/B for a team to compare models" columns=${[
        ["Team", (r) => team(r.team_id)], ["Variant", (r) => r.variant], ["Model", (r) => r.model],
        ["Requests", (r) => r.requests], ["p95", (r) => ms(r.p95_ms)], ["Errors", (r) => percent(r.error_rate)],
        ["Spend", (r) => rupees(r.spend_inr)]]} /><//>
    </div>
    <${Card} title="Recent traces"><${Table} rows=${stats.recent} columns=${[
      ["Time", (r) => when(r.created_at)], ["Team", (r) => team(r.team_id)], ["Route", (r) => r.route],
      ["Provider", (r) => r.provider || "–"], ["Model", (r) => r.model || "–"],
      ["Tokens", (r) => `${r.prompt_tokens} + ${r.completion_tokens}`], ["Cost", (r) => rupees(r.cost_inr)],
      ["Latency", (r) => ms(r.latency_ms)],
      ["Cache", (r) => html`<${Tag} kind=${r.cache_status === "hit" ? "ok" : ""}>${r.cache_status}<//>`],
      ["Fallback", (r) => (r.fallback_used ? html`<${Tag} kind="warn">yes<//>` : "no")],
      ["Status", (r) => html`<${Tag} kind=${r.status < 400 ? "ok" : "bad"}>${r.status}<//>`],
      ["Prompt (masked)", (r) => r.preview || r.error || "", "long"]]} /><//>
  </div>`;
}

const EMPTY = { id: null, name: "", rpm: 60, budget_inr: 500, token_budget: 1000000, policy: "cheapest", refund_policy: "",
  blocked: "", cache_threshold: 0.95, cache_ttl: 3600, ab_model: "", ab_percent: 0, shadow_model: "" };

function Teams({ api, run }) {
  const [teams, reload] = useData(api, "/teams");
  const [f, setF] = useState(EMPTY);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const input = (label, k, type = "text", extra = {}) => html`<label>${label}
    <input type=${type} value=${f[k]} onChange=${set(k)} ...${extra} /></label>`;
  const select = (label, k, options, blank) => html`<label>${label}<select value=${f[k]} onChange=${set(k)}>
    ${blank && html`<option value="">${blank}</option>`}${options.map((o) => html`<option key=${o}>${o}</option>`)}</select></label>`;
  const edit = (t) => setF({ ...EMPTY, ...t, blocked: t.blocked_topics.join(", "), ab_model: t.ab_model || "",
    shadow_model: t.shadow_model || "", refund_policy: t.route_policies["refund-agent"] || "" });
  const save = (e) => {
    e.preventDefault();
    const { id, blocked, refund_policy, spent_inr, spent_tokens, ...rest } = f;
    const routes = { ...(f.route_policies || {}) };
    if (refund_policy) routes["refund-agent"] = refund_policy; else delete routes["refund-agent"];
    const body = { ...rest, rpm: +f.rpm, budget_inr: +f.budget_inr, token_budget: +f.token_budget,
      cache_threshold: +f.cache_threshold, cache_ttl: +f.cache_ttl, ab_percent: +f.ab_percent,
      ab_model: f.ab_model || null, shadow_model: f.shadow_model || null, route_policies: routes,
      blocked_topics: blocked.split(",").map((s) => s.trim()).filter(Boolean) };
    run(async () => {
      const res = await api(id ? "/teams/" + id : "/teams", id ? "PUT" : "POST", body);
      setF(EMPTY); reload();
      return id ? "Team saved" : "Team created. Copy the key now, it is shown once: " + res.api_key;
    });
  };
  const newKey = (t) => run(async () => "New key for " + t.name + ": " + (await api(`/teams/${t.id}/keys`, "POST")).api_key);
  const revoke = (t) => confirm(`Revoke all keys for ${t.name}?`) &&
    run(async () => { await api(`/teams/${t.id}/keys`, "DELETE"); return "Keys revoked"; });
  return html`<div>
    <${Card} title="Teams"><${Table} rows=${teams} columns=${[
      ["Team", (t) => `${t.name} #${t.id}`], ["RPM", (t) => t.rpm], ["Policy", (t) => t.policy],
      ["Spent / budget", (t) => `${rupees(t.spent_inr)} / ₹${t.budget_inr}`],
      ["Tokens", (t) => `${t.spent_tokens.toLocaleString()} / ${t.token_budget.toLocaleString()}`],
      ["Blocked", (t) => t.blocked_topics.join(", ") || "–"],
      ["Actions", (t) => html`<button className="small" onClick=${() => edit(t)}>Edit</button>
        <button className="small" onClick=${() => newKey(t)}>New key</button>
        <button className="small" onClick=${() => revoke(t)}>Revoke</button>`]]} /><//>
    <${Card} title=${f.id ? `Edit team #${f.id}` : "Create team"}><form onSubmit=${save}>
      ${input("Name", "name", "text", { required: true })}
      ${input("Requests per minute", "rpm", "number", { min: 0 })}
      ${input("Budget (₹)", "budget_inr", "number", { min: 0, step: "any" })}
      ${input("Token budget", "token_budget", "number", { min: 0 })}
      ${select("Default routing policy", "policy", POLICIES)}
      ${select("Refund agent route policy", "refund_policy", POLICIES, "Same as default")}
      ${input("Blocked topics (comma separated)", "blocked")}
      ${input("Cache similarity threshold", "cache_threshold", "number", { min: 0, max: 1, step: 0.01 })}
      ${input("Cache TTL (seconds)", "cache_ttl", "number", { min: 1 })}
      ${select("A/B candidate model", "ab_model", MODELS, "Off")}
      ${input("A/B traffic (%)", "ab_percent", "number", { min: 0, max: 100 })}
      ${select("Shadow model", "shadow_model", MODELS, "Off")}
      <div className="row full"><button className="primary">${f.id ? "Save changes" : "Create team"}</button>
        ${f.id && html`<button type="button" onClick=${() => setF(EMPTY)}>Cancel</button>`}</div>
    </form><//>
  </div>`;
}

function Prompts({ api, run }) {
  const [prompts, reload] = useData(api, "/prompts");
  const [name, setName] = useState("refund-policy");
  const [template, setTemplate] = useState("");
  const add = (e) => { e.preventDefault(); run(async () => {
    const res = await api("/prompts", "POST", { name, template }); setTemplate(""); reload();
    return `Added version ${res.version} of ${name}. Promote it to make it live.`; }); };
  const promote = (p) => run(async () => {
    await api(`/prompts/${encodeURIComponent(p.name)}/promote`, "POST", { version: p.version }); reload();
    return `${p.name} v${p.version} is now live. No deploy needed.`; });
  return html`<div className="two">
    <${Card} title="Versions">${(prompts || []).map((p) => html`<div key=${p.name + p.version} className=${"prompt" + (p.is_active ? " live" : "")}>
      <div className="row"><b>${p.name} v${p.version}</b>
        ${p.is_active ? html`<${Tag} kind="ok">Live<//>` : html`<button className="small" onClick=${() => promote(p)}>Promote</button>`}</div>
      <div className="muted">${p.template}</div></div>`)}<//>
    <${Card} title="New version"><form onSubmit=${add}>
      <label className="full">Prompt name<input value=${name} required onChange=${(e) => setName(e.target.value)} /></label>
      <label className="full">Template, variables as {{name}}<textarea rows="7" required value=${template} onChange=${(e) => setTemplate(e.target.value)}></textarea></label>
      <div><button className="primary">Add version</button></div>
    </form><//>
  </div>`;
}

function Evals({ api, run }) {
  const [runs, reload] = useData(api, "/evals", 4000);
  const [datasets, reloadSets] = useData(api, "/datasets");
  const [shadow] = useData(api, "/shadow", 10000);
  const [name, setName] = useState("my-dataset");
  const [cases, setCases] = useState('[{"input": "My food was cold. Refund? Answer YES or NO first.", "expected": ["yes"]}]');
  const [dataset, setDataset] = useState("refunds");
  const start = () => run(async () => { const r = await api("/evals", "POST", { dataset }); reload(); return `Eval run #${r.id} queued`; });
  const save = (e) => { e.preventDefault(); run(async () => {
    await api("/datasets", "POST", { name, cases: JSON.parse(cases) }); reloadSets(); return "Dataset saved"; }); };
  return html`<div>
    <${Card} title="Prompt v1 vs v2 on two models"><div className="row">
      <select style=${{ width: 220 }} value=${dataset} onChange=${(e) => setDataset(e.target.value)}>
        ${(datasets || []).map((d) => html`<option key=${d.name} value=${d.name}>${d.name} (${d.cases.length} cases)</option>`)}</select>
      <button className="primary" onClick=${start}>Run comparison</button></div><//>
    ${(runs || []).slice(0, 5).map((r) => html`<${Card} key=${r.id} title=${`Run #${r.id} · ${r.dataset} · ${r.status}`}>
      <${Table} rows=${r.results} empty="Running…" columns=${[
        ["Prompt", (x) => "v" + x.version], ["Model", (x) => x.model],
        ["Accuracy", (x) => html`<${Tag} kind=${x.accuracy >= 0.75 ? "ok" : "warn"}>${percent(x.accuracy)}<//>`],
        ["Avg latency", (x) => ms(x.avg_latency_ms)], ["Cost", (x) => rupees(x.cost_inr)],
        ["Errors", (x) => x.errors ? html`<span title=${x.first_error}>${x.errors}</span>` : x.error || 0]]} /><//>`)}
    <${Card} title="Shadow traffic report"><${Table} rows=${shadow && shadow.summary} empty="Set a shadow model on a team, then send requests" columns=${[
      ["Live model", (r) => r.primary_model], ["Shadow model", (r) => r.shadow_model], ["Samples", (r) => r.samples],
      ["Errors", (r) => r.errors], ["Live ms", (r) => r.primary_ms], ["Shadow ms", (r) => r.shadow_ms],
      ["Live cost", (r) => rupees(r.primary_inr)], ["Shadow cost", (r) => rupees(r.shadow_inr)],
      ["Text similarity", (r) => percent(r.text_similarity)]]} /><//>
    <${Card} title="Add dataset"><form onSubmit=${save}>
      <label>Name<input value=${name} required onChange=${(e) => setName(e.target.value)} /></label>
      <label className="full">Cases (JSON)<textarea rows="4" value=${cases} onChange=${(e) => setCases(e.target.value)}></textarea></label>
      <div><button>Save dataset</button></div></form><//>
  </div>`;
}

function Agent({ api, run, busy }) {
  const [message, setMessage] = useState("Please refund order TOM-1001, the food arrived cold");
  const [out, setOut] = useState(null);
  const go = (e) => { e.preventDefault(); setOut(null); run(async () => { setOut(await api("/agent", "POST", { message })); }); };
  return html`<${Card} title="Refund resolution agent">
    <p className="muted">Mock orders: TOM-1001 to TOM-1004. Every model call goes through the gateway.</p>
    <form onSubmit=${go} className="row"><input value=${message} onChange=${(e) => setMessage(e.target.value)} />
      <button className="primary" disabled=${busy}>${busy ? "Working…" : "Run agent"}</button></form>
    ${out && html`<ol className="steps">
      ${out.steps.map((s, i) => html`<li key=${i}><${Tag}>${s.tool}<//><pre>${JSON.stringify(s.result, null, 2)}</pre></li>`)}
      <li>${out.answer ? html`<b>${out.answer}</b>` : html`<${Tag} kind="bad">${JSON.stringify(out.error)}<//>`}</li></ol>`}
  <//>`;
}

const PAGES = { Dashboard, Teams, Prompts, Evals, Agent };

function App() {
  const [token, setToken] = useState(sessionStorage.getItem("token") || "");
  const [typed, setTyped] = useState("");
  const [page, setPage] = useState("Dashboard");
  const [note, setNote] = useState(null);
  const [busy, setBusy] = useState(false);
  const api = useCallback((path, method, body) => request(token, path, method, body), [token]);
  const run = async (work) => {
    setBusy(true); setNote(null);
    try { const text = await work(); if (text) setNote({ text }); }
    catch (e) { setNote({ text: e.message, error: true }); }
    setBusy(false);
  };
  const login = (e) => { e.preventDefault(); run(async () => {
    await request(typed, "/prompts"); sessionStorage.setItem("token", typed); setToken(typed); }); };
  const logout = () => { sessionStorage.removeItem("token"); setToken(""); setNote(null); };
  const notice = note && html`<div className=${"note" + (note.error ? " err" : "")}>${note.text}</div>`;

  if (!token) return html`<div className="login card"><h2 className="brand"><b>Tomato</b> AI Platform</h2>${notice}
    <form onSubmit=${login}><label>Admin token<input type="password" autoFocus value=${typed} onChange=${(e) => setTyped(e.target.value)} /></label>
    <button className="primary" disabled=${busy}>Sign in</button></form></div>`;

  const Page = PAGES[page];
  return html`<div>
    <header><div className="brand"><b>Tomato</b> AI Platform</div>
      <nav>${Object.keys(PAGES).map((p) => html`<button key=${p} className=${p === page ? "on" : ""} onClick=${() => { setPage(p); setNote(null); }}>${p}</button>`)}</nav>
      <button onClick=${logout}>Sign out</button></header>
    <main>${notice}<${Page} api=${api} run=${run} busy=${busy} /></main>
  </div>`;
}

ReactDOM.createRoot(document.getElementById("root")).render(html`<${App} />`);
