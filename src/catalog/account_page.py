"""The account page: sign up and sign in with Clerk, then manage agent tokens."""

import base64
import html

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Necsora Catalog - account</title>
<style>
  body { font: 16px/1.5 system-ui, sans-serif; max-width: 52rem; margin: 2rem auto; padding: 0 1rem; color: #1b1f23; }
  h1 { font-size: 1.5rem; } h2 { font-size: 1.15rem; margin-top: 2rem; }
  button { font: inherit; padding: .4rem .9rem; margin-right: .5rem; cursor: pointer; }
  input { font: inherit; padding: .35rem; }
  table { border-collapse: collapse; width: 100%; } th, td { text-align: left; padding: .35rem .5rem; border-bottom: 1px solid #ddd; }
  .note { color: #555; } .error { color: #b00020; } .ok { color: #176b2c; }
  code, pre { background: #f3f4f6; padding: .15rem .35rem; border-radius: 4px; word-break: break-all; }
  pre { padding: .75rem; white-space: pre-wrap; }
  [hidden] { display: none !important; }
</style>
</head>
<body>
<h1>Necsora Catalog</h1>
<p class="note">Register or sign in to choose the modules you use and create the access tokens your agents use.</p>
<p id="status" class="note">Loading...</p>

<section id="signedout" hidden>
  <button id="signup">Register</button>
  <button id="signin">Sign in</button>
</section>

<section id="signedin" hidden>
  <p>Signed in as <strong id="who"></strong> <button id="signout">Sign out</button></p>
  <p id="pending" class="note" hidden>Your account is waiting for approval by an administrator.
     You will be able to create tokens once it is approved: reload this page later.</p>

  <section id="modules" hidden>
    <h2>Modules</h2>
    <p class="note">Choose the components your agents may use. Your agent tokens work only for
       the modules turned on here, and never beyond the access you set for each. Costs are the
       ones the authors declare; nothing is charged by the catalog.</p>
    <table><thead><tr><th>On</th><th>Module</th><th>Cost</th><th>Access</th></tr></thead>
      <tbody id="mlist"></tbody></table>
    <p id="mtotal" class="note"></p>
  </section>

  <section id="tokens" hidden>
    <h2>Agent tokens</h2>
    <p class="note">A token lets an agent act as you. On the catalog it only reads: send it as
       <code>Authorization: Bearer &lt;token&gt;</code>, also to the MCP endpoint <code>/mcp</code>.
       For any other component the agent exchanges it at <code>/oauth/token</code> for a signed
       token that lasts an hour. Your customer tenant: <code id="customer"></code></p>
    <form id="newtoken">
      <input id="tname" placeholder="Agent name" maxlength="100" required>
      <label>access <select id="taccess"><option value="read">read only</option>
        <option value="admin">read and change</option></select></label>
      <label>valid for <input id="tdays" type="number" min="1" value="__DEFAULT_DAYS__" style="width:5rem"> days</label>
      <button>Create token</button>
    </form>
    <div id="created" hidden>
      <p class="ok">Copy this token now: it will not be shown again.</p>
      <pre id="tvalue"></pre>
    </div>
    <table><thead><tr><th>Name</th><th>Token</th><th>Access</th><th>Expires</th><th>Last used</th><th></th></tr></thead>
      <tbody id="tlist"></tbody></table>
    <h2>Token requests</h2>
    <p class="note">The latest requests your agent tokens made to get a module token, accepted or refused.</p>
    <table><thead><tr><th>When</th><th>Token</th><th>Module</th><th>Result</th><th>Scope</th></tr></thead>
      <tbody id="xlist"></tbody></table>
  </section>

  <section id="admin" hidden>
    <h2>Module visibility</h2>
    <p class="note">Hidden modules are not shown to customers and cannot be turned on.</p>
    <table><thead><tr><th>Module</th><th>Listed</th></tr></thead><tbody id="alist"></tbody></table>
    <h2>Users</h2>
    <table><thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Status</th><th></th></tr></thead>
      <tbody id="ulist"></tbody></table>
  </section>
</section>

<script>
const $ = (id) => document.getElementById(id);
const say = (text, cls = "note") => { $("status").textContent = text; $("status").className = cls; };
const when = (v) => v ? new Date(v).toLocaleString() : "never";

async function api(method, path, body) {
  const token = await Clerk.session.getToken();
  const response = await fetch("/account/api" + path, {
    method,
    headers: { Authorization: "Bearer " + token, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || data.title || response.statusText);
  return data;
}

function costText(c) {
  if (!c) return "not declared";
  if (c.model === "free") return "free";
  const quota = c.freeQuota ? `, ${c.freeQuota} ${c.unit || "units"}/month free` : "";
  const cap = c.maxMonthlyCost ? `, max ${c.maxMonthlyCost} ${c.currency}/month` : "";
  if (c.model === "flat") return `${c.price} ${c.currency} per ${c.period}${quota}${cap}`;
  return `${c.price} ${c.currency} per ${c.unit}${quota}${cap}`;
}

function totals(items) {
  const sums = {}; let usage = 0;
  for (const m of items.filter((x) => x.enabled && x.cost)) {
    if (m.cost.model === "flat") {
      const monthly = m.cost.period === "year" ? m.cost.price / 12 : m.cost.price;
      sums[m.cost.currency] = (sums[m.cost.currency] || 0) + monthly;
    } else if (m.cost.model === "usage") usage += 1;
  }
  const fixed = Object.entries(sums).map(([cur, v]) => `${v.toFixed(2)} ${cur}/month`).join(" + ");
  const parts = [];
  parts.push(fixed ? `Fixed costs of your modules: ${fixed}` : "No fixed monthly cost");
  if (usage) parts.push(`${usage} module(s) are charged by usage`);
  return parts.join("; ") + ".";
}

function cell(row, text) { const td = document.createElement("td"); td.textContent = text; row.appendChild(td); return td; }
function action(td, label, handler) {
  const b = document.createElement("button"); b.textContent = label;
  b.onclick = async () => { try { await handler(); await refresh(); } catch (e) { say(e.message, "error"); } };
  td.appendChild(b);
}

async function refresh() {
  const me = await api("GET", "/me");
  $("who").textContent = `${[me.firstName, me.lastName].filter(Boolean).join(" ") || me.email} (${me.email})`;
  const active = me.status === "active";
  $("customer").textContent = me.customerId;
  $("pending").hidden = me.status !== "pending";
  $("modules").hidden = !active;
  $("tokens").hidden = !active;
  $("admin").hidden = !(active && me.role === "admin");
  if (me.status === "disabled") say("Your account has been disabled.", "error"); else say("");
  if (active) {
    const mods = await api("GET", "/modules");
    $("mlist").replaceChildren(...mods.items.map((m) => {
      const tr = document.createElement("tr");
      const on = cell(tr, ""); const box = document.createElement("input");
      box.type = "checkbox"; box.checked = m.enabled;
      box.setAttribute("aria-label", "Turn " + m.name + " on");
      box.onchange = async () => {
        try {
          await (box.checked ? api("PUT", "/modules/" + m.name, { access: "read" }) : api("DELETE", "/modules/" + m.name));
          await refresh();
        } catch (e) { say(e.message, "error"); box.checked = !box.checked; }
      };
      on.appendChild(box);
      const info = cell(tr, `${m.name} ${m.latestVersion || ""}`);
      if (m.description) { const d = document.createElement("div"); d.className = "note"; d.textContent = m.description; info.appendChild(d); }
      cell(tr, costText(m.cost));
      const acc = cell(tr, "");
      if (m.enabled) {
        const sel = document.createElement("select");
        for (const [v, l] of [["read", "read only"], ["admin", "read and change"]]) {
          const o = document.createElement("option"); o.value = v; o.textContent = l; o.selected = m.access === v; sel.appendChild(o);
        }
        sel.onchange = async () => { try { await api("PUT", "/modules/" + m.name, { access: sel.value }); await refresh(); } catch (e) { say(e.message, "error"); } };
        acc.appendChild(sel);
      }
      return tr;
    }));
    $("mtotal").textContent = mods.items.length ? totals(mods.items) : "No modules are available yet.";
    const list = await api("GET", "/tokens");
    $("tlist").replaceChildren(...list.items.map((t) => {
      const tr = document.createElement("tr");
      cell(tr, t.name); cell(tr, t.prefix + "..."); cell(tr, t.access);
      cell(tr, t.revokedAt ? "revoked" : when(t.expiresAt)); cell(tr, when(t.lastUsedAt));
      const td = cell(tr, "");
      if (!t.revokedAt) action(td, "Revoke", () => api("DELETE", "/tokens/" + t.id));
      return tr;
    }));
  }
  if (active) {
    const xs = await api("GET", "/exchanges?limit=50");
    $("xlist").replaceChildren(...xs.items.map((x) => {
      const tr = document.createElement("tr");
      cell(tr, when(x.at)); cell(tr, x.tokenName || "(deleted)"); cell(tr, x.audience);
      cell(tr, x.outcome === "issued" ? "issued" : "refused: " + (x.detail || x.outcome));
      cell(tr, x.grantedScope || x.requestedScope || "");
      return tr;
    }));
  }
  if (active && me.role === "admin") {
    const all = await api("GET", "/admin/modules");
    $("alist").replaceChildren(...all.items.map((m) => {
      const tr = document.createElement("tr");
      cell(tr, m.name);
      const td = cell(tr, m.listed ? "listed " : "hidden ");
      action(td, m.listed ? "Hide" : "List", () => api("PUT", "/admin/modules/" + m.name + "/listing", { listed: !m.listed }));
      return tr;
    }));
    const users = await api("GET", "/users");
    $("ulist").replaceChildren(...users.items.map((u) => {
      const tr = document.createElement("tr");
      cell(tr, [u.firstName, u.lastName].filter(Boolean).join(" ")); cell(tr, u.email);
      cell(tr, u.role); cell(tr, u.status);
      const td = cell(tr, "");
      if (u.id !== me.id) {
        if (u.status !== "active") action(td, "Approve", () => api("PATCH", "/users/" + u.id, { status: "active" }));
        if (u.status !== "disabled") action(td, "Disable", () => api("PATCH", "/users/" + u.id, { status: "disabled" }));
      }
      return tr;
    }));
  }
}

async function show() {
  const signedIn = Boolean(Clerk.user);
  $("signedout").hidden = signedIn; $("signedin").hidden = !signedIn;
  if (!signedIn) { say(""); return; }
  try { await refresh(); } catch (e) { say(e.message, "error"); }
}

window.addEventListener("load", async () => {
  try {
    for (let i = 0; i < 50 && !window.__internal_ClerkUICtor; i++) await new Promise((r) => setTimeout(r, 100));
    await Clerk.load({ ui: { ClerkUI: window.__internal_ClerkUICtor } });
  } catch (e) { say("Could not load the sign-in component.", "error"); return; }
  $("signup").onclick = () => Clerk.openSignUp({});
  $("signin").onclick = () => Clerk.openSignIn({});
  $("signout").onclick = () => Clerk.signOut();
  $("newtoken").onsubmit = async (event) => {
    event.preventDefault();
    try {
      const t = await api("POST", "/tokens", { name: $("tname").value, days: Number($("tdays").value), access: $("taccess").value });
      $("tvalue").textContent = t.token; $("created").hidden = false; $("tname").value = "";
      await refresh();
    } catch (e) { say(e.message, "error"); }
  };
  Clerk.addListener(() => { $("created").hidden = true; show(); });
  await show();
});
</script>
<script async crossorigin src="https://__FRONTEND_API__/npm/@clerk/ui@1/dist/ui.browser.js"></script>
<script async crossorigin src="https://__FRONTEND_API__/npm/@clerk/clerk-js@6/dist/clerk.browser.js"
        data-clerk-publishable-key="__PUBLISHABLE_KEY__"></script>
</body>
</html>
"""


def frontend_api(publishable_key: str) -> str:
    """The Clerk Frontend API host is encoded in the publishable key (pk_test_<base64>$)."""
    encoded = publishable_key.split("_", 2)[-1]
    encoded += "=" * (-len(encoded) % 4)
    try:
        host = base64.b64decode(encoded).decode().rstrip("$")
    except ValueError as exc:
        raise ValueError("Not a Clerk publishable key") from exc
    if not host or "/" in host or " " in host:
        raise ValueError("Not a Clerk publishable key")
    return host


def render(publishable_key: str, default_days: int) -> str:
    return (
        PAGE.replace("__FRONTEND_API__", html.escape(frontend_api(publishable_key)))
        .replace("__PUBLISHABLE_KEY__", html.escape(publishable_key))
        .replace("__DEFAULT_DAYS__", str(default_days))
    )
