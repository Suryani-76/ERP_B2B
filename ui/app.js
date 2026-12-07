const PERSONA = "b2b";
let currentBranch = null;
let bulkCart = []; // [{ variant_id, sku, name, case_multiple, contract_price, quantity }]

function updateBadge() {
  const u = MilkAPI.getUser(PERSONA);
  document.getElementById("userBadge").textContent = u ? `${u.full_name} (${u.mobile})` : "Not signed in";
}

async function requestOtp() {
  const mobile = document.getElementById("mobile").value;
  const res = await MilkAPI.request("/api/b2b/auth/request-otp", { method: "POST", body: { mobile } });
  document.getElementById("authMsg").textContent = `Demo OTP: ${res.demo_otp}`;
}

async function verifyOtp() {
  try {
    const mobile = document.getElementById("mobile").value;
    const otp = document.getElementById("otp").value;
    const res = await MilkAPI.request("/api/b2b/auth/verify-otp", { method: "POST", body: { mobile, otp } });
    MilkAPI.setToken(PERSONA, res.access_token, res.user);
    updateBadge();
    await loadAll();
  } catch (e) {
    document.getElementById("authMsg").textContent = e.message;
  }
}

function addCaseToBulkCart(v) {
  const existing = bulkCart.find((i) => i.variant_id === v.id);
  if (existing) {
    existing.quantity += v.case_multiple;
  } else {
    bulkCart.push({
      variant_id: v.id,
      sku: v.sku,
      name: `${v.sku} (${v.pack_size})`,
      case_multiple: v.case_multiple,
      contract_price: v.contract_price,
      quantity: v.case_multiple,
    });
  }
  renderBulkCart();
}

function adjustBulkQty(variantId, delta) {
  const item = bulkCart.find((i) => i.variant_id === variantId);
  if (!item) return;
  item.quantity += delta;
  if (item.quantity <= 0) {
    bulkCart = bulkCart.filter((i) => i.variant_id !== variantId);
  }
  renderBulkCart();
}

function renderBulkCart() {
  const el = document.getElementById("bulkCartItems");
  if (!bulkCart.length) {
    el.textContent = "No SKUs added yet.";
    return;
  }
  const est = bulkCart.reduce((s, i) => s + i.contract_price * i.quantity, 0);
  el.innerHTML =
    bulkCart
      .map(
        (i) => `<div class="flex justify-between items-center border-b py-1">
          <span>${i.name} × <b>${i.quantity}</b></span>
          <div class="flex items-center gap-1">
            <span>₹${(i.contract_price * i.quantity).toFixed(2)}</span>
            <button onclick="adjustBulkQty(${i.variant_id}, -${i.case_multiple})" class="px-1.5 bg-slate-200 rounded">-</button>
            <button onclick="adjustBulkQty(${i.variant_id}, ${i.case_multiple})" class="px-1.5 bg-slate-200 rounded">+</button>
          </div>
        </div>`
      )
      .join("") + `<div class="pt-1 font-semibold flex justify-between"><span>Est. Subtotal:</span><span>₹${est.toFixed(2)}</span></div>`;
}

