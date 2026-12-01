"use strict";
/* TrueOwner ZW front end. No framework: small views, one router, text is always set via
   text nodes (never innerHTML) so names and file names typed by users cannot inject markup. */

const state = { token: sessionStorage.getItem("to_token"), user: JSON.parse(sessionStorage.getItem("to_user") || "null") };
const app = document.getElementById("app");

const h = (tag, props = {}, ...kids) => {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (v === true) el.setAttribute(k, "");
    else if (v !== false && v != null) el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid.nodeType ? kid : document.createTextNode(kid));
  return el;
};
const money = n => "US$" + Number(n).toFixed(2);
const say = msg => { document.getElementById("live").textContent = msg; };

async function api(path, { method = "GET", body, form, raw } = {}) {
  const headers = {};
  if (state.token) headers.Authorization = "Bearer " + state.token;
  let payload;
  if (form) payload = form;
  else if (body) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  const res = await fetch("/api" + path, { method, headers, body: payload });
  if (res.status === 401 && state.token) { signOut(); throw new Error("Your session has expired. Sign in again."); }
  if (!res.ok) {
    let msg = "Something went wrong. Try again.";
    try { const j = await res.json(); msg = typeof j.detail === "string" ? j.detail : "Check the details you entered."; } catch {}
    throw new Error(msg);
  }
  return raw ? res.blob() : res.json();
}

function signIn(data) {
  state.token = data.token; state.user = data.user;
  sessionStorage.setItem("to_token", data.token); sessionStorage.setItem("to_user", JSON.stringify(data.user));
  location.hash = "#check"; route();
}
function signOut() {
  state.token = null; state.user = null; sessionStorage.clear(); location.hash = ""; route();
}

/* ---------- shared pieces ---------- */
const Plate = (text, small) => h("span", { class: "plate" + (small ? " small" : ""), role: "img", "aria-label": "Number plate " + text },
  h("span", { class: "plate-side" }, h("i", {}, "ZIMBABWE")), h("span", { class: "plate-text" }, text));

const Alerts = list => h("ul", { class: "plain" }, list.map(a =>
  h("li", { class: "alert " + a.level }, h("b", {}, { urgent: "Urgent:", notice: "Notice:", ok: "OK:" }[a.level]), a.text)));

const Badge = s => h("span", { class: "badge " + s }, s);
const Err = () => h("p", { class: "err", role: "alert" });
function guard(box, fn) {  // run an action, show its error in `box`
  return async e => {
    e?.preventDefault?.(); box.textContent = "";
    try { await fn(e); } catch (err) { box.textContent = err.message; say(err.message); }
  };
}

/* ---------- auth ---------- */
function AuthView() {
  let mode = "login";
  const box = h("div");
  const draw = () => {
    const err = Err();
    const f = h("form", { onsubmit: guard(err, async () => {
      const d = Object.fromEntries(new FormData(f));
      signIn(await api(mode === "login" ? "/auth/login" : "/auth/register", { method: "POST", body: d }));
    }) },
      h("label", { for: "nid" }, "National ID"), h("input", { id: "nid", name: "national_id", required: true, autocomplete: "username", placeholder: "63-123456A42" }),
      mode === "register" && [
        h("label", { for: "fn" }, "Full name"), h("input", { id: "fn", name: "full_name", required: true, autocomplete: "name" }),
        h("div", { class: "row" },
          h("div", {}, h("label", { for: "ph" }, "Phone"), h("input", { id: "ph", name: "phone", autocomplete: "tel" })),
          h("div", {}, h("label", { for: "ro" }, "I am registering as"), h("select", { id: "ro", name: "role" },
            h("option", { value: "owner" }, "A vehicle owner or seller"), h("option", { value: "buyer" }, "A buyer")))),
        h("label", { for: "ad" }, "Address"), h("input", { id: "ad", name: "address", autocomplete: "street-address" })],
      h("label", { for: "pw" }, mode === "login" ? "Password" : "Password (at least 8 characters)"),
      h("input", { id: "pw", name: "password", type: "password", required: true, minlength: mode === "register" ? 8 : null, autocomplete: mode === "login" ? "current-password" : "new-password" }),
      err, h("div", { class: "actions" }, h("button", {}, mode === "login" ? "Sign in" : "Create account")));
    box.replaceChildren(
      h("div", { class: "tabs", role: "tablist" },
        ["login", "register"].map(m => h("button", { role: "tab", type: "button", "aria-selected": String(mode === m), onclick: () => { mode = m; draw(); } }, m === "login" ? "Sign in" : "Register"))),
      f);
  };
  draw();
  return h("section", { class: "sheet", style: "max-width:34rem;margin:2rem auto" },
    h("h1", {}, "Know who really owns the vehicle."),
    h("p", { class: "muted" }, "Check ownership, licence, insurance and debts in one search, and move a vehicle into the buyer's name online."), box);
}

