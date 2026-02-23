const state = {
  lastCheckoutRequestID: "",
  paymentMethod: "mpesa",
  walletAddress: "",
};

function truncateAddress(value, left = 8, right = 6) {
  if (!value || value.length <= left + right) return value || "-";
  return `${value.slice(0, left)}...${value.slice(-right)}`;
}

function log(message, payload = null) {
  if (payload) {
    console.log(message, payload);
    return;
  }
  console.log(message);
}

function setPaymentMessage(message, type = "info") {
  const el = document.getElementById("paymentMessage");
  if (!el) {
    if (message) console.error(message);
    return;
  }
  if (!message) {
    el.textContent = "";
    el.className = "meta hidden";
    return;
  }
  el.textContent = message;
  el.className = `meta ${type === "error" ? "error" : type === "success" ? "success" : ""}`.trim();
}

function statusBadge(status) {
  const normalized = (status || "pending").toLowerCase();
  if (normalized === "success") return '<span class="status success">SUCCESS</span>';
  if (normalized === "failed") return '<span class="status failed">FAILED</span>';
  return '<span class="status pending">PENDING</span>';
}

async function fetchJson(url, options = {}) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok || data.success === false) {
    const error = data.error || `Request failed (${response.status})`;
    throw new Error(error);
  }
  return data;
}

async function loadSnapshot() {
  const [club, loans] = await Promise.all([
    fetchJson("/api/club-info"),
    fetchJson("/api/open-loans"),
  ]);

  document.getElementById("totalMembers").textContent = club.totalMembers ?? "-";
  document.getElementById("creatorAddress").textContent = truncateAddress(club.creatorAddress);
  document.getElementById("openLoans").textContent = Array.isArray(loans.data) ? loans.data.length : 0;
}

async function loadTransactions() {
  const tx = await fetchJson("/api/mpesa/transactions?limit=20");
  const body = document.getElementById("txTableBody");

  if (!tx.data || tx.data.length === 0) {
    body.innerHTML = '<tr><td colspan="5">No transactions yet.</td></tr>';
    return;
  }

  body.innerHTML = tx.data
    .map((row) => {
      const time = row.createdAt ? new Date(row.createdAt).toLocaleString() : "-";
      return `<tr>
        <td>${time}</td>
        <td>${row.phoneNumber || "-"}</td>
        <td>${row.amount || "-"}</td>
        <td>${statusBadge(row.status)}</td>
        <td title="${row.checkoutRequestID || ""}">${truncateAddress(row.checkoutRequestID || "-")}</td>
      </tr>`;
    })
    .join("");
}

async function submitStkPush(event) {
  event.preventDefault();
  if (state.paymentMethod === "metamask") {
    await submitMetamaskPayment();
    return;
  }
  await submitMpesaPayment();
}

function parseEthToWei(value) {
  const raw = String(value ?? "").trim();
  if (!/^\d+(\.\d+)?$/.test(raw)) {
    throw new Error("Enter a valid ETH amount.");
  }
  const [wholePart, fractionPart = ""] = raw.split(".");
  if (fractionPart.length > 18) {
    throw new Error("ETH amount supports up to 18 decimal places.");
  }
  const wholeWei = BigInt(wholePart) * 10n ** 18n;
  const fractionWei = BigInt((fractionPart + "0".repeat(18)).slice(0, 18));
  const wei = wholeWei + fractionWei;
  if (wei <= 0n) {
    throw new Error("Amount must be above 0.");
  }
  return wei;
}

function toHex(value) {
  return `0x${value.toString(16)}`;
}

function getMetaMaskProvider() {
  if (!window.ethereum) return null;
  const providers = window.ethereum.providers;
  if (Array.isArray(providers) && providers.length > 0) {
    return providers.find((provider) => provider?.isMetaMask) || null;
  }
  return window.ethereum.isMetaMask ? window.ethereum : null;
}

async function connectMetaMask() {
  setPaymentMessage("");
  const isLocalhost = ["localhost", "127.0.0.1"].includes(window.location.hostname);
  if (!window.isSecureContext && !isLocalhost) {
    throw new Error(
      "MetaMask requires HTTPS on non-localhost URLs. Open this app on https://... or use http://127.0.0.1:5000."
    );
  }

  const provider = getMetaMaskProvider();
  if (!provider) {
    if (window.ethereum) {
      throw new Error("Ethereum wallet found, but MetaMask is not the active provider in this browser.");
    }
    throw new Error("MetaMask is not available in this browser.");
  }

  const accounts = await provider.request({ method: "eth_requestAccounts" });
  const from = accounts?.[0];
  if (!from) {
    throw new Error("No wallet account selected in MetaMask.");
  }
  state.walletAddress = from;
  return { provider, from };
}

async function submitMetamaskPayment() {
  const amount = document.getElementById("amount").value.trim();
  try {
    const { provider, from } = await connectMetaMask();

    const contract = await fetchJson("/api/contract-info");
    const contractAddress = contract.address;
    if (!contractAddress || contractAddress === "YOUR_DEPLOYED_CONTRACT_ADDRESS") {
      throw new Error("Contract address is not configured on the backend.");
    }

    const valueWei = parseEthToWei(amount);
    const txHash = await provider.request({
      method: "eth_sendTransaction",
      params: [
        {
          from,
          to: contractAddress,
          value: toHex(valueWei),
          data: "0xd0e30db0", // deposit()
        },
      ],
    });
    log(`MetaMask payment submitted. Tx hash: ${txHash}`);
    setPaymentMessage(`MetaMask payment submitted. Tx hash: ${txHash}`, "success");
  } catch (error) {
    log(`MetaMask payment failed: ${error.message}`);
    setPaymentMessage(`MetaMask payment failed: ${error.message}`, "error");
  }
}