async function loadAll() {
  if (!MilkAPI.getToken(PERSONA)) return;
  const dash = await MilkAPI.request("/api/b2b/dashboard", { persona: PERSONA });
  if (dash.onboarded) {
    currentBranch = dash.branches[0] || null;
    const pct = dash.credit.credit_limit > 0
      ? Math.min(100, Math.round((dash.credit.used_credit / dash.credit.credit_limit) * 100))
      : 0;
    document.getElementById("bizSummary").innerHTML = `
      <div><b>${dash.business.legal_name}</b> (KYC: <span class="text-emerald-700 font-semibold">${dash.business.kyc_status.toUpperCase()}</span>)</div>
      <div>GST/Tax ID: ${dash.business.tax_id} • Branch: ${currentBranch?.branch_name || "N/A"} (${currentBranch?.pin_code || "-"})</div>
      <div class="mt-2 flex justify-between text-[11px]">
        <span>Credit Used: ₹${dash.credit.used_credit} / ₹${dash.credit.credit_limit} (${dash.credit.credit_days}d terms)</span>
        <b class="text-emerald-700">Avail: ₹${dash.credit.available_credit}</b>
      </div>
      <div class="w-full bg-slate-200 h-2 rounded mt-1 overflow-hidden">
        <div class="bg-indigo-600 h-2" style="width:${pct}%"></div>
      </div>
    `;
  }

  const catalog = await MilkAPI.request("/api/b2b/catalog", { persona: PERSONA });
  document.getElementById("b2bCatalog").innerHTML = catalog
    .map(
      (p) => `
      <div class="border rounded-lg p-3">
        <div class="font-semibold text-slate-800">${p.name} <span class="text-slate-400">(${p.category})</span></div>
        ${p.variants
          .map(
            (v) => `<div class="flex justify-between items-center border-t mt-1.5 pt-1.5">
              <div>
                <div><b>${v.sku}</b> • ${v.pack_size} (×${v.case_multiple})</div>
                <div class="text-indigo-700 font-semibold">₹${v.contract_price} <span class="line-through text-slate-400 font-normal">₹${v.mrp}</span></div>
              </div>
              <button onclick='addCaseToBulkCart(${JSON.stringify(v)})' class="bg-indigo-600 text-white px-2 py-1 rounded hover:bg-indigo-700">+ Case</button>
            </div>`
          )
          .join("")}
      </div>`
    )
    .join("");

  const [approvals, templates, orders] = await Promise.all([
    MilkAPI.request("/api/b2b/approvals", { persona: PERSONA }),
    MilkAPI.request("/api/b2b/templates", { persona: PERSONA }),
    MilkAPI.request("/api/b2b/orders", { persona: PERSONA }),
  ]);

  document.getElementById("b2bApprovals").innerHTML = approvals.length
    ? approvals
        .map(
          (a) => `<div class="border rounded p-2.5 space-y-1">
            <div class="flex justify-between">
              <b>${a.order_number} (PO: ${a.po_number}) — ₹${a.total_amount}</b>
              <span class="px-2 py-0.5 rounded ${a.status === "pending" ? "bg-amber-100 text-amber-800" : a.status === "approved" ? "bg-emerald-100 text-emerald-700" : "bg-rose-100 text-rose-700"}">${a.status}</span>
            </div>
            <div class="text-slate-500">${a.threshold_reason}</div>
            ${a.status === "pending" ? `<div class="flex gap-2 pt-1">
              <button onclick="decideApproval(${a.approval_id}, 'approve')" class="bg-emerald-600 text-white px-2.5 py-1 rounded">Approve</button>
              <button onclick="decideApproval(${a.approval_id}, 'reject')" class="bg-rose-600 text-white px-2.5 py-1 rounded">Reject</button>
            </div>` : ""}
          </div>`
        )
        .join("")
    : "No approval requests yet.";

  document.getElementById("b2bTemplates").innerHTML = templates.length
    ? templates
        .map(
          (t) => `<div class="border rounded p-2.5 flex justify-between items-center">
            <div>
              <div class="font-semibold">${t.name}</div>
              <div class="text-slate-500">${t.weekdays} • ${t.delivery_slot} • ${t.items.length} SKU(s)</div>
            </div>
            <button onclick="triggerTemplate(${t.id})" class="bg-indigo-600 text-white px-2.5 py-1 rounded">Order Now</button>
          </div>`
        )
        .join("")
    : "No recurring templates saved yet.";

  document.getElementById("b2bOrders").innerHTML = orders.length
    ? orders
        .map(
          (o) => `<div class="border rounded p-2 flex justify-between items-center">
            <div>
              <div><b>${o.order_number}</b> (PO: ${o.po_number})</div>
              <div class="text-slate-500">Status: <b>${o.status}</b> • Approval: ${o.approval_status} • OTP: ${o.delivery_otp}</div>
            </div>
            <b>₹${o.total_amount}</b>
          </div>`
        )
        .join("")
    : "No B2B orders yet.";

  await loadLedger();
}