/* ---------- check vehicle ---------- */
function CheckView(prefill) {
  const out = h("div"), err = Err();
  const run = async q => {
    const r = await api("/vehicles/search", { method: "POST", body: { query: q } });
    out.replaceChildren(VehicleResult(r, run));
    say(r.ownership.message);
  };
  const input = h("input", { id: "q", required: true, minlength: 3, placeholder: "e.g. AEX 1234 or a VIN", value: prefill || "", autocomplete: "off" });
  return h("div", {},
    h("h1", {}, "Check a vehicle"),
    h("form", { class: "sheet", onsubmit: guard(err, () => run(input.value)) },
      h("label", { for: "q" }, "Number plate or VIN"), input, err,
      h("div", { class: "actions" }, h("button", {}, "Check vehicle"))),
    out);
}

function VehicleResult(r, refresh) {
  const v = r.vehicle, o = r.ownership, me = state.user, err = Err();
  const pay = (kind, id) => guard(err, async () => { await api(`/admin/${kind}/${id}/pay`, { method: "POST" }); await refresh(v.plate); });
  return h("section", { class: "sheet" },
    h("div", { class: "verdict" }, Plate(v.plate),
      h("div", { class: "stamp" + (o.verified ? "" : " bad"), role: "status" }, o.verified ? "Owner verified" : "Not the owner of record")),
    o.penalty && h("p", { class: "err" }, `A penalty of ${money(o.penalty.amount)} is recorded against you: ${o.penalty.months} month(s) since the sale on ${o.penalty.sale_date}. It grows each month until the transfer is approved.`),
    h("h2", {}, `${v.year} ${v.make} ${v.model}`),
    h("dl", { class: "facts" },
      h("dt", {}, "VIN"), h("dd", {}, v.vin),
      h("dt", {}, "Registered owner"), h("dd", {}, `${r.owner.name} (${r.owner.national_id})`),
      h("dt", {}, "Licence"), h("dd", {}, r.licence ? `${r.licence.issue_date} to ${r.licence.expiry_date}` : "None on record"),
      h("dt", {}, "Insurance"), h("dd", {}, r.insurance ? `${r.insurance.insurer}, until ${r.insurance.expiry_date}` : "None on record")),
    h("hr", { class: "rule" }), h("h3", {}, "Status"), Alerts(r.alerts),
    (r.debts.length || r.penalties.length) ? h("div", { class: "scroll" }, h("table", {},
      h("thead", {}, h("tr", {}, ["What", "Amount", "Date", ""].map(t => h("th", {}, t)))),
      h("tbody", {},
        r.debts.map(d => h("tr", {}, h("td", {}, d.type), h("td", {}, money(d.amount)), h("td", {}, "Due " + d.due_date),
          h("td", {}, me.role === "admin" && h("button", { class: "alt", onclick: pay("debts", d.debt_id) }, "Record payment")))),
        r.penalties.map(p => h("tr", {}, h("td", {}, "Late-transfer penalty"), h("td", {}, money(p.amount)), h("td", {}, "Assessed " + p.assessed_on),
          h("td", {}, me.role === "admin" && h("button", { class: "alt", onclick: pay("penalties", p.penalty_id) }, "Record payment"))))))) : null,
    err,
    ["owner", "buyer"].includes(me.role) && !r.open_transfer && (me.role === "buyer" || o.verified) &&
      h("div", { class: "actions" }, h("a", { class: "btn", href: "#new/" + encodeURIComponent(v.plate) }, "Start a change of ownership")),
    r.open_transfer && h("p", { class: "muted" }, "An application for this vehicle is already open."));
}

