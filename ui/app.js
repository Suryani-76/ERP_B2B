const PERSONA = "b2b";
let currentBranchId = null;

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

async function loadAll() {
  if (!MilkAPI.getToken(PERSONA)) return;
  const dash = await MilkAPI.request("/api/b2b/dashboard", { persona: PERSONA });
  if (dash.onboarded) {
    currentBranchId = dash.branches[0]?.id || null;
    document.getElementById("bizSummary").innerHTML = `
      <div><b>${dash.business.legal_name}</b> (KYC: <span class="text-emerald-700 font-semibold">${dash.business.kyc_status}</span>)</div>
      <div>GST/Tax ID: ${dash.business.tax_id} • Branch: ${dash.branches[0]?.branch_name || "N/A"}</div>
      <div class="mt-1">Credit Limit: <b>₹${dash.credit.credit_limit}</b> • Used: ₹${dash.credit.used_credit} • Available: <b>₹${dash.credit.available_credit}</b></div>
    `;
  }

  const catalog = await MilkAPI.request("/api/b2b/catalog", { persona: PERSONA });
  document.getElementById("b2bCatalog").innerHTML = catalog
    .map(
      (p) => `
      <div class="border rounded p-2.5">
        <div class="font-semibold">${p.name} (${p.category})</div>
        ${p.variants
          .map(
            (v) => `<div class="flex justify-between border-t mt-1 pt-1">
              <span>[ID ${v.id}] ${v.sku} • ${v.pack_size} (Case ×${v.case_multiple})</span>
              <span>Contract Price: <b>₹${v.contract_price}</b></span>
            </div>`
          )
          .join("")}
      </div>`
    )
    .join("");

  const orders = await MilkAPI.request("/api/b2b/orders", { persona: PERSONA });
  document.getElementById("b2bOrders").innerHTML = orders.length
    ? orders
        .map(
          (o) => `<div class="border rounded p-2 flex justify-between">
            <span><b>${o.order_number}</b> (PO: ${o.po_number}) [${o.status}] • OTP: ${o.delivery_otp}</span>
            <b>₹${o.total_amount}</b>
          </div>`
        )
        .join("")
    : "No B2B orders yet.";

  const fin = await MilkAPI.request("/api/b2b/invoices-ledger", { persona: PERSONA });
  document.getElementById("b2bLedger").innerHTML = fin.invoices.length
    ? fin.invoices
        .map(
          (i) => `<div class="border rounded p-2 flex justify-between">
            <span>${i.invoice_number} (Due: ${i.due_date || "-"}) [${i.status}]</span>
            <b>₹${i.total_amount}</b>
          </div>`
        )
        .join("")
    : "No invoices yet.";
}

async function placeBulkOrder() {
  try {
    if (!currentBranchId) throw new Error("No branch available");
    const res = await MilkAPI.request("/api/b2b/orders", {
      method: "POST",
      persona: PERSONA,
      body: {
        branch_id: currentBranchId,
        po_number: document.getElementById("poNumber").value,
        payment_method: document.getElementById("payMethod").value,
        items: [
          {
            variant_id: Number(document.getElementById("variantId").value),
            quantity: Number(document.getElementById("qty").value),
          },
        ],
      },
    });
    document.getElementById("orderMsg").textContent = `PO Order ${res.order_number} confirmed! Total ₹${res.total_amount}`;
    await loadAll();
  } catch (e) {
    document.getElementById("orderMsg").textContent = e.message;
  }
}

updateBadge();
loadAll();