async function loadLedger() {
  if (!MilkAPI.getToken(PERSONA)) return;
  const st = document.getElementById("invFilter")?.value || "";
  const fin = await MilkAPI.request(`/api/b2b/invoices-ledger${st ? `?status=${st}` : ""}`, { persona: PERSONA });
  document.getElementById("b2bLedger").innerHTML = fin.invoices.length
    ? fin.invoices
        .map(
          (i) => `<div class="border rounded p-2 flex justify-between">
            <span>${i.invoice_number} (Due: ${i.due_date || "-"}) [${i.status}]</span>
            <b>₹${i.total_amount}</b>
          </div>`
        )
        .join("")
    : "No invoices matching filter.";
}

async function validateBulkCart() {
  const box = document.getElementById("b2bValidationBox");
  box.classList.remove("hidden");
  try {
    if (!currentBranch) throw new Error("No branch available");
    if (!bulkCart.length) throw new Error("Add at least one SKU to the bulk cart");
    const res = await MilkAPI.request("/edge/checkout/validate", {
      method: "POST",
      persona: PERSONA,
      body: {
        channel: "b2b",
        pin_code: currentBranch.pin_code,
        delivery_slot: "06:00-08:00",
        payment_method: document.getElementById("payMethod").value,
        items: bulkCart.map((i) => ({ variant_id: i.variant_id, quantity: i.quantity })),
      },
    });
    box.innerHTML = `
      <div class="text-emerald-700 font-semibold">Edge Validation Passed (${res.hub_name})</div>
      <div>Subtotal ₹${res.subtotal} + Tax ₹${res.tax_amount} = <b>₹${res.total_amount}</b></div>
      <div class="text-[11px] text-slate-600">${res.payment_check}</div>
    `;
  } catch (e) {
    box.innerHTML = `<span class="text-rose-600 font-medium">${e.message}</span>`;
  }
}

async function placeBulkOrder() {
  try {
    if (!currentBranch) throw new Error("No branch available");
    if (!bulkCart.length) throw new Error("Add at least one SKU to the bulk cart");
    const res = await MilkAPI.request("/api/b2b/orders", {
      method: "POST",
      persona: PERSONA,
      idempotencyKey: MilkAPI.newIdempotencyKey("b2b-po"),
      body: {
        branch_id: currentBranch.id,
        po_number: document.getElementById("poNumber").value,
        payment_method: document.getElementById("payMethod").value,
        require_approval: document.getElementById("reqApproval").checked,
        items: bulkCart.map((i) => ({ variant_id: i.variant_id, quantity: i.quantity })),
      },
    });
    document.getElementById("orderMsg").textContent =
      `PO ${res.order_number} (${res.status} / ${res.approval_status}) — Total ₹${res.total_amount}`;
    bulkCart = [];
    renderBulkCart();
    await loadAll();
  } catch (e) {
    document.getElementById("orderMsg").textContent = e.message;
  }
}

async function decideApproval(approvalId, decision) {
  try {
    await MilkAPI.request(`/api/b2b/approvals/${approvalId}/decision`, {
      method: "POST",
      persona: PERSONA,
      body: { decision, notes: `Reviewed in B2B portal (${decision})` },
    });
    await loadAll();
  } catch (e) {
    alert(e.message);
  }
}

async function saveAsTemplate() {
  try {
    if (!currentBranch) throw new Error("No branch available");
    if (!bulkCart.length) throw new Error("Add at least one SKU to save as template");
    await MilkAPI.request("/api/b2b/templates", {
      method: "POST",
      persona: PERSONA,
      body: {
        branch_id: currentBranch.id,
        name: `Weekly Restock (${bulkCart.length} SKUs)`,
        weekdays: "Mon,Thu",
        delivery_slot: "06:00-08:00",
        payment_method: document.getElementById("payMethod").value,
        items: bulkCart.map((i) => ({ variant_id: i.variant_id, quantity: i.quantity })),
      },
    });
    await loadAll();
  } catch (e) {
    alert(e.message);
  }
}

async function triggerTemplate(templateId) {
  try {
    const res = await MilkAPI.request(`/api/b2b/templates/${templateId}/order`, {
      method: "POST",
      persona: PERSONA,
      body: {},
    });
    document.getElementById("orderMsg").textContent = `Template Order ${res.order_number} created (${res.status})!`;
    await loadAll();
  } catch (e) {
    alert(e.message);
  }
}

updateBadge();
if (MilkAPI.getToken(PERSONA)) {
  loadAll();
}