/* ---------- transfers ---------- */
async function TransfersView() {
  const list = await api("/transfers");
  return h("div", {}, h("h1", {}, "My transfers"),
    list.length ? TransferTable(list) : h("p", { class: "sheet" }, "No applications yet. Search for a vehicle and choose “Start a change of ownership”."));
}
const TransferTable = list => h("div", { class: "scroll" }, h("table", {},
  h("thead", {}, h("tr", {}, ["Vehicle", "Seller", "Buyer", "Sale date", "Status", ""].map(t => h("th", {}, t)))),
  h("tbody", {}, list.map(t => h("tr", {}, h("td", {}, Plate(t.plate, true)), h("td", {}, t.seller.name), h("td", {}, t.buyer.name),
    h("td", {}, t.sale_date), h("td", {}, Badge(t.status)), h("td", {}, h("a", { href: "#transfer/" + t.transfer_id }, "Open")))))));

function NewTransferView(plate) {
  const me = state.user, err = Err(), today = new Date().toISOString().slice(0, 10);
  const f = h("form", { class: "sheet", onsubmit: guard(err, async () => {
    const d = Object.fromEntries(new FormData(f));
    const t = await api("/transfers", { method: "POST", body: d });
    location.hash = "#transfer/" + t.transfer_id;
  }) },
    h("label", { for: "veh" }, "Number plate or VIN"), h("input", { id: "veh", name: "vehicle", required: true, value: plate || "" }),
    h("div", { class: "row" },
      h("div", {}, h("label", { for: "sid" }, "Seller's national ID"), h("input", { id: "sid", name: "seller_id", required: true, value: me.role === "owner" ? me.national_id : "" })),
      h("div", {}, h("label", { for: "bid" }, "Buyer's national ID"), h("input", { id: "bid", name: "buyer_id", required: true, value: me.role === "buyer" ? me.national_id : "" }))),
    h("label", { for: "sd" }, "Date of sale"), h("input", { id: "sd", name: "sale_date", type: "date", required: true, max: today }),
    h("p", { class: "muted" }, "The buyer needs a TrueOwner account. The longer a sold vehicle stays in the seller's name, the higher the penalty."),
    err, h("div", { class: "actions" }, h("button", {}, "Create application")));
  return h("div", {}, h("h1", {}, "Change of ownership"), f);
}

async function TransferView(id) {
  const t = await api("/transfers/" + id), me = state.user;
  const isAdmin = me.role === "admin", isParty = !isAdmin;
  const box = h("div"), err = Err();
  const add = (...k) => box.append(...k.flat(Infinity).filter(x => x != null && x !== false));
  const reload = () => route();
  const viewDoc = d => guard(err, async () => { window.open(URL.createObjectURL(await api(`/documents/${d.doc_id}/file`, { raw: true })), "_blank"); });
  const reason = h("textarea", { id: "why", rows: 3, placeholder: "Tell the applicant what to fix" });

  const docRow = req => {
    const d = t.documents.find(x => x.doc_type === req.key);
    const file = h("input", { type: "file", accept: ".pdf,.jpg,.jpeg,.png", "aria-label": "Choose file for " + req.label });
    return h("div", { class: "docrow" },
      h("div", {}, h("b", {}, req.label), h("div", { class: "muted" }, d ? `${d.original_name}: ${d.verified ? "verified by admin" : "uploaded, not yet verified"}` : "Not uploaded")),
      h("div", { class: "actions", style: "margin:0" },
        d && h("button", { class: "alt", onclick: viewDoc(d) }, "View"),
        isAdmin && d && !d.verified && t.status === "submitted" && h("button", { class: "ok", onclick: guard(err, async () => { await api(`/documents/${d.doc_id}/verify`, { method: "POST" }); reload(); }) }, "Verify"),
        isParty && t.status === "draft" && [file, h("button", { onclick: guard(err, async () => {
          if (!file.files[0]) throw new Error("Choose a file first.");
          const fd = new FormData(); fd.append("doc_type", req.key); fd.append("file", file.files[0]);
          await api(`/transfers/${t.transfer_id}/documents`, { method: "POST", form: fd }); reload();
        }) }, d ? "Replace" : "Upload")]));
  };

  add(
    h("div", { class: "verdict" }, Plate(t.plate), Badge(t.status)),
    h("dl", { class: "facts" }, h("dt", {}, "Vehicle"), h("dd", {}, t.vehicle), h("dt", {}, "Seller"), h("dd", {}, `${t.seller.name} (${t.seller.national_id})`),
      h("dt", {}, "Buyer"), h("dd", {}, `${t.buyer.name} (${t.buyer.national_id})`), h("dt", {}, "Date of sale"), h("dd", {}, t.sale_date)),
    t.status === "rejected" && h("p", { class: "err" }, "Rejected: " + t.reason),
    h("hr", { class: "rule" }), h("h3", {}, "Documents"), t.required_documents.map(docRow),
    h("hr", { class: "rule" }), h("h3", {}, "Checks before submission"),
    h("ul", { class: "plain" }, t.checks.map(c => h("li", { class: "alert " + (c.ok ? "ok" : "urgent") }, h("b", {}, c.ok ? "Pass:" : "Fix:"), c.detail))),
    err);
  const actions = h("div", { class: "actions" });
  if (isParty && t.status === "draft") actions.append(h("button", { onclick: guard(err, async () => { await api(`/transfers/${t.transfer_id}/submit`, { method: "POST" }); reload(); }) }, "Submit application"));
  if (isAdmin && t.status === "submitted") {
    add(h("label", { for: "why" }, "Reason (needed to reject)"), reason);
    actions.append(
      h("button", { class: "ok", onclick: guard(err, async () => { const r = await api(`/transfers/${t.transfer_id}/approve`, { method: "POST" }); location.hash = "#cert/" + r.certificate_id; }) }, "Approve and issue certificate"),
      h("button", { class: "danger", onclick: guard(err, async () => { await api(`/transfers/${t.transfer_id}/reject`, { method: "POST", body: { reason: reason.value } }); reload(); }) }, "Reject"));
  }
  if (t.certificate_id) actions.append(h("a", { class: "btn", href: "#cert/" + t.certificate_id }, "Open ownership certificate"));
  add(actions);
  return h("div", {}, h("h1", {}, "Application " + t.transfer_id), h("section", { class: "sheet" }, box));
}