async function onConnectWalletClick() {
  try {
    const { from } = await connectMetaMask();
    setPaymentMessage(`MetaMask connected: ${truncateAddress(from, 10, 6)}`, "success");
  } catch (error) {
    setPaymentMessage(`MetaMask connect failed: ${error.message}`, "error");
  }
}

async function submitMpesaPayment() {
  const payload = {
    phoneNumber: document.getElementById("phoneNumber").value.trim(),
    amount: document.getElementById("amount").value,
    accountReference: document.getElementById("accountReference").value.trim() || "Chama Deposit",
    transactionDesc: document.getElementById("transactionDesc").value.trim() || "Monthly contribution",
  };

  try {
    setPaymentMessage("");
    const result = await fetchJson("/api/mpesa/stk-push", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const checkoutRequestID = result.data?.CheckoutRequestID;
    if (checkoutRequestID) {
      state.lastCheckoutRequestID = checkoutRequestID;
      document.getElementById("checkoutRequestID").value = checkoutRequestID;
    }
    log("STK push sent.", result.data);
    setPaymentMessage("STK push request sent successfully.", "success");
    await loadTransactions();
  } catch (error) {
    log(`STK push failed: ${error.message}`);
    setPaymentMessage(`STK push failed: ${error.message}`, "error");
  }
}

function updatePaymentUI() {
  const amountLabelText = document.getElementById("amountLabelText");
  const phoneField = document.getElementById("phoneField");
  const accountReferenceField = document.getElementById("accountReferenceField");
  const transactionDescField = document.getElementById("transactionDescField");
  const stkQueryPanel = document.getElementById("stkQueryPanel");
  const metamaskHint = document.getElementById("metamaskHint");
  const connectWalletBtn = document.getElementById("connectWalletBtn");
  const submitPaymentBtn = document.getElementById("submitPaymentBtn");
  const phoneNumberInput = document.getElementById("phoneNumber");
  const amountInput = document.getElementById("amount");
  if (
    !amountLabelText ||
    !phoneField ||
    !accountReferenceField ||
    !transactionDescField ||
    !stkQueryPanel ||
    !metamaskHint ||
    !connectWalletBtn ||
    !submitPaymentBtn ||
    !phoneNumberInput ||
    !amountInput
  ) {
    setPaymentMessage("UI setup error: one or more payment elements are missing. Hard refresh the page.", "error");
    return;
  }

  const isMpesa = state.paymentMethod === "mpesa";
  amountLabelText.textContent = isMpesa ? "Amount (KES)" : "Amount (ETH)";
  phoneField.classList.toggle("hidden", !isMpesa);
  accountReferenceField.classList.toggle("hidden", !isMpesa);
  transactionDescField.classList.toggle("hidden", !isMpesa);
  stkQueryPanel.classList.toggle("hidden", !isMpesa);
  metamaskHint.classList.toggle("hidden", isMpesa);
  connectWalletBtn.classList.toggle("hidden", isMpesa);
  submitPaymentBtn.textContent = isMpesa ? "Send STK Push" : "Pay with MetaMask";
  phoneNumberInput.required = isMpesa;
  amountInput.min = isMpesa ? "1" : "0.000000000000000001";
  amountInput.step = isMpesa ? "1" : "0.0001";
  setPaymentMessage("");
}

function setupPaymentMethodSelector() {
  const radios = document.querySelectorAll('input[name="paymentMethod"]');
  radios.forEach((radio) => {
    radio.addEventListener("change", (event) => {
      state.paymentMethod = event.target.value;
      updatePaymentUI();
    });
  });
  updatePaymentUI();
}

async function queryStkStatus() {
  const checkoutRequestID = document.getElementById("checkoutRequestID").value.trim();
  if (!checkoutRequestID) {
    log("Provide a CheckoutRequestID before querying status.");
    return;
  }

  try {
    const result = await fetchJson("/api/mpesa/stk-query", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ checkoutRequestID }),
    });
    log("STK status result:", result.data);
    await loadTransactions();
  } catch (error) {
    log(`Status query failed: ${error.message}`);
  }
}

function setupSocket() {
  if (typeof io !== "function") return;
  const socket = io();
  socket.on("connect", () => log("Realtime channel connected."));
  socket.on("new_notification", async (message) => {
    log("Notification:", message);
    await loadTransactions();
  });
}

async function init() {
  const stkForm = document.getElementById("stkForm");
  const queryStatusBtn = document.getElementById("queryStatusBtn");
  const connectWalletBtn = document.getElementById("connectWalletBtn");
  const refreshDataBtn = document.getElementById("refreshDataBtn");
  const refreshTxBtn = document.getElementById("refreshTxBtn");

  if (!stkForm || !queryStatusBtn || !refreshDataBtn || !refreshTxBtn) {
    setPaymentMessage("UI setup error: required elements not found. Hard refresh the page.", "error");
    return;
  }

  stkForm.addEventListener("submit", submitStkPush);
  queryStatusBtn.addEventListener("click", queryStkStatus);
  if (connectWalletBtn) {
    connectWalletBtn.addEventListener("click", onConnectWalletClick);
  }
  setupPaymentMethodSelector();
  refreshDataBtn.addEventListener("click", async () => {
    await loadSnapshot();
    log("Contract snapshot refreshed.");
  });
  refreshTxBtn.addEventListener("click", async () => {
    await loadTransactions();
    log("Transactions refreshed.");
  });

  setupSocket();

  try {
    await Promise.all([loadSnapshot(), loadTransactions()]);
    log("Dashboard ready.");
  } catch (error) {
    log(`Init error: ${error.message}`);
    setPaymentMessage(`Init error: ${error.message}`, "error");
  }
}

init();
