document.addEventListener("DOMContentLoaded", () => {
  const MODERN_INDEX_MULTIPLIER = 1.25;
  const SESSION_IDS_KEY = "farelens_session_search_ids";

  // ---- State ----
  let authToken = localStorage.getItem("farelens_token") || null;
  let currentUser = null;
  let catalogData = { airports: [], airlines: [] };
  let carrierCodeMap = {
    IndiGo: "6E",
    "Air India": "AI",
    Vistara: "UK",
    SpiceJet: "SG",
    "Air Asia": "I5",
    GoAir: "G8",
    "Jet Airways": "9W",
    "Multiple carriers": "MC",
    "Jet Airways Business": "9W",
    "Vistara Premium economy": "UK",
    "Multiple carriers Premium economy": "MC",
    Trujet: "2T",
  };
  let lastPrediction = null;
  let lastPayload = null;
  let computedArrivalTime = "";
  let editContext = null;
  let lastFocusedEl = null;
  let activeSearchSeq = 0;

  function getSessionSearchIds() {
    try {
      const raw = localStorage.getItem(SESSION_IDS_KEY);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed.map(Number) : [];
    } catch {
      return [];
    }
  }

  function addSessionSearchId(id) {
    if (!id) return;
    const ids = getSessionSearchIds();
    if (!ids.includes(Number(id))) {
      ids.unshift(Number(id));
      localStorage.setItem(SESSION_IDS_KEY, JSON.stringify(ids.slice(0, 40)));
    }
  }

  function removeSessionSearchId(id) {
    const numId = Number(id);
    const ids = getSessionSearchIds().filter((x) => x !== numId);
    localStorage.setItem(SESSION_IDS_KEY, JSON.stringify(ids));
  }

  // ---- Helpers ----
  async function safeFetchJson(url, options = {}) {
    const resp = await fetch(url, options);
    const contentType = resp.headers.get("content-type") || "";
    const data = contentType.includes("application/json")
      ? await resp.json().catch(() => ({}))
      : { detail: await resp.text().catch(() => `HTTP ${resp.status}`) };
    if (!resp.ok) {
      let msg = `Request failed (${resp.status})`;
      if (data && data.detail) {
        if (Array.isArray(data.detail)) {
          msg = data.detail
            .map((d) => String(d?.msg || d).replace(/^Value error,\s*/i, ""))
            .join("; ");
        } else {
          msg = String(data.detail);
        }
      }
      throw new Error(msg);
    }
    return data;
  }

  function escapeHtml(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function authHeaders(extra = {}) {
    const h = { ...extra };
    if (authToken) h["Authorization"] = `Bearer ${authToken}`;
    return h;
  }

  function showToast(message, type = "info") {
    const container = document.getElementById("toast-container");
    if (!container) return;
    const toast = document.createElement("div");
    toast.className = `toast ${type}`;
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = "0";
      toast.style.transform = "translateY(6px)";
      setTimeout(() => toast.remove(), 200);
    }, 3200);
  }

  function formatDisplayDate(isoDate) {
    if (!isoDate) return "--";
    try {
      const dt = new Date(`${isoDate}T00:00:00`);
      return dt.toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" });
    } catch {
      return isoDate;
    }
  }

  // ---- DOM Elements ----
  const sourceSelect = document.getElementById("source");
  const destinationSelect = document.getElementById("destination");
  const btnSwapCities = document.getElementById("btn-swap-cities");
  const airlineSelect = document.getElementById("airline");
  const totalStopsSelect = document.getElementById("total_stops");
  const additionalInfoSelect = document.getElementById("additional_info");
  const journeyDateInput = document.getElementById("journey_date");
  const fareForm = document.getElementById("fare-form");
  const btnSubmit = document.getElementById("btn-submit");

  const WINDOW_SLOTS = [
    { depTime: "06:00", label: "Early Morning", range: "5 AM – 8 AM", startHr: 5, endHr: 8 },
    { depTime: "08:30", label: "Morning", range: "8 AM – 12 PM", startHr: 8, endHr: 12 },
    { depTime: "13:15", label: "Afternoon", range: "12 PM – 4 PM", startHr: 12, endHr: 16 },
    { depTime: "18:45", label: "Evening", range: "4 PM – 9 PM", startHr: 16, endHr: 21 },
    { depTime: "02:00", label: "Night", range: "9 PM – 5 AM", startHr: 21, endHr: 29 },
  ];
  let selectedSlot = WINDOW_SLOTS[1];
  let selectedDepTime = selectedSlot.depTime;
  let selectedWindowLabel = selectedSlot.label;
  let selectedWindowRange = selectedSlot.range;

  function fmtCompact12h(totalMins) {
    const m = ((totalMins % 1440) + 1440) % 1440;
    const h24 = Math.floor(m / 60);
    const mm = m % 60;
    const suffix = h24 >= 12 ? "PM" : "AM";
    const h12 = h24 % 12 === 0 ? 12 : h24 % 12;
    return mm === 0 ? `${h12} ${suffix}` : `${h12}:${pad(mm)} ${suffix}`;
  }

  function parseDurationMins(durStr) {
    const hMatch = String(durStr || "").match(/(\d+)\s*h/i);
    const mMatch = String(durStr || "").match(/(\d+)\s*m/i);
    return (hMatch ? parseInt(hMatch[1], 10) * 60 : 0) + (mMatch ? parseInt(mMatch[1], 10) : 0);
  }

  const landingShowcase = document.getElementById("landing-showcase");
  const skeletonView = document.getElementById("search-skeleton");
  const resultsWorkspace = document.getElementById("search-results-workspace");

  const userChip = document.getElementById("header-user-chip");
  const btnOpenAuth = document.getElementById("btn-open-auth");
  const btnOpenRegister = document.getElementById("btn-open-register");
  const btnSignOut = document.getElementById("btn-sign-out");
  const authModal = document.getElementById("auth-modal");
  const registerModal = document.getElementById("register-modal");
  const editModal = document.getElementById("edit-modal");

  // ---- Aviation Domain Data ----
  const airportCodes = {
    Banglore: "BLR",
    Delhi: "DEL",
    "New Delhi": "DEL",
    Kolkata: "CCU",
    Chennai: "MAA",
    Mumbai: "BOM",
    Cochin: "COK",
    Hyderabad: "HYD",
  };

  const codeToCity = {
    BLR: "Banglore",
    DEL: "Delhi",
    CCU: "Kolkata",
    MAA: "Chennai",
    BOM: "Mumbai",
    COK: "Cochin",
    HYD: "Hyderabad",
  };

  const corridorAirborneMins = {
    Delhi_Cochin: 195, Cochin_Delhi: 195,
    Delhi_Banglore: 165, Banglore_Delhi: 165,
    Delhi_Kolkata: 135, Kolkata_Delhi: 135,
    Delhi_Hyderabad: 135, Hyderabad_Delhi: 135,
    Delhi_Mumbai: 130, Mumbai_Delhi: 130,
    Mumbai_Hyderabad: 85, Hyderabad_Mumbai: 85,
    Mumbai_Banglore: 100, Banglore_Mumbai: 100,
    Mumbai_Cochin: 115, Cochin_Mumbai: 115,
    Mumbai_Kolkata: 155, Kolkata_Mumbai: 155,
    Mumbai_Chennai: 115, Chennai_Mumbai: 115,
    Kolkata_Banglore: 155, Banglore_Kolkata: 155,
    Kolkata_Hyderabad: 135, Hyderabad_Kolkata: 135,
    Kolkata_Cochin: 195, Cochin_Kolkata: 195,
    Chennai_Kolkata: 140, Kolkata_Chennai: 140,
    Chennai_Banglore: 60, Banglore_Chennai: 60,
    Chennai_Hyderabad: 75, Hyderabad_Chennai: 75,
    Chennai_Delhi: 165, Delhi_Chennai: 165,
    Chennai_Cochin: 75, Cochin_Chennai: 75,
    Banglore_Cochin: 70, Cochin_Banglore: 70,
    Banglore_Hyderabad: 75, Hyderabad_Banglore: 75,
    Cochin_Hyderabad: 105, Hyderabad_Cochin: 105,
  };

  const pad = (n) => String(n).padStart(2, "0");
  function getTodayIsoLocal(offsetDays = 0) {
    const d = new Date();
    d.setDate(d.getDate() + offsetDays);
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  }
  journeyDateInput.min = getTodayIsoLocal(0);

  const formControls = [
    sourceSelect,
    destinationSelect,
    journeyDateInput,
    totalStopsSelect,
    airlineSelect,
    additionalInfoSelect,
  ];

  function syncPlaceholderStyling() {
    formControls.forEach((el) => {
      if (!el) return;
      el.classList.toggle("is-placeholder", !el.value);
      if (el.value) el.classList.remove("field-error");
    });
  }

  formControls.forEach((el) => {
    el?.addEventListener("change", syncPlaceholderStyling);
    el?.addEventListener("input", syncPlaceholderStyling);
  });

  // ---- Tabs ----
  const tabButtons = document.querySelectorAll(".tab-btn");
  const tabPanels = document.querySelectorAll(".tab-panel");

  function switchTab(tabId) {
    tabButtons.forEach((b) => b.classList.toggle("active", b.dataset.tab === tabId));
    tabPanels.forEach((p) => p.classList.toggle("active", p.id === tabId));
    window.scrollTo({ top: 0, behavior: "instant" });
    if (tabId === "tab-eda") loadEdaAnalytics();
    if (tabId === "tab-history") {
      loadAlerts();
      loadHistory();
      loadAdminUsers();
    }
  }
  tabButtons.forEach((btn) => btn.addEventListener("click", () => switchTab(btn.dataset.tab)));

  // ---- Modals ----
  function resetAuthForms() {
    document.getElementById("login-form")?.reset();
    document.getElementById("register-form")?.reset();
    ["login-email", "login-password", "reg-name", "reg-email", "reg-password", "reg-password-confirm"].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.value = "";
    });
    document.querySelectorAll(".btn-pw-toggle").forEach((btn) => {
      const target = document.getElementById(btn.dataset.pwTarget);
      if (target) target.type = "password";
      btn.innerHTML = EYE_OPEN_SVG;
      btn.setAttribute("aria-label", "Show password");
    });
    const loginErr = document.getElementById("login-error-msg");
    const regErr = document.getElementById("register-error-msg");
    if (loginErr) loginErr.textContent = "";
    if (regErr) regErr.textContent = "";
    refreshPwHints();
  }

  function openModal(modal) {
    if (!modal) return;
    lastFocusedEl = document.activeElement;
    modal.classList.add("open");
    modal.setAttribute("aria-hidden", "false");
    const firstInput = modal.querySelector("input, select, button");
    if (firstInput) firstInput.focus();
  }

  function closeModal(modal) {
    if (!modal) return;
    modal.classList.remove("open");
    modal.setAttribute("aria-hidden", "true");
    if (modal === authModal || modal === registerModal) resetAuthForms();
    if (lastFocusedEl && typeof lastFocusedEl.focus === "function") {
      lastFocusedEl.focus();
      lastFocusedEl = null;
    }
  }

  function openAuthScreen(mode) {
    const isReg = mode === "register";
    authModal?.classList.remove("open");
    authModal?.setAttribute("aria-hidden", "true");
    registerModal?.classList.remove("open");
    registerModal?.setAttribute("aria-hidden", "true");
    resetAuthForms();
    openModal(isReg ? registerModal : authModal);
  }

  btnOpenAuth?.addEventListener("click", () => openAuthScreen("signin"));
  btnOpenRegister?.addEventListener("click", () => openAuthScreen("register"));
  document.getElementById("btn-watchlist-tab-signin")?.addEventListener("click", () => openAuthScreen("signin"));
  document.getElementById("btn-close-auth")?.addEventListener("click", () => closeModal(authModal));
  document.getElementById("btn-close-register")?.addEventListener("click", () => closeModal(registerModal));
  document.getElementById("btn-close-edit")?.addEventListener("click", () => closeModal(editModal));
  [authModal, registerModal, editModal].forEach((m) => m?.addEventListener("click", (e) => { if (e.target === m) closeModal(m); }));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closeModal(authModal);
      closeModal(registerModal);
      closeModal(editModal);
    }
  });

  // ---- Password Visibility & Live Strength Hints ----
  const EYE_OPEN_SVG = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/></svg>`;
  const EYE_OFF_SVG = `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9.88 9.88a3 3 0 1 0 4.24 4.24"/><path d="M10.73 5.08A10.43 10.43 0 0 1 12 5c6.5 0 10 7 10 7a13.16 13.16 0 0 1-1.67 2.68"/><path d="M6.61 6.61A13.526 13.526 0 0 0 2 12s3.5 7 10 7a9.74 9.74 0 0 0 5.39-1.61"/><line x1="2" x2="22" y1="2" y2="22"/></svg>`;

  document.getElementById("btn-switch-to-register")?.addEventListener("click", () => openAuthScreen("register"));
  document.getElementById("btn-switch-to-signin")?.addEventListener("click", () => openAuthScreen("signin"));

  document.querySelectorAll(".btn-pw-toggle").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = document.getElementById(btn.dataset.pwTarget);
      if (!target) return;
      const showing = target.type === "text";
      target.type = showing ? "password" : "text";
      btn.innerHTML = showing ? EYE_OPEN_SVG : EYE_OFF_SVG;
      btn.setAttribute("aria-label", showing ? "Show password" : "Hide password");
    });
  });

  const regPwInput = document.getElementById("reg-password");
  const regPwConfirmInput = document.getElementById("reg-password-confirm");

  function refreshPwHints() {
    const pw = regPwInput?.value || "";
    const confirm = regPwConfirmInput?.value || "";
    const lenRule = document.querySelector('#pw-rules [data-rule="len"]');
    const caseRule = document.querySelector('#pw-rules [data-rule="case"]');
    const numRule = document.querySelector('#pw-rules [data-rule="num"]');
    lenRule?.classList.toggle("met", pw.length >= 8);
    caseRule?.classList.toggle("met", /[A-Z]/.test(pw) && /[a-z]/.test(pw));
    numRule?.classList.toggle("met", /\d/.test(pw));

    const matchEl = document.getElementById("pw-match-hint");
    if (!matchEl) return;
    if (!confirm) {
      matchEl.textContent = "";
      matchEl.className = "pw-match-hint";
    } else if (confirm === pw) {
      matchEl.textContent = "Passwords match";
      matchEl.className = "pw-match-hint ok";
    } else {
      matchEl.textContent = "Passwords do not match";
      matchEl.className = "pw-match-hint mismatch";
    }
  }
  regPwInput?.addEventListener("input", refreshPwHints);
  regPwConfirmInput?.addEventListener("input", refreshPwHints);

  // ---- Auth ----
  function updateAuthUI() {
    const myOnlyLabel = document.getElementById("filter-my-only-wrap");
    const myOnlyCheckbox = document.getElementById("filter-my-only");
    const adminPanel = document.getElementById("admin-rbac-panel");
    if (currentUser) {
      userChip.textContent = `${currentUser.full_name.split(" ")[0]} · ${currentUser.role}`;
      userChip.style.display = "inline-flex";
      btnOpenAuth.style.display = "none";
      if (btnOpenRegister) btnOpenRegister.style.display = "none";
      btnSignOut.style.display = "inline-flex";
      if (myOnlyLabel) myOnlyLabel.style.display = "inline-flex";
      if (myOnlyCheckbox && (currentUser.role === "Analyst" || currentUser.role === "Admin")) {
        myOnlyCheckbox.checked = false;
      } else if (myOnlyCheckbox) {
        myOnlyCheckbox.checked = true;
      }
      if (adminPanel) {
        adminPanel.style.display = currentUser.role === "Admin" ? "block" : "none";
      }
    } else {
      userChip.style.display = "none";
      btnOpenAuth.style.display = "inline-flex";
      if (btnOpenRegister) btnOpenRegister.style.display = "inline-flex";
      btnSignOut.style.display = "none";
      if (myOnlyLabel) myOnlyLabel.style.display = "none";
      if (adminPanel) adminPanel.style.display = "none";
    }
    updateWatchlistControls();
  }

  function isKeyboardMash(token) {
    const letters = (token || "").toLowerCase().replace(/[^a-z]/g, "");
    if (letters.length < 2) return true;
    const exactBad = new Set(["wer", "qwe", "asd", "zxc", "sdf", "xcv", "rew", "fds", "qwer", "qwerty", "asdf", "sadf", "zxcv", "zxcvb", "abcd", "aaaa", "none", "null", "fake", "demo", "guest"]);
    if (exactBad.has(letters)) return true;
    if (/(.)\1\1/.test(letters)) return true;
    const kbRows = ["qwertyuiop", "asdfghjkl", "zxcvbnm", "poiuytrewq", "lkjhgfdsa", "mnbvcxz"];
    for (const row of kbRows) {
      for (let i = 0; i <= row.length - 4; i++) {
        if (letters.includes(row.slice(i, i + 4))) return true;
      }
    }
    if (letters.length >= 4 && !/[aeiouy]/.test(letters)) return true;
    return false;
  }

  async function verifySession() {
    if (!authToken) {
      currentUser = null;
      updateAuthUI();
      return;
    }
    try {
      const resp = await fetch("/api/auth/me", { headers: authHeaders() });
      if (resp.ok) currentUser = await resp.json();
      else {
        authToken = null;
        currentUser = null;
        localStorage.removeItem("farelens_token");
      }
    } catch {
      currentUser = null;
    }
    updateAuthUI();
  }

  async function performLogin(email, password) {
    const errEl = document.getElementById("login-error-msg");
    if (errEl) errEl.textContent = "";
    try {
      const data = await safeFetchJson("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password }),
      });
      authToken = data.access_token;
      currentUser = data.user;
      localStorage.setItem("farelens_token", authToken);
      updateAuthUI();
      closeModal(authModal);
      showToast(`Signed in as ${currentUser.full_name.split(" ")[0]}.`, "success");
      if (document.getElementById("tab-history").classList.contains("active")) {
        loadAlerts();
        loadHistory();
        loadAdminUsers();
      }
    } catch (err) {
      if (errEl) errEl.textContent = err.message || "Sign in failed.";
    }
  }

  document.getElementById("login-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    await performLogin(document.getElementById("login-email").value.trim(), document.getElementById("login-password").value);
  });

  document.getElementById("register-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("register-error-msg");
    if (errEl) errEl.textContent = "";

    const fullName = document.getElementById("reg-name").value.trim().replace(/\s+/g, " ");
    const email = document.getElementById("reg-email").value.trim().toLowerCase();
    const password = document.getElementById("reg-password").value;
    const confirmPw = document.getElementById("reg-password-confirm")?.value || "";

    const nameWords = fullName.split(" ").filter((w) => w.length >= 2);
    if (!/^[A-Za-z][A-Za-z .'-]{2,}$/.test(fullName) || nameWords.length < 2 || nameWords.some((w) => isKeyboardMash(w))) {
      if (errEl) errEl.textContent = "Please enter your real first and last name.";
      document.getElementById("reg-name").focus();
      return;
    }
    const [localPart, domainPart] = email.split("@");
    const blockedDomains = new Set(["mailinator.com", "tempmail.com", "10minutemail.com", "yopmail.com", "guerrillamail.com", "example.com", "test.com"]);
    if (!/^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/.test(email) || !domainPart || blockedDomains.has(domainPart) || isKeyboardMash(localPart)) {
      if (errEl) errEl.textContent = "Please enter a valid personal or institutional email address.";
      document.getElementById("reg-email").focus();
      return;
    }
    if ((domainPart === "gmail.com" || domainPart === "googlemail.com") && localPart.replace(/\./g, "").length < 6) {
      if (errEl) errEl.textContent = "Gmail addresses must have at least 6 characters before @gmail.com.";
      document.getElementById("reg-email").focus();
      return;
    }
    if (password.length < 8 || !/[A-Z]/.test(password) || !/[a-z]/.test(password) || !/\d/.test(password)) {
      if (errEl) errEl.textContent = "Password must be 8+ characters with uppercase, lowercase, and a number.";
      document.getElementById("reg-password").focus();
      return;
    }
    if (confirmPw !== password) {
      if (errEl) errEl.textContent = "Passwords do not match.";
      document.getElementById("reg-password-confirm")?.focus();
      return;
    }

    try {
      const data = await safeFetchJson("/api/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          full_name: fullName,
          email,
          password,
          role: "Traveler",
        }),
      });
      authToken = data.access_token;
      currentUser = data.user;
      localStorage.setItem("farelens_token", authToken);
      updateAuthUI();
      closeModal(registerModal);
      showToast("Account created.", "success");
      if (document.getElementById("tab-history").classList.contains("active")) {
        loadAlerts();
        loadHistory();
        loadAdminUsers();
      }
    } catch (err) {
      if (errEl) errEl.textContent = err.message || "Registration failed.";
    }
  });

  btnSignOut?.addEventListener("click", () => {
    authToken = null;
    currentUser = null;
    localStorage.removeItem("farelens_token");
    resetAuthForms();
    updateAuthUI();
    showToast("Signed out.", "info");
    if (document.getElementById("tab-history").classList.contains("active")) {
      loadAlerts();
      loadHistory();
    }
  });

  // ---- Catalog & Schedule Sync (Zero Pre-Filled Airline) ----
  async function loadCatalog() {
    try {
      catalogData = await safeFetchJson("/api/catalog");
      const currentAirline = airlineSelect.value;
      airlineSelect.innerHTML = '<option value="" disabled selected>Choose airline...</option>';
      const filterAirlineSelect = document.getElementById("filter-airline");
      if (filterAirlineSelect) filterAirlineSelect.innerHTML = '<option value="">All Airlines</option>';

      (catalogData.airlines || []).forEach((a) => {
        if (a.carrier_code) carrierCodeMap[a.airline_name] = a.carrier_code;
        const opt = document.createElement("option");
        opt.value = a.airline_name;
        opt.textContent = a.airline_name;
        airlineSelect.appendChild(opt);

        if (filterAirlineSelect) {
          const opt2 = document.createElement("option");
          opt2.value = a.airline_name;
          opt2.textContent = a.airline_name;
          filterAirlineSelect.appendChild(opt2);
        }
      });
      if (currentAirline && Array.from(airlineSelect.options).some((o) => o.value === currentAirline)) {
        airlineSelect.value = currentAirline;
      }
      syncPlaceholderStyling();
    } catch (err) {
      console.error("Catalog load error:", err);
    }
  }

  let prevSource = sourceSelect.value;
  let prevDest = destinationSelect.value;

  function syncCityDropdowns(changedEl) {
    const srcVal = sourceSelect.value;
    const dstVal = destinationSelect.value;
    const srcCode = airportCodes[srcVal] || srcVal;
    const dstCode = airportCodes[dstVal] || dstVal;
    if (srcVal && dstVal && srcCode === dstCode) {
      if (changedEl === sourceSelect) {
        const canSwap = prevSource && (airportCodes[prevSource] || prevSource) !== srcCode &&
          Array.from(destinationSelect.options).some((o) => o.value === prevSource);
        if (canSwap) {
          destinationSelect.value = prevSource;
        } else {
          destinationSelect.value = "";
          showToast("Destination cleared — choose a different arrival city.", "info");
        }
      } else {
        const canSwap = prevDest && (airportCodes[prevDest] || prevDest) !== dstCode &&
          Array.from(sourceSelect.options).some((o) => o.value === prevDest);
        if (canSwap) {
          sourceSelect.value = prevDest;
        } else {
          sourceSelect.value = "";
          showToast("Origin cleared — choose a different departure city.", "info");
        }
      }
    }
    prevSource = sourceSelect.value;
    prevDest = destinationSelect.value;
    syncPlaceholderStyling();
  }

  btnSwapCities?.addEventListener("click", () => {
    const curSrc = sourceSelect.value;
    const curDst = destinationSelect.value;
    if (!curSrc && !curDst) {
      showToast("Choose an origin and destination first.", "info");
      return;
    }
    const canBeSource = !curDst || Array.from(sourceSelect.options).some((o) => o.value === curDst);
    const canBeDest = !curSrc || Array.from(destinationSelect.options).some((o) => o.value === curSrc);

    if (!canBeSource || !canBeDest) {
      showToast(`${curDst || curSrc} is currently an arrival-only airport.`, "info");
      return;
    }
    sourceSelect.value = curDst;
    destinationSelect.value = curSrc;
    prevSource = sourceSelect.value;
    prevDest = destinationSelect.value;
    syncPlaceholderStyling();
    computeSchedule();
    scheduleLiveUpdate();
  });

  function selectDepartureWindow(timeStr) {
    let slot = WINDOW_SLOTS.find((s) => s.depTime === timeStr);
    if (!slot && timeStr) {
      const hr = parseInt(timeStr.split(":")[0], 10);
      const mapped = hr >= 5 && hr < 8 ? "06:00"
        : hr >= 8 && hr < 12 ? "08:30"
        : hr >= 12 && hr < 16 ? "13:15"
        : hr >= 16 && hr < 21 ? "18:45"
        : "02:00";
      slot = WINDOW_SLOTS.find((s) => s.depTime === mapped);
    }
    if (!slot) slot = WINDOW_SLOTS[1];
    selectedSlot = slot;
    selectedDepTime = slot.depTime;
    selectedWindowLabel = slot.label;
    selectedWindowRange = slot.range;
  }

  function computeSchedule() {
    if (!selectedDepTime || !sourceSelect.value || !destinationSelect.value) {
      computedArrivalTime = "";
      return;
    }
    const [depH, depM] = selectedDepTime.split(":").map(Number);
    const stops = parseInt(totalStopsSelect.value || "0", 10);
    const normSrc = sourceSelect.value === "New Delhi" ? "Delhi" : sourceSelect.value;
    const normDst = destinationSelect.value === "New Delhi" ? "Delhi" : destinationSelect.value;
    const airborne = corridorAirborneMins[`${normSrc}_${normDst}`] || 140;
    const totalMins = airborne + (stops === 0 ? 0 : stops * 210);
    const endMins = depH * 60 + depM + totalMins;
    computedArrivalTime = `${pad(Math.floor(endMins / 60) % 24)}:${pad(endMins % 60)}`;
  }

  let liveUpdateTimer = null;

  function isPastJourneyDate(val) {
    return Boolean(val) && val < getTodayIsoLocal(0);
  }

  function scheduleLiveUpdate() {
    if (!lastPayload && resultsWorkspace.style.display === "none") return;
    clearTimeout(liveUpdateTimer);
    if (isPastJourneyDate(journeyDateInput.value)) {
      journeyDateInput.classList.add("field-error");
      return;
    }
    const srcCode = airportCodes[sourceSelect.value] || sourceSelect.value;
    const dstCode = airportCodes[destinationSelect.value] || destinationSelect.value;
    const hasAll = Boolean(
      sourceSelect.value &&
      destinationSelect.value &&
      srcCode !== dstCode &&
      journeyDateInput.value &&
      totalStopsSelect.value !== "" &&
      airlineSelect.value &&
      additionalInfoSelect.value
    );
    resultsWorkspace.classList.toggle("is-stale", true);
    if (!hasAll) return;

    liveUpdateTimer = setTimeout(() => {
      computeSchedule();
      executeEstimation({
        airline: airlineSelect.value,
        source: sourceSelect.value,
        destination: destinationSelect.value,
        journey_date: journeyDateInput.value,
        dep_time: selectedDepTime,
        arrival_time: computedArrivalTime,
        total_stops: parseInt(totalStopsSelect.value, 10),
        route_path: null,
        additional_info: additionalInfoSelect.value,
        calibration_factor: MODERN_INDEX_MULTIPLIER,
        notes: null,
      }, false);
    }, 260);
  }

  sourceSelect.addEventListener("change", () => { syncCityDropdowns(sourceSelect); computeSchedule(); scheduleLiveUpdate(); });
  destinationSelect.addEventListener("change", () => { syncCityDropdowns(destinationSelect); computeSchedule(); scheduleLiveUpdate(); });
  totalStopsSelect.addEventListener("change", () => { syncPlaceholderStyling(); computeSchedule(); scheduleLiveUpdate(); });
  journeyDateInput.addEventListener("change", () => {
    syncPlaceholderStyling();
    if (isPastJourneyDate(journeyDateInput.value)) {
      journeyDateInput.classList.add("field-error");
      showToast("Departure date cannot be in the past. Please choose today or a future date.", "error");
      return;
    }
    scheduleLiveUpdate();
  });
  airlineSelect.addEventListener("change", () => { syncPlaceholderStyling(); scheduleLiveUpdate(); });
  additionalInfoSelect.addEventListener("change", () => { syncPlaceholderStyling(); scheduleLiveUpdate(); });

  // ---- Execute Search & Render Boarding Pass + Comparators ----
  async function executeEstimation(payload, saveHistory = true) {
    clearTimeout(liveUpdateTimer);
    if (!payload.journey_date || isPastJourneyDate(payload.journey_date)) {
      journeyDateInput.classList.add("field-error");
      journeyDateInput.focus();
      showToast("Departure date cannot be in the past. Please choose today or a future date.", "error");
      return;
    }
    const searchSeq = ++activeSearchSeq;
    resultsWorkspace.classList.remove("is-stale");
    lastPayload = { ...payload };
    btnSubmit.disabled = true;
    btnSubmit.textContent = "Searching...";

    if (landingShowcase) landingShowcase.style.display = "none";
    resultsWorkspace.style.display = "none";
    skeletonView.style.display = "grid";

    try {
      const [result, dData, wData, aData] = await Promise.all([
        safeFetchJson("/api/predict", {
          method: "POST",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ ...payload, save_history: saveHistory }),
        }),
        safeFetchJson("/api/compare-dates", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        }).catch(() => null),
        safeFetchJson("/api/compare-windows", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        }).catch(() => null),
        safeFetchJson("/api/compare-airlines", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        }).catch(() => null),
      ]);

      if (searchSeq !== activeSearchSeq) return;

      lastPrediction = result;
      if (saveHistory && result.prediction_id) {
        addSessionSearchId(result.prediction_id);
      }

      skeletonView.style.display = "none";
      resultsWorkspace.style.display = "grid";

      const airline = result.flight_details.airline;
      document.getElementById("res-carrier-code").textContent = carrierCodeMap[airline] || airline.slice(0, 2).toUpperCase();
      document.getElementById("res-airline-title").textContent = airline;

      try {
        const dt = new Date(`${result.flight_details.date}T00:00:00`);
        document.getElementById("res-date-sub").textContent = dt.toLocaleDateString("en-IN", { weekday: "short", day: "2-digit", month: "short", year: "numeric" });
      } catch {
        document.getElementById("res-date-sub").textContent = result.flight_details.date;
      }

      const fare = result.predicted_fare;
      document.getElementById("res-price-figure").textContent = `₹${Math.round(fare).toLocaleString("en-IN")}`;

      const lowNum = result.fare_range.band_low_num;
      const highNum = result.fare_range.band_high_num;
      document.getElementById("gauge-low").textContent = result.fare_range.low;
      document.getElementById("gauge-high").textContent = result.fare_range.high;
      const pctPos = Math.min(92, Math.max(8, Math.round(((fare - lowNum) / Math.max(1, highNum - lowNum)) * 100)));
      document.getElementById("gauge-marker").style.left = `${pctPos}%`;

      const guidanceEl = document.getElementById("res-guidance-text");
      if (pctPos <= 35) {
        guidanceEl.textContent = "Good Deal";
        guidanceEl.className = "guidance-label guidance-low";
      } else if (pctPos <= 70) {
        guidanceEl.textContent = "Fair Price";
        guidanceEl.className = "guidance-label guidance-mid";
      } else {
        guidanceEl.textContent = "Peak Demand";
        guidanceEl.className = "guidance-label guidance-high";
      }

      // Honest Window Timeline: Departure Window + Travel Duration = Computed Arrival Window
      const srcCode = airportCodes[payload.source] || payload.source;
      const dstCode = airportCodes[payload.destination] || payload.destination;
      const durMins = parseDurationMins(result.flight_details.duration) || 150;
      const depSlot = selectedSlot || WINDOW_SLOTS[1];
      const arrStartMins = depSlot.startHr * 60 + durMins;
      const arrEndMins = depSlot.endHr * 60 + durMins;
      const nextDayTag = Math.floor(arrStartMins / 1440) > 0 ? " (+1d)" : "";
      const arrRangeText = `${fmtCompact12h(arrStartMins)} – ${fmtCompact12h(arrEndMins)}`;

      document.getElementById("tl-dep-time").textContent = depSlot.range;
      document.getElementById("tl-dep-code").textContent = `${srcCode} · ${depSlot.label}`;
      document.getElementById("tl-arr-time").textContent = arrRangeText;
      document.getElementById("tl-arr-code").textContent = `${dstCode} · Est. arrival${nextDayTag}`;
      document.getElementById("tl-duration").textContent = `~${result.flight_details.duration}`;
      const hubs = result.flight_details.transit_hubs || [];
      document.getElementById("tl-mid-label").textContent = hubs.length ? `${hubs.length} stop via ${hubs.join(", ")}` : "Non-stop";

      document.getElementById("res-cabin-tag").textContent =
        result.flight_details.additional_info === "No info" ? "Standard Economy" : result.flight_details.additional_info;

      document.getElementById("decomp-list").innerHTML = result.fare_decomposition
        .map((d) => `<div class="ledger-row"><span>${escapeHtml(d.factor)}</span><span class="font-mono tabular" style="font-weight:700;">${escapeHtml(d.amount)}</span></div>`)
        .join("");

      document.getElementById("insights-list").innerHTML = result.savings_insights
        .map((s) => `<li>${escapeHtml(s)}</li>`)
        .join("");

      const targetInput = document.getElementById("watchlist-target-input");
      if (targetInput) targetInput.value = Math.round(fare * 0.92);
      updateWatchlistControls();

      // 7-Day Date Strip
      if (dData && dData.days) {
        const calGrid = document.getElementById("days-calendar-grid");
        const calTag = document.getElementById("calendar-savings-tag");
        let shortCheapest = dData.cheapest_date;
        try {
          const cd = new Date(`${dData.cheapest_date}T00:00:00`);
          shortCheapest = cd.toLocaleDateString("en-IN", { day: "2-digit", month: "short" });
        } catch {}
        calTag.textContent = dData.potential_savings > 0
          ? `Save ₹${dData.potential_savings.toLocaleString("en-IN")} on ${shortCheapest}`
          : "Lowest fare selected";

        calGrid.innerHTML = dData.days
          .map(
            (day) => `
            <button type="button" class="day-cell ${day.is_selected ? "selected" : ""} ${day.is_cheapest ? "cheapest" : ""}" data-date="${escapeHtml(day.date)}">
              <span class="day-lbl">${escapeHtml(day.label)}</span>
              <span class="day-amt tabular">₹${day.fare.toLocaleString("en-IN")}</span>
              ${day.is_cheapest ? '<span class="day-flag">Cheapest</span>' : ""}
            </button>`
          )
          .join("");

        calGrid.querySelectorAll(".day-cell").forEach((cell) => {
          cell.addEventListener("click", () => {
            journeyDateInput.value = cell.dataset.date;
            syncPlaceholderStyling();
            executeEstimation({ ...payload, journey_date: cell.dataset.date }, false);
          });
        });
      }

      // 5-Slot Time-of-Day Strip (Plain AM/PM Windows)
      if (wData && wData.windows) {
        const winGrid = document.getElementById("windows-compare-grid");
        const winTag = document.getElementById("window-savings-tag");
        if (winTag) {
          winTag.textContent = wData.potential_savings > 0
            ? `Save ₹${wData.potential_savings.toLocaleString("en-IN")} flying ${wData.cheapest_window}`
            : "Lowest departure window selected";
        }
        if (winGrid) {
          winGrid.innerHTML = wData.windows
            .map(
              (w) => `
              <button type="button" class="day-cell ${w.is_selected ? "selected" : ""} ${w.is_cheapest ? "cheapest" : ""}" data-time="${escapeHtml(w.dep_time)}">
                <span class="day-lbl">${escapeHtml(w.label)}</span>
                <span class="window-rng">${escapeHtml(w.range)}</span>
                <span class="day-amt tabular">₹${w.fare.toLocaleString("en-IN")}</span>
                ${w.is_cheapest ? '<span class="day-flag">Cheapest</span>' : ""}
              </button>`
            )
            .join("");

          winGrid.querySelectorAll(".day-cell").forEach((cell) => {
            cell.addEventListener("click", () => {
              selectDepartureWindow(cell.dataset.time);
              computeSchedule();
              executeEstimation({
                ...payload,
                dep_time: selectedDepTime,
                arrival_time: computedArrivalTime,
              }, false);
            });
          });
        }
      }

      // Compare All Airlines (Flight Rows)
      if (aData && aData.carriers) {
        const listEl = document.getElementById("airline-compare-list");
        const minAirlineFare = Math.min(...aData.carriers.map((c) => c.fare));
        const itinerarySub = hubs.length
          ? `${hubs.length} stop${hubs.length > 1 ? "s" : ""} via ${hubs.join(", ")} • ${result.flight_details.duration}`
          : `Non-stop • ${result.flight_details.duration}`;

        listEl.innerHTML = aData.carriers
          .map((c) => {
            const code = carrierCodeMap[c.airline] || c.airline.slice(0, 2).toUpperCase();
            const fareTxt = `₹${c.fare.toLocaleString("en-IN")}`;
            let badgeHtml = "";
            if (c.is_selected) badgeHtml = '<span class="option-badge cur">Selected</span>';
            else if (c.fare === minAirlineFare) badgeHtml = '<span class="option-badge best">Lowest Fare</span>';

            return `
              <button type="button" class="flight-option-row ${c.is_selected ? "active-option" : ""}" data-carrier="${escapeHtml(c.airline)}" aria-label="Select ${escapeHtml(c.airline)} at ${fareTxt}">
                <span class="airline-monogram">${escapeHtml(code)}</span>
                <span class="option-info">
                  <strong>${escapeHtml(c.airline)}</strong>
                  <span>${escapeHtml(itinerarySub)}</span>
                </span>
                ${badgeHtml}
                <span class="option-price tabular">${fareTxt}</span>
              </button>`;
          })
          .join("");

        listEl.querySelectorAll(".flight-option-row").forEach((row) => {
          row.addEventListener("click", () => {
            const carrier = row.dataset.carrier;
            if (Array.from(airlineSelect.options).some((o) => o.value === carrier)) {
              airlineSelect.value = carrier;
              syncPlaceholderStyling();
            }
            executeEstimation({ ...payload, airline: carrier }, false);
          });
        });
      }
    } catch (err) {
      if (searchSeq !== activeSearchSeq) return;
      skeletonView.style.display = "none";
      if (landingShowcase) landingShowcase.style.display = "grid";
      showToast(err.message || "Error searching flight prices.", "error");
    } finally {
      if (searchSeq === activeSearchSeq) {
        btnSubmit.disabled = false;
        btnSubmit.textContent = "Search Fares";
      }
    }
  }

  // Quick-pick corridors on Landing Showcase (only populates when clicked by the user)
  document.querySelectorAll(".corridor-pick").forEach((btn) => {
    btn.addEventListener("click", () => {
      sourceSelect.value = btn.dataset.src;
      destinationSelect.value = btn.dataset.dst;
      totalStopsSelect.value = btn.dataset.stops;
      if (Array.from(airlineSelect.options).some((o) => o.value === btn.dataset.airline)) {
        airlineSelect.value = btn.dataset.airline;
      }
      if (!additionalInfoSelect.value) additionalInfoSelect.value = "No info";
      if (!journeyDateInput.value || isPastJourneyDate(journeyDateInput.value)) {
        journeyDateInput.value = getTodayIsoLocal(7);
      }
      if (!selectedDepTime) {
        selectDepartureWindow("08:30");
      }
      prevSource = sourceSelect.value;
      prevDest = destinationSelect.value;
      syncPlaceholderStyling();
      computeSchedule();
      executeEstimation({
        airline: airlineSelect.value,
        source: sourceSelect.value,
        destination: destinationSelect.value,
        journey_date: journeyDateInput.value,
        dep_time: selectedDepTime,
        arrival_time: computedArrivalTime,
        total_stops: parseInt(totalStopsSelect.value, 10),
        route_path: null,
        additional_info: additionalInfoSelect.value,
        calibration_factor: MODERN_INDEX_MULTIPLIER,
        notes: null,
      }, true);
    });
  });

  fareForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const checks = [
      [sourceSelect, "Select a departure city."],
      [destinationSelect, "Select a destination city."],
      [journeyDateInput, "Choose your departure date."],
      [totalStopsSelect, "Select preferred stops."],
      [airlineSelect, "Choose an airline to compare."],
      [additionalInfoSelect, "Select cabin and fare type."],
    ];
    for (const [el, msg] of checks) {
      if (!el.value) {
        el.classList.add("field-error");
        el.focus();
        showToast(msg, "error");
        return;
      }
    }
    if (isPastJourneyDate(journeyDateInput.value)) {
      journeyDateInput.classList.add("field-error");
      journeyDateInput.focus();
      showToast("Departure date cannot be in the past. Please choose today or a future date.", "error");
      return;
    }
    const normSrcCode = airportCodes[sourceSelect.value] || sourceSelect.value;
    const normDstCode = airportCodes[destinationSelect.value] || destinationSelect.value;
    if (normSrcCode === normDstCode) {
      destinationSelect.classList.add("field-error");
      destinationSelect.focus();
      showToast("Origin and destination airports must be different.", "error");
      return;
    }
    if (!selectedDepTime) selectDepartureWindow("08:30");
    computeSchedule();
    executeEstimation({
      airline: airlineSelect.value,
      source: sourceSelect.value,
      destination: destinationSelect.value,
      journey_date: journeyDateInput.value,
      dep_time: selectedDepTime,
      arrival_time: computedArrivalTime,
      total_stops: parseInt(totalStopsSelect.value, 10),
      route_path: null,
      additional_info: additionalInfoSelect.value,
      calibration_factor: MODERN_INDEX_MULTIPLIER,
      notes: null,
    }, true);
  });

  // ---- Watchlist Save ----
  function updateWatchlistControls() {
    const guestMsg = document.getElementById("watchlist-guest-msg");
    const authControls = document.getElementById("watchlist-auth-controls");
    if (!guestMsg || !authControls) return;
    guestMsg.style.display = currentUser ? "none" : "flex";
    authControls.style.display = currentUser ? "flex" : "none";
  }

  document.getElementById("btn-watchlist-signin")?.addEventListener("click", () => openAuthScreen("signin"));

  document.getElementById("btn-save-watchlist")?.addEventListener("click", async () => {
    if (!currentUser || !lastPrediction || !lastPayload) return;
    const targetVal = parseFloat(document.getElementById("watchlist-target-input").value);
    if (!targetVal || targetVal <= 0) {
      showToast("Enter a valid target price in INR.", "error");
      return;
    }
    try {
      await safeFetchJson("/api/alerts", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({
          prediction_id: lastPrediction.prediction_id,
          airline: lastPayload.airline,
          source: lastPayload.source,
          destination: lastPayload.destination,
          journey_date: lastPayload.journey_date,
          estimated_fare: lastPrediction.predicted_fare,
          target_fare: targetVal,
          notes: "Price Alert",
        }),
      });
      showToast(`Price alert saved at ₹${Math.round(targetVal).toLocaleString("en-IN")}.`, "success");
    } catch (err) {
      showToast(err.message || "Unable to save price alert.", "error");
    }
  });

  // ---- Tab 2: Price Insights ----
  let edaLoaded = false;
  async function loadEdaAnalytics() {
    if (edaLoaded) return;
    try {
      const { eda } = await safeFetchJson("/api/analytics");
      edaLoaded = true;

      document.getElementById("eda-clean-records").textContent = eda.clean_records.toLocaleString("en-IN");
      document.getElementById("eda-mean-fare").textContent = `₹${Math.round(eda.price_summary.mean * MODERN_INDEX_MULTIPLIER).toLocaleString("en-IN")}`;
      document.getElementById("eda-median-sub").textContent = `Typical median: ₹${Math.round(eda.price_summary.median * MODERN_INDEX_MULTIPLIER).toLocaleString("en-IN")}`;
      const minEst = Math.round(eda.price_summary.min * MODERN_INDEX_MULTIPLIER);
      const maxEst = Math.round(eda.price_summary.max * MODERN_INDEX_MULTIPLIER);
      document.getElementById("eda-range-val").textContent = `₹${minEst.toLocaleString("en-IN")} – ₹${maxEst.toLocaleString("en-IN")}`;
      document.getElementById("eda-acc-val").textContent = `${eda.accuracy_bands.pct_within_1000}%`;
      document.getElementById("eda-acc-sub").textContent = `${eda.accuracy_bands.pct_within_1500}% within ₹1,500`;

      const mainAirlines = eda.airline_stats.filter((a) => (a.count || 0) >= 50);
      const shownAirlines = mainAirlines.length ? mainAirlines : eda.airline_stats.slice(0, 8);
      const maxAir = Math.max(...shownAirlines.map((a) => a.mean_fare), 1);
      const outlierAir = eda.airline_stats.find((a) => a.airline === "Jet Airways Business");
      const outlierNote = outlierAir
        ? `<div class="insights-note">Excludes low-volume specialty cabins (e.g., ${escapeHtml(outlierAir.airline)} avg ₹${Math.round(outlierAir.mean_fare * MODERN_INDEX_MULTIPLIER).toLocaleString("en-IN")} across ${outlierAir.count} flights).</div>`
        : "";
      document.getElementById("eda-airline-list").innerHTML = shownAirlines
        .map((a) => {
          const pct = Math.max(8, Math.round((a.mean_fare / maxAir) * 100));
          const val = Math.round(a.mean_fare * MODERN_INDEX_MULTIPLIER);
          return `
            <div class="trend-row">
              <div>
                <strong>${escapeHtml(a.airline)}</strong>
                <div class="trend-bar-bg"><div class="trend-bar-fg" style="width:${pct}%"></div></div>
              </div>
              <span class="font-mono tabular" style="font-weight:700;">₹${val.toLocaleString("en-IN")}</span>
            </div>`;
        })
        .join("") + outlierNote;

      const maxStop = Math.max(...eda.stops_stats.map((s) => s.mean_fare), 1);
      document.getElementById("eda-stops-list").innerHTML = eda.stops_stats
        .map((s) => {
          const lbl = s.stops === 0 ? "Non-stop" : (s.stops === 1 ? "1 Stop" : `${s.stops} Stops`);
          const pct = Math.max(8, Math.round((s.mean_fare / maxStop) * 100));
          const val = Math.round(s.mean_fare * MODERN_INDEX_MULTIPLIER);
          return `
            <div class="trend-row">
              <div>
                <strong>${escapeHtml(lbl)}</strong>
                <div class="trend-bar-bg"><div class="trend-bar-fg" style="width:${pct}%;background:var(--sage);"></div></div>
              </div>
              <span class="font-mono tabular" style="font-weight:700;">₹${val.toLocaleString("en-IN")}</span>
            </div>`;
        })
        .join("");

      const edaWindowLabels = {
        "Afternoon (11-17)": "Afternoon (11 AM – 5 PM)",
        "Morning Rush (07-11)": "Morning Rush (7 AM – 11 AM)",
        "Evening Peak (17-21)": "Evening Peak (5 PM – 9 PM)",
        "Early Morning (05-07)": "Early Morning (5 AM – 7 AM)",
        "Night / Red-Eye (21-05)": "Night / Red-Eye (9 PM – 5 AM)",
      };
      const maxWin = Math.max(...eda.window_stats.map((w) => w.mean_fare), 1);
      document.getElementById("eda-window-list").innerHTML = eda.window_stats
        .map((w) => {
          const pct = Math.max(8, Math.round((w.mean_fare / maxWin) * 100));
          const val = Math.round(w.mean_fare * MODERN_INDEX_MULTIPLIER);
          const lbl = edaWindowLabels[w.window] || w.window;
          return `
            <div class="trend-row">
              <div>
                <strong>${escapeHtml(lbl)}</strong>
                <div class="trend-bar-bg"><div class="trend-bar-fg" style="width:${pct}%;background:var(--navy);"></div></div>
              </div>
              <span class="font-mono tabular" style="font-weight:700;">₹${val.toLocaleString("en-IN")}</span>
            </div>`;
        })
        .join("");

      const driverLabels = {
        Duration: "Flight Duration",
        Airline: "Airline Choice",
        Additional_Info: "Cabin & Fare Rules",
        Departure_Arrival_Time: "Departure & Arrival Window",
        Journey_Day: "Day of Month",
        Route: "Connecting Route",
        Journey_Month: "Travel Season",
        Journey_Weekday: "Day of Week",
      };
      const maxImp = Math.max(...eda.feature_importances.map((f) => f.importance_pct), 1);
      document.getElementById("eda-drivers-list").innerHTML = eda.feature_importances
        .slice(0, 6)
        .map((f) => {
          const pct = Math.max(8, Math.round((f.importance_pct / maxImp) * 100));
          return `
            <div class="trend-row">
              <div>
                <strong>${escapeHtml(driverLabels[f.feature] || f.feature)}</strong>
                <div class="trend-bar-bg"><div class="trend-bar-fg" style="width:${pct}%;background:var(--navy);"></div></div>
              </div>
              <span class="font-mono tabular" style="font-weight:700;">${Number(f.importance_pct).toFixed(1)}%</span>
            </div>`;
        })
        .join("");
    } catch (err) {
      console.error("Insights load error:", err);
    }
  }

  // ---- Tab 3: Watchlist & History (Clean Consumer Rows, No Admin DB Dump) ----
  function openEditDialog(ctx) {
    editContext = ctx;
    const titleEl = document.getElementById("edit-modal-title");
    const noteWrap = document.getElementById("edit-field-note-wrap");
    const targetWrap = document.getElementById("edit-field-target-wrap");
    const statusWrap = document.getElementById("edit-field-status-wrap");

    if (ctx.type === "history") {
      titleEl.textContent = "Edit Trip Note";
      noteWrap.style.display = "flex";
      targetWrap.style.display = "none";
      statusWrap.style.display = "none";
      document.getElementById("edit-note-input").value = ctx.notes || "";
    } else {
      titleEl.textContent = "Update Price Alert";
      noteWrap.style.display = "none";
      targetWrap.style.display = "flex";
      statusWrap.style.display = "flex";
      document.getElementById("edit-target-input").value = ctx.target;
      document.getElementById("edit-status-select").value = ctx.status;
    }
    openModal(editModal);
  }

  document.getElementById("edit-modal-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!editContext) return;
    try {
      if (editContext.type === "history") {
        await safeFetchJson(`/api/history/${editContext.id}`, {
          method: "PATCH",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ notes: document.getElementById("edit-note-input").value }),
        });
        closeModal(editModal);
        showToast("Trip note saved.", "success");
        loadHistory();
      } else {
        await safeFetchJson(`/api/alerts/${editContext.id}`, {
          method: "PATCH",
          headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({
            target_fare: parseFloat(document.getElementById("edit-target-input").value),
            status: document.getElementById("edit-status-select").value,
          }),
        });
        closeModal(editModal);
        showToast("Price alert updated.", "success");
        loadAlerts();
      }
    } catch (err) {
      showToast(err.message || "Update failed.", "error");
    }
  });

  async function loadAlerts() {
    const notice = document.getElementById("alerts-guest-notice");
    const listEl = document.getElementById("alerts-list");
    const refreshBtn = document.getElementById("btn-refresh-alerts");

    if (!currentUser) {
      notice.style.display = "flex";
      listEl.style.display = "none";
      listEl.innerHTML = "";
      if (refreshBtn) refreshBtn.style.display = "none";
      return;
    }

    notice.style.display = "none";
    listEl.style.display = "block";
    if (refreshBtn) refreshBtn.style.display = "inline-flex";

    try {
      const { alerts } = await safeFetchJson("/api/alerts", { headers: authHeaders() });
      if (!alerts.length) {
        listEl.innerHTML = '<div class="trip-empty">No price alerts active yet. Search any flight and set a target fare to track drops.</div>';
        return;
      }
      listEl.innerHTML = alerts
        .map((a) => {
          const code = carrierCodeMap[a.airline] || a.airline.slice(0, 2).toUpperCase();
          return `
            <div class="trip-row">
              <span class="airline-monogram">${escapeHtml(code)}</span>
              <div class="trip-main">
                <div class="trip-route-line">
                  <span class="trip-route">${escapeHtml(a.route)}</span>
                  <span class="trip-carrier-label">&middot; ${escapeHtml(a.airline)}</span>
                  <span class="guidance-label ${a.status === "Target Met" ? "guidance-low" : "guidance-mid"}">${escapeHtml(a.status)}</span>
                </div>
                <div class="trip-meta">Departure ${escapeHtml(formatDisplayDate(a.journey_date))}</div>
              </div>
              <div class="trip-fare-col">
                <span class="trip-fare tabular">Target ₹${Math.round(a.target_fare).toLocaleString("en-IN")}</span>
                <span class="trip-sub-fare tabular">Current ₹${Math.round(a.estimated_fare).toLocaleString("en-IN")}</span>
              </div>
              <div class="trip-actions">
                <button type="button" class="btn-table btn-edit-alert" data-id="${a.id}" data-target="${a.target_fare}" data-status="${escapeHtml(a.status)}">Edit</button>
                <button type="button" class="btn-table danger btn-del-alert" data-id="${a.id}">Remove</button>
              </div>
            </div>`;
        })
        .join("");

      listEl.querySelectorAll(".btn-edit-alert").forEach((btn) => {
        btn.addEventListener("click", () => {
          openEditDialog({ type: "alert", id: btn.dataset.id, target: btn.dataset.target, status: btn.dataset.status });
        });
      });

      listEl.querySelectorAll(".btn-del-alert").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await safeFetchJson(`/api/alerts/${btn.dataset.id}`, { method: "DELETE", headers: authHeaders() });
            showToast("Price alert removed.", "info");
            loadAlerts();
          } catch (err) {
            showToast(err.message || "Unable to remove price alert.", "error");
          }
        });
      });
    } catch (err) {
      showToast(err.message || "Unable to load watchlist.", "error");
    }
  }

  async function loadHistory() {
    const listEl = document.getElementById("history-list");
    if (listEl) listEl.innerHTML = '<div class="trip-empty">Loading recent searches...</div>';
    const search = document.getElementById("filter-search").value.trim();
    const airline = document.getElementById("filter-airline").value;
    const myOnlyEl = document.getElementById("filter-my-only");
    const myOnly = currentUser ? (myOnlyEl ? myOnlyEl.checked : true) : false;

    const params = new URLSearchParams({ limit: "60" });
    if (search) params.set("search", search);
    if (airline) params.set("airline", airline);
    if (myOnly) params.set("my_only", "true");

    try {
      const { history } = await safeFetchJson(`/api/history?${params.toString()}`, { headers: authHeaders() });

      // Real consumer privacy: signed-out visitors only see searches from this browser session
      const sessionIds = getSessionSearchIds();
      const visibleRows = currentUser
        ? history
        : history.filter((h) => sessionIds.includes(Number(h.id)));

      if (!visibleRows.length) {
        listEl.innerHTML = currentUser
          ? '<div class="trip-empty">No saved searches match your filter.</div>'
          : '<div class="trip-empty">Your flight searches from this session will appear here. Search a route on the first tab or sign in to view saved trips.</div>';
        return;
      }

      listEl.innerHTML = visibleRows
        .map((h) => {
          const code = carrierCodeMap[h.airline] || h.airline.slice(0, 2).toUpperCase();
          const stopsLabel = Number(h.total_stops) === 0 ? "Non-stop" : `${h.total_stops} stop`;
          return `
            <div class="trip-row">
              <span class="airline-monogram">${escapeHtml(code)}</span>
              <div class="trip-main">
                <div class="trip-route-line">
                  <span class="trip-route">${escapeHtml(h.route_path)}</span>
                  <span class="trip-carrier-label">&middot; ${escapeHtml(h.airline)}</span>
                </div>
                <div class="trip-meta">${escapeHtml(formatDisplayDate(h.journey_date))} &middot; ${escapeHtml(stopsLabel)}</div>
                ${h.notes ? `<span class="trip-note-tag">${escapeHtml(h.notes)}</span>` : ""}
              </div>
              <div class="trip-fare-col">
                <span class="trip-fare tabular">₹${Math.round(h.predicted_fare).toLocaleString("en-IN")}</span>
                <span class="trip-sub-fare">Estimated fare</span>
              </div>
              <div class="trip-actions">
                <button type="button" class="btn-table btn-research-hist"
                  data-src="${escapeHtml(h.source_code)}"
                  data-dst="${escapeHtml(h.dest_code)}"
                  data-airline="${escapeHtml(h.airline)}"
                  data-date="${escapeHtml(h.journey_date)}"
                  data-stops="${escapeHtml(h.total_stops)}"
                  data-dep="${escapeHtml(h.dep_time || "08:30")}">Re-check</button>
                ${currentUser ? `<button type="button" class="btn-table btn-edit-hist" data-id="${h.id}" data-note="${escapeHtml(h.notes)}">Note</button>` : ""}
                <button type="button" class="btn-table danger btn-del-hist" data-id="${h.id}">Remove</button>
              </div>
            </div>`;
        })
        .join("");

      listEl.querySelectorAll(".btn-research-hist").forEach((btn) => {
        btn.addEventListener("click", () => {
          const srcCity = codeToCity[btn.dataset.src] || btn.dataset.src;
          const dstCity = codeToCity[btn.dataset.dst] || btn.dataset.dst;
          if (Array.from(sourceSelect.options).some((o) => o.value === srcCity)) sourceSelect.value = srcCity;
          if (Array.from(destinationSelect.options).some((o) => o.value === dstCity)) destinationSelect.value = dstCity;
          if (Array.from(airlineSelect.options).some((o) => o.value === btn.dataset.airline)) airlineSelect.value = btn.dataset.airline;
          totalStopsSelect.value = String(btn.dataset.stops || "0");
          if (!additionalInfoSelect.value) additionalInfoSelect.value = "No info";
          journeyDateInput.value = btn.dataset.date;
          selectDepartureWindow(btn.dataset.dep || "08:30");
          prevSource = sourceSelect.value;
          prevDest = destinationSelect.value;
          syncPlaceholderStyling();
          computeSchedule();
          switchTab("tab-estimator");
          executeEstimation({
            airline: airlineSelect.value,
            source: sourceSelect.value,
            destination: destinationSelect.value,
            journey_date: journeyDateInput.value,
            dep_time: selectedDepTime,
            arrival_time: computedArrivalTime,
            total_stops: parseInt(totalStopsSelect.value, 10),
            route_path: null,
            additional_info: additionalInfoSelect.value,
            calibration_factor: MODERN_INDEX_MULTIPLIER,
            notes: null,
          }, false);
        });
      });

      listEl.querySelectorAll(".btn-edit-hist").forEach((btn) => {
        btn.addEventListener("click", () => {
          openEditDialog({ type: "history", id: btn.dataset.id, notes: btn.dataset.note || "" });
        });
      });

      listEl.querySelectorAll(".btn-del-hist").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!currentUser) {
            removeSessionSearchId(btn.dataset.id);
            showToast("Search removed from your session list.", "info");
            loadHistory();
            return;
          }
          try {
            await safeFetchJson(`/api/history/${btn.dataset.id}`, { method: "DELETE", headers: authHeaders() });
            removeSessionSearchId(btn.dataset.id);
            showToast("Search removed.", "info");
            loadHistory();
          } catch (err) {
            showToast(err.message || "Unable to remove search.", "error");
          }
        });
      });
    } catch (err) {
      showToast(err.message || "Unable to load history.", "error");
    }
  }

  async function loadAdminUsers() {
    const listEl = document.getElementById("admin-users-list");
    if (!listEl || !currentUser || currentUser.role !== "Admin") return;
    listEl.innerHTML = '<div class="trip-empty">Loading stakeholder accounts...</div>';
    try {
      const { users } = await safeFetchJson("/api/admin/users", { headers: authHeaders() });
      if (!users.length) {
        listEl.innerHTML = '<div class="trip-empty">No user accounts found.</div>';
        return;
      }
      listEl.innerHTML = users
        .map((u) => `
          <div class="trip-row" style="grid-template-columns:auto 1fr auto;">
            <span class="airline-monogram">${escapeHtml(u.full_name.slice(0, 2).toUpperCase())}</span>
            <div class="trip-main">
              <div class="trip-route-line">
                <span class="trip-route">${escapeHtml(u.full_name)}</span>
                <span class="trip-carrier-label">&middot; ${escapeHtml(u.email)}</span>
              </div>
              <div class="trip-meta">Role: <strong>${escapeHtml(u.role)}</strong> &middot; ${u.is_active !== false ? "Active" : "Disabled"}</div>
            </div>
            <div class="trip-actions">
              <select class="inline-select admin-role-select" data-uid="${u.id}" aria-label="Role for ${escapeHtml(u.email)}">
                <option value="Traveler" ${u.role === "Traveler" ? "selected" : ""}>Traveler</option>
                <option value="Analyst" ${u.role === "Analyst" ? "selected" : ""}>Analyst</option>
                <option value="Admin" ${u.role === "Admin" ? "selected" : ""}>Admin</option>
              </select>
              <button type="button" class="btn-table btn-save-role" data-uid="${u.id}">Save Role</button>
            </div>
          </div>`)
        .join("");

      listEl.querySelectorAll(".btn-save-role").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const uid = btn.dataset.uid;
          const sel = listEl.querySelector(`.admin-role-select[data-uid="${uid}"]`);
          try {
            await safeFetchJson(`/api/admin/users/${uid}/role`, {
              method: "PATCH",
              headers: authHeaders({ "Content-Type": "application/json" }),
              body: JSON.stringify({ role: sel.value }),
            });
            showToast(`Updated role to ${sel.value}.`, "success");
            loadAdminUsers();
          } catch (err) {
            showToast(err.message || "Unable to update role.", "error");
          }
        });
      });
    } catch (err) {
      listEl.innerHTML = `<div class="trip-empty">${escapeHtml(err.message || "Unable to load users.")}</div>`;
    }
  }

  document.getElementById("btn-refresh-admin-users")?.addEventListener("click", loadAdminUsers);

  document.getElementById("admin-add-airline-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!currentUser || currentUser.role !== "Admin") return;
    try {
      const name = document.getElementById("admin-airline-name").value.trim();
      const code = document.getElementById("admin-carrier-code").value.trim().toUpperCase();
      const tier = document.getElementById("admin-airline-tier").value;
      await safeFetchJson("/api/admin/airlines", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ airline_name: name, carrier_code: code, tier }),
      });
      showToast(`Registered carrier ${name} (${code}).`, "success");
      document.getElementById("admin-add-airline-form").reset();
      await loadCatalog();
    } catch (err) {
      showToast(err.message || "Unable to add carrier.", "error");
    }
  });

  document.getElementById("btn-apply-filter")?.addEventListener("click", loadHistory);
  document.getElementById("btn-refresh-history")?.addEventListener("click", loadHistory);
  document.getElementById("btn-refresh-alerts")?.addEventListener("click", loadAlerts);

  document.getElementById("btn-export-csv")?.addEventListener("click", async () => {
    const search = document.getElementById("filter-search").value.trim();
    const airline = document.getElementById("filter-airline").value;
    const myOnlyEl = document.getElementById("filter-my-only");
    const myOnly = currentUser && myOnlyEl ? myOnlyEl.checked : false;
    const params = new URLSearchParams();
    if (search) params.set("search", search);
    if (airline) params.set("airline", airline);
    if (myOnly) params.set("my_only", "true");

    try {
      const resp = await fetch(`/api/history/export?${params.toString()}`, { headers: authHeaders() });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || "Export failed.");
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "farelens_flight_history.csv";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast("Exported search history CSV.", "success");
    } catch (err) {
      showToast(err.message || "Unable to export CSV.", "error");
    }
  });

  // ---- Boot ----
  (async function init() {
    syncPlaceholderStyling();
    await verifySession();
    await loadCatalog();
  })();
});