/* ---------- admin queue, reports, audit ---------- */
async function QueueView() {
  const sel = h("select", { id: "st", onchange: () => { location.hash = "#queue/" + sel.value; } },
    ["submitted", "draft", "approved", "rejected", ""].map(s => h("option", { value: s }, s || "all")));
  const status = (location.hash.split("/")[1] ?? "submitted"); sel.value = status;
  const list = await api("/transfers" + (status ? "?status=" + status : ""));
  return h("div", {}, h("h1", {}, "Approval queue"), h("label", { for: "st" }, "Show"), sel,
    h("div", { style: "margin-top:1rem" }, list.length ? TransferTable(list) : h("p", { class: "sheet" }, "Nothing here. New applications appear when buyers submit them.")));
}

async function ReportsView() {
  const r = await api("/reports"), err = Err();
  const recalc = guard(err, async () => { const x = await api("/admin/penalties/recalculate", { method: "POST" }); say(`${x.updated} penalties updated`); err.textContent = `${x.updated} penalties updated.`; });
  const T = (head, rows) => h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, head.map(x => h("th", {}, x)))), h("tbody", {}, rows.map(r => h("tr", {}, r.map(c => h("td", {}, c)))))));
  return h("div", {}, h("h1", {}, "Reports"),
    h("section", { class: "sheet" }, h("h3", {}, "Transfers by status"), T(["Status", "Applications"], Object.entries(r.transfers_by_status))),
    h("section", { class: "sheet" }, h("h3", {}, "Applications by month"), T(["Month", "Applications"], r.transfers_by_month.map(m => [m.month, m.count]))),
    h("section", { class: "sheet" }, h("h3", {}, "Penalties"), h("p", {}, `${r.open_penalties.count} open, ${money(r.open_penalties.total)} in total.`),
      h("button", { class: "alt", onclick: recalc }, "Recalculate for this month"), err),
    h("section", { class: "sheet" }, h("h3", {}, "Outstanding debts"), T(["Type", "Count", "Total"], r.unpaid_debts.map(d => [d.type, d.count, money(d.total)]))));
}

async function AuditView() {
  const rows = await api("/audit");
  return h("div", {}, h("h1", {}, "Audit log"), h("div", { class: "scroll" }, h("table", {},
    h("thead", {}, h("tr", {}, ["When (UTC)", "Who", "Action", "Target", "Detail"].map(t => h("th", {}, t)))),
    h("tbody", {}, rows.map(r => h("tr", {}, [r.at.replace("T", " "), r.actor, r.action, r.target, r.detail].map(c => h("td", {}, c))))))));
}

/* ---------- certificate & scan ---------- */
async function CertView(id) {
  const c = await api("/certificates/" + id);
  const img = h("img", { alt: "Barcode " + c.barcode, width: 420 });
  api(`/certificates/${id}/barcode.svg`, { raw: true }).then(b => { img.src = URL.createObjectURL(b); });
  return h("div", {}, h("div", { class: "cert" },
    h("div", { class: "stamp" }, "Issued"),
    h("h1", {}, "Certificate of ownership"), h("p", { class: "muted", style: "margin-inline:auto" }, "Zimbabwe vehicle ownership exchange"),
    Plate(c.vehicle.plate),
    h("dl", { class: "facts" }, h("dt", {}, "Vehicle"), h("dd", {}, `${c.vehicle.year} ${c.vehicle.make} ${c.vehicle.model}`),
      h("dt", {}, "VIN"), h("dd", {}, c.vehicle.vin), h("dt", {}, "New owner"), h("dd", {}, `${c.new_owner.name} (${c.new_owner.national_id})`),
      h("dt", {}, "Previous owner"), h("dd", {}, c.previous_owner.name), h("dt", {}, "Date of sale"), h("dd", {}, c.sale_date), h("dt", {}, "Issued"), h("dd", {}, c.issued_on)),
    img, h("div", { class: "actions noprint", style: "justify-content:center" }, h("button", { onclick: () => print() }, "Print certificate"))));
}

function ScanView() {
  const out = h("div"), err = Err(), input = h("input", { id: "code", required: true, autocomplete: "off", placeholder: "TO000012-…" });
  const f = h("form", { class: "sheet", onsubmit: guard(err, async () => {
    const r = await api("/scan/" + encodeURIComponent(input.value.trim()));
    out.replaceChildren(r.valid ? h("section", { class: "sheet" },
      h("div", { class: "verdict" }, Plate(r.vehicle.plate), h("div", { class: "stamp" + (r.current ? "" : " bad") }, r.current ? "Matches owner" : "Out of date")),
      h("p", {}, r.message + "."),
      h("dl", { class: "facts" }, h("dt", {}, "Vehicle"), h("dd", {}, `${r.vehicle.year} ${r.vehicle.make} ${r.vehicle.model}`),
        h("dt", {}, "Owner of record"), h("dd", {}, `${r.owner_of_record.name} (${r.owner_of_record.national_id})`),
        h("dt", {}, "Certificate holder"), h("dd", {}, r.certificate_holder.name), h("dt", {}, "Issued"), h("dd", {}, r.issued_on)),
      Alerts(r.alerts)) : h("section", { class: "sheet" }, h("div", { class: "stamp bad" }, "Not recognised"), h("p", {}, r.message)));
    input.select();
  }) }, h("label", { for: "code" }, "Barcode text (type it, or scan with a handheld reader)"), input, err, h("div", { class: "actions" }, h("button", {}, "Check barcode")));
  return h("div", {}, h("h1", {}, "Scan a certificate"), f, out);
}

/* ---------- router ---------- */
const NAV = {
  owner: [["check", "Check vehicle"], ["transfers", "My transfers"]],
  buyer: [["check", "Check vehicle"], ["transfers", "My transfers"]],
  officer: [["check", "Check vehicle"], ["scan", "Scan certificate"]],
  admin: [["check", "Check vehicle"], ["queue", "Approval queue"], ["scan", "Scan certificate"], ["reports", "Reports"], ["audit", "Audit log"]],
};

async function route() {
  const nav = document.getElementById("nav"), who = document.getElementById("who");
  if (!state.user) { nav.replaceChildren(); who.replaceChildren(); app.replaceChildren(AuthView()); return; }
  const [page, arg] = (location.hash.slice(1) || "check").split("/");
  nav.replaceChildren(...NAV[state.user.role].map(([k, label]) => h("a", { href: "#" + k, "aria-current": k === page ? "page" : null }, label)));
  who.replaceChildren(h("span", {}, `${state.user.full_name} (${state.user.role})`), h("button", { class: "alt", style: "color:#fff;border-color:#8FA2B4;padding:.3rem .8rem", onclick: signOut }, "Sign out"));
  app.replaceChildren(h("p", { class: "muted" }, "Loading…"));
  try {
    const views = { check: () => CheckView(), transfers: TransfersView, new: () => NewTransferView(arg && decodeURIComponent(arg)),
      transfer: () => TransferView(arg), queue: QueueView, reports: ReportsView, audit: AuditView, cert: () => CertView(arg), scan: ScanView };
    app.replaceChildren(await (views[page] || views.check)());
  } catch (e) { app.replaceChildren(h("p", { class: "err", role: "alert" }, e.message)); }
  app.focus({ preventScroll: true });
}
addEventListener("hashchange", route);
route();
