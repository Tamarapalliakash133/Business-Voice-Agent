import React, { useEffect, useMemo, useState } from "react";

const API_URL = (import.meta.env.VITE_API_URL || "").replace(/\/+$/, "");

function resolveUrl(url) {
  if (!url) return "";
  if (url.startsWith("http://") || url.startsWith("https://")) return url;
  return `${API_URL}${url}`;
}

function formatDuration(seconds) {
  if (!seconds) return "0s";
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return mins > 0 ? `${mins}m ${secs}s` : `${secs}s`;
}

function initials(name = "?") {
  return name
    .split(" ")
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0].toUpperCase())
    .join("") || "?";
}

const AVATAR_TONES = [
  { bg: "#eff6ff", fg: "#1d4ed8" },
  { bg: "#ecfdf5", fg: "#047857" },
  { bg: "#f1f5f9", fg: "#334155" },
  { bg: "#fffbeb", fg: "#b45309" },
];

function avatarTone(name = "") {
  let sum = 0;
  for (let i = 0; i < name.length; i++) sum += name.charCodeAt(i);
  return AVATAR_TONES[sum % AVATAR_TONES.length];
}

export default function App() {
  const [token, setToken] = useState(localStorage.getItem("token") || "");
  const [user, setUser] = useState(null);
  const [authMode, setAuthMode] = useState("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [companyName, setCompanyName] = useState("");

  const [campaigns, setCampaigns] = useState([]);
  const [selectedId, setSelectedId] = useState(null);
  const [dashboard, setDashboard] = useState(null);

  const [showNewModal, setShowNewModal] = useState(false);
  const [showTestCallModal, setShowTestCallModal] = useState(false);
  const [showCsvModal, setShowCsvModal] = useState(false);
  const [showAuthModal, setShowAuthModal] = useState(false);
  const [authError, setAuthError] = useState("");
  const [activeLead, setActiveLead] = useState(null);

  const [newName, setNewName] = useState("");
  const [newScript, setNewScript] = useState(
    "Qualify the lead, explain how our AI voice agent automates outbound sales, and offer a quick demo."
  );
  const [newProductInfo, setNewProductInfo] = useState(
    "Our AI Voice Platform calls leads automatically, qualifies interest, and books demos in real time."
  );
  const [newBookingLink, setNewBookingLink] = useState("https://cal.com/your-team/demo");
  const [newConcurrency, setNewConcurrency] = useState(5);

  const [testName, setTestName] = useState("");
  const [testPhone, setTestPhone] = useState("");
  const [csvFile, setCsvFile] = useState(null);
  const [toast, setToast] = useState("");
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState("all");
  const [mobileNavOpen, setMobileNavOpen] = useState(false);

  const headers = token ? { Authorization: `Bearer ${token}` } : {};

  async function loadUserAndCampaigns() {
    if (!token) return;
    const meRes = await fetch(`${API_URL}/api/auth/me`, { headers });
    if (!meRes.ok) {
      logout();
      return;
    }
    setUser(await meRes.json());
    const cRes = await fetch(`${API_URL}/api/campaigns`, { headers });
    if (cRes.ok) {
      const list = await cRes.json();
      setCampaigns(list);
      if (list.length === 0) {
        setSelectedId(null);
        setDashboard(null);
      } else if (!list.some((c) => c.id === selectedId)) {
        setSelectedId(list[0].id);
      }
    }
  }

  async function loadDashboard(id) {
    if (!id || !token) return;
    const res = await fetch(`${API_URL}/api/campaigns/${id}/dashboard`, { headers });
    if (res.ok) setDashboard(await res.json());
  }

  useEffect(() => {
    loadUserAndCampaigns();
  }, [token]);

  useEffect(() => {
    loadDashboard(selectedId);
  }, [selectedId, token]);

  // Auto-refresh every 5s when campaign is running
  useEffect(() => {
    if (!selectedId || dashboard?.campaign?.status !== "running") return;
    const timer = setInterval(() => loadDashboard(selectedId), 5000);
    return () => clearInterval(timer);
  }, [selectedId, dashboard?.campaign?.status]);

  function logout() {
    localStorage.removeItem("token");
    setToken("");
    setUser(null);
    setCampaigns([]);
    setSelectedId(null);
    setDashboard(null);
  }

  async function handleAuth(e) {
    e.preventDefault();
    setAuthError("");
    const endpoint = authMode === "login" ? "/api/auth/login" : "/api/auth/register";
    const body = authMode === "login" ? { email, password } : { email, password, company_name: companyName };
    const res = await fetch(`${API_URL}${endpoint}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) {
      setAuthError(data.detail || "Authentication failed");
      return;
    }
    localStorage.setItem("token", data.access_token);
    setToken(data.access_token);
    setShowAuthModal(false);
    setAuthError("");
    setToast("");
  }

  function requireAuth(action) {
    if (!token) {
      setAuthError("");
      setShowAuthModal(true);
      return;
    }
    action();
  }

  async function handleCreateCampaign(e) {
    e.preventDefault();
    const res = await fetch(`${API_URL}/api/campaigns`, {
      method: "POST",
      headers: { ...headers, "Content-Type": "application/json" },
      body: JSON.stringify({
        name: newName,
        script: newScript,
        product_info: newProductInfo,
        booking_link: newBookingLink,
        max_concurrency: Number(newConcurrency) || 5,
      }),
    });
    if (res.ok) {
      const c = await res.json();
      setNewName("");
      setShowNewModal(false);
      await loadUserAndCampaigns();
      setSelectedId(c.id);
      setToast(`Campaign "${c.name}" created.`);
    }
  }

  async function handleCsvUpload(e) {
    e.preventDefault();
    if (!csvFile || !selectedId) return;
    const form = new FormData();
    form.append("file", csvFile);
    const res = await fetch(`${API_URL}/api/campaigns/${selectedId}/upload-csv`, {
      method: "POST",
      headers,
      body: form,
    });
    const data = await res.json();
    if (res.ok) {
      setShowCsvModal(false);
      setCsvFile(null);
      setToast(`Uploaded ${data.created} leads (${data.dnc_blocked} DNC skipped).`);
      loadDashboard(selectedId);
      loadUserAndCampaigns();
    }
  }

  async function handleTestCall(e) {
    e.preventDefault();
    if (!selectedId) return;
    const res = await fetch(`${API_URL}/api/campaigns/${selectedId}/test-call`, {
      method: "POST",
      headers: { ...headers, "Content-Type": "application/json" },
      body: JSON.stringify({ name: testName, phone: testPhone, details: {} }),
    });
    const data = await res.json();
    if (res.ok) {
      setShowTestCallModal(false);
      setTestName("");
      setTestPhone("");
      setToast(`Test call queued for ${testPhone} (Lead #${data.lead_id}).`);
      loadDashboard(selectedId);
    } else {
      setToast(data.detail || "Failed to queue test call");
    }
  }

  async function toggleCampaign(action) {
    if (!selectedId) return;
    const res = await fetch(`${API_URL}/api/campaigns/${selectedId}/${action}`, {
      method: "POST",
      headers,
    });
    const data = await res.json();
    if (!res.ok) {
      setToast(data.detail || "Action failed");
      return;
    }
    setToast(`Campaign ${action === "start" ? "started" : "paused"}.`);
    loadDashboard(selectedId);
    loadUserAndCampaigns();
  }

  const filteredLeads = useMemo(() => {
    const rows = dashboard?.leads || [];
    return rows.filter((l) => {
      const q = search.trim().toLowerCase();
      const matchesSearch =
        !q || l.name.toLowerCase().includes(q) || l.phone.toLowerCase().includes(q);
      if (!matchesSearch) return false;
      if (filter === "all") return true;
      if (filter === "interested") return ["high", "medium"].includes(l.analysis?.interest_level);
      if (filter === "demo") return Boolean(l.analysis?.wants_demo);
      if (filter === "buy") return Boolean(l.analysis?.ready_to_buy);
      if (filter === "retry") return ["no_answer", "busy", "failed"].includes(l.status);
      return l.status === filter;
    });
  }, [dashboard, search, filter]);

  const currentLead = useMemo(() => {
    if (!activeLead) return null;
    const fresh = (dashboard?.leads || []).find((l) => l.id === activeLead.id);
    return fresh || activeLead;
  }, [activeLead, dashboard]);

  const total = dashboard?.metrics?.total_leads || 0;
  const interestedPct = total ? Math.round(((dashboard?.metrics?.interested || 0) / total) * 100) : 0;

  return (
    <>
      <div className="mobile-bar">
        <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
          <div className="logo-box" style={{ width: 30, height: 30, fontSize: 13 }}>V</div>
          <span style={{ fontWeight: 700, fontSize: 15 }}>VoxPulse AI</span>
        </div>
        <button className="btn ghost btn-sm" onClick={() => setMobileNavOpen((v) => !v)}>
          {mobileNavOpen ? "Close" : "Menu"}
        </button>
      </div>

      {mobileNavOpen && (
        <div
          className="backdrop"
          style={{ zIndex: 65 }}
          onClick={() => setMobileNavOpen(false)}
        />
      )}

      <div className="app-shell">
        {/* Sidebar */}
        <aside className={`sidebar ${mobileNavOpen ? "open" : ""}`}>
        <div>
          <div className="sidebar-brand">
            <div className="logo-box">V</div>
            <div>
              <div style={{ fontWeight: 700, fontSize: 15 }}>VoxPulse AI</div>
              <div style={{ fontSize: 11, color: "var(--text-muted)" }}>Sarvam + Gemini 2.5</div>
            </div>
          </div>

          <button
            className="btn"
            style={{ width: "100%", marginBottom: 12 }}
            onClick={() => {
              setMobileNavOpen(false);
              requireAuth(() => setShowNewModal(true));
            }}
          >
            + New Campaign
          </button>

          <div className="sidebar-section-title">Campaigns ({campaigns.length})</div>
          <div className="campaign-list">
            {campaigns.map((c) => (
              <button
                key={c.id}
                className={`campaign-item ${c.id === selectedId ? "active" : ""}`}
                onClick={() => {
                  setSelectedId(c.id);
                  setActiveLead(null);
                  setMobileNavOpen(false);
                }}
              >
                <div style={{ minWidth: 0 }}>
                  <div className="campaign-name" style={{ fontWeight: 600, fontSize: 13, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                    {c.name}
                  </div>
                  <div style={{ fontSize: 11, color: "var(--text-muted)" }}>{c.lead_count} leads</div>
                </div>
                <span className={`badge ${c.status}`}>{c.status}</span>
              </button>
            ))}
          </div>
        </div>

        <div style={{ borderTop: "1px solid var(--border)", paddingTop: 14 }}>
          {token ? (
            <>
              <div style={{ fontSize: 13, fontWeight: 600 }}>{user?.company_name || "Workspace"}</div>
              <div style={{ fontSize: 12, color: "var(--text-muted)", marginBottom: 10 }}>{user?.email}</div>
              <button className="btn ghost" style={{ width: "100%", justifyContent: "center" }} onClick={logout}>
                Sign Out
              </button>
            </>
          ) : (
            <>
              <div style={{ fontSize: 13, fontWeight: 600 }}>Guest Preview</div>
              <div style={{ fontSize: 12, color: "var(--text-muted)", marginBottom: 10 }}>
                Sign in to create & run campaigns
              </div>
              <button
                className="btn"
                style={{ width: "100%", justifyContent: "center" }}
                onClick={() => {
                  setAuthError("");
                  setShowAuthModal(true);
                }}
              >
                Sign In / Register
              </button>
            </>
          )}
        </div>
      </aside>

      {/* Main Content */}
      <main className="main-area">
        {currentLead ? (
          <>
            {/* Complete Lead Dashboard */}
            <div className="header-bar">
              <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
                <button className="btn ghost" onClick={() => setActiveLead(null)}>
                  ← Back to Campaign
                </button>
                <div
                  className="avatar"
                  style={{
                    background: avatarTone(currentLead.name).bg,
                    color: avatarTone(currentLead.name).fg,
                    width: 40,
                    height: 40,
                    fontSize: 14,
                  }}
                >
                  {initials(currentLead.name)}
                </div>
                <div>
                  <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                    <h1 className="page-title">{currentLead.name}</h1>
                    <span className={`badge ${currentLead.status}`}>
                      {currentLead.status.replace("_", " ")}
                    </span>
                  </div>
                  <div className="mono" style={{ fontSize: 13, color: "var(--text-muted)", marginTop: 2 }}>
                    {currentLead.phone} • Lead #{currentLead.id}
                    {currentLead.call_id ? ` • Call #${currentLead.call_id}` : ""}
                  </div>
                </div>
              </div>
              <div className="header-actions">
                {currentLead.recording_url && (
                  <a
                    className="btn ghost"
                    href={resolveUrl(currentLead.recording_url)}
                    target="_blank"
                    rel="noreferrer"
                    style={{ textDecoration: "none" }}
                  >
                    Download Audio
                  </a>
                )}
              </div>
            </div>

            {/* Lead KPIs */}
            <div className="kpi-grid">
              <div className="card kpi-card">
                <div className="kpi-top">
                  <span>Call Status</span>
                  <span className="kpi-tag info mono">{currentLead.attempts}/3 tries</span>
                </div>
                <div className="kpi-value" style={{ fontSize: 22, textTransform: "capitalize" }}>
                  {currentLead.status.replace("_", " ")}
                </div>
                <div className="kpi-sub">
                  {currentLead.next_attempt_at
                    ? `Next retry: ${new Date(currentLead.next_attempt_at).toLocaleString()}`
                    : "No pending retry scheduled"}
                </div>
              </div>

              <div className="card kpi-card">
                <div className="kpi-top">
                  <span>Interest Level</span>
                  <span className="kpi-tag success">AI Scored</span>
                </div>
                <div className="kpi-value" style={{ fontSize: 22, textTransform: "capitalize" }}>
                  {currentLead.analysis?.interest_level || "Pending"}
                </div>
                <div className="kpi-sub">Evaluated by Gemini 2.5 Flash</div>
              </div>

              <div className="card kpi-card">
                <div className="kpi-top">
                  <span>Call Duration</span>
                  <span className="kpi-tag">Audio</span>
                </div>
                <div className="kpi-value" style={{ fontSize: 22 }}>
                  {formatDuration(currentLead.duration_seconds)}
                </div>
                <div className="kpi-sub">
                  {currentLead.recording_url ? "Recording available" : "No recording yet"}
                </div>
              </div>

              <div className="card kpi-card">
                <div className="kpi-top">
                  <span>Buying Signals</span>
                  <span className="kpi-tag warn">Intent</span>
                </div>
                <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 12 }}>
                  {currentLead.analysis?.wants_demo && <span className="badge medium">Wants Demo</span>}
                  {currentLead.analysis?.ready_to_buy && <span className="badge high">Ready to Buy</span>}
                  {!currentLead.analysis?.wants_demo && !currentLead.analysis?.ready_to_buy && (
                    <span style={{ fontSize: 13.5, fontWeight: 600, color: "var(--text-muted)" }}>None detected</span>
                  )}
                </div>
                <div className="kpi-sub">Demo & purchase intent flags</div>
              </div>
            </div>

            {/* Lead Details Grid: Left (Recording + Analysis + Metadata), Right (Transcript) */}
            <div className="lead-dash-grid">
              <div style={{ display: "flex", flexDirection: "column", gap: 18 }}>
                {/* Recording Card */}
                <div className="card">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
                    <h3 style={{ margin: 0, fontSize: 15 }}>Call Recording</h3>
                    <span className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
                      {formatDuration(currentLead.duration_seconds)}
                    </span>
                  </div>
                  {currentLead.recording_url ? (
                    <audio controls src={resolveUrl(currentLead.recording_url)} style={{ width: "100%" }} />
                  ) : (
                    <div className="empty-box">
                      No recording available for this lead yet. Recordings appear automatically after the call completes.
                    </div>
                  )}
                </div>

                {/* AI Post-Call Analysis Card */}
                <div className="card">
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12 }}>
                    <h3 style={{ margin: 0, fontSize: 15 }}>Gemini 2.5 Flash Post-Call Analysis</h3>
                    {currentLead.analysis?.interest_level && (
                      <span className={`badge ${currentLead.analysis.interest_level}`}>
                        {currentLead.analysis.interest_level} interest
                      </span>
                    )}
                  </div>
                  <p style={{ margin: "0 0 14px", fontSize: 14, color: "var(--text)", lineHeight: 1.6 }}>
                    {currentLead.analysis?.summary || "No AI summary generated yet. Once the call completes, Gemini 2.5 Flash will summarize the conversation, objections, and next steps."}
                  </p>
                  <div className="meta-grid">
                    <div className="meta-item">
                      <div className="meta-label">Wants Demo</div>
                      <div className="meta-value">{currentLead.analysis?.wants_demo ? "Yes" : "No"}</div>
                    </div>
                    <div className="meta-item">
                      <div className="meta-label">Ready to Buy</div>
                      <div className="meta-value">{currentLead.analysis?.ready_to_buy ? "Yes" : "No"}</div>
                    </div>
                    <div className="meta-item">
                      <div className="meta-label">Attempts Used</div>
                      <div className="meta-value mono">{currentLead.attempts} / 3</div>
                    </div>
                    <div className="meta-item">
                      <div className="meta-label">Campaign</div>
                      <div className="meta-value">{dashboard?.campaign?.name || "—"}</div>
                    </div>
                  </div>
                </div>
              </div>

              {/* Full Conversation Transcript */}
              <div className="card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <h3 style={{ margin: 0, fontSize: 15 }}>Conversation Transcript</h3>
                  <span className="mono" style={{ fontSize: 12, color: "var(--text-muted)" }}>
                    {(currentLead.transcript || []).length} messages
                  </span>
                </div>
                {(!currentLead.transcript || currentLead.transcript.length === 0) ? (
                  <div className="empty-box">
                    No transcript recorded yet.
                  </div>
                ) : (
                  <div style={{ display: "flex", flexDirection: "column", gap: 10, maxHeight: 520, overflowY: "auto", paddingRight: 4 }}>
                    {currentLead.transcript.map((t, idx) => (
                      <div key={idx} className={`bubble ${t.role}`}>
                        <div style={{ fontSize: 11, fontWeight: 700, marginBottom: 4, opacity: 0.75 }}>
                          {t.role === "assistant" ? "VoxPulse AI" : currentLead.name}
                        </div>
                        {t.text}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </div>
          </>
        ) : (
          <>
            <div className="header-bar">
          <div>
            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <h1 className="page-title">
                {dashboard?.campaign?.name || "Select or Create a Campaign"}
              </h1>
              {dashboard?.campaign && (
                <span className={`badge ${dashboard.campaign.status}`}>
                  {dashboard.campaign.status === "running" && <span className="pulse-dot" />}
                  {dashboard.campaign.status}
                </span>
              )}
            </div>
            <div style={{ fontSize: 13, color: "var(--text-muted)", marginTop: 4 }}>
              Real-time voice qualification • Concurrency limit: {dashboard?.campaign?.max_concurrency || 5}
            </div>
          </div>

          <div className="header-actions">
            {!token && (
              <button
                className="btn"
                onClick={() => {
                  setAuthError("");
                  setShowAuthModal(true);
                }}
              >
                Sign In / Register
              </button>
            )}
            <button
              className="btn ghost"
              onClick={() => requireAuth(() => setShowTestCallModal(true))}
              disabled={Boolean(token && !selectedId)}
            >
              Test Call
            </button>
            <button
              className="btn ghost"
              onClick={() => requireAuth(() => setShowCsvModal(true))}
              disabled={Boolean(token && !selectedId)}
            >
              Upload CSV
            </button>
            {dashboard?.campaign?.status === "running" ? (
              <button className="btn amber" onClick={() => requireAuth(() => toggleCampaign("pause"))}>
                Pause Campaign
              </button>
            ) : (
              <button
                className="btn emerald"
                onClick={() => requireAuth(() => toggleCampaign("start"))}
                disabled={Boolean(token && !selectedId)}
              >
                Start Campaign
              </button>
            )}
          </div>
        </div>

        {toast && (
          <div className="toast">
            <span>{toast}</span>
            <button className="btn ghost" style={{ padding: "4px 10px" }} onClick={() => setToast("")}>
              Dismiss
            </button>
          </div>
        )}

        {!dashboard ? (
          <div className="card" style={{ textAlign: "center", padding: 48 }}>
            <h3 style={{ marginTop: 0 }}>Launch your first AI voice campaign</h3>
            <p style={{ color: "var(--text-muted)", maxWidth: 440, margin: "0 auto 20px" }}>
              Create a campaign with your sales script and product brief, upload a CSV of leads, and let
              Gemini 2.5 Flash + Sarvam AI qualify every prospect automatically.
            </p>
            <button className="btn" onClick={() => requireAuth(() => setShowNewModal(true))}>
              + Create Campaign
            </button>
          </div>
        ) : (
          <>
            {/* KPIs */}
            <div className="kpi-grid">
              <div className="card kpi-card">
                <div className="kpi-top">
                  <span>Total Leads</span>
                  <span className="kpi-tag info mono">{dashboard.metrics.completed} done</span>
                </div>
                <div className="kpi-value">{dashboard.metrics.total_leads}</div>
                <div className="kpi-sub">Queued & processed contacts</div>
              </div>
              <div className="card kpi-card">
                <div className="kpi-top">
                  <span>Interested</span>
                  <span className="kpi-tag success">{interestedPct}%</span>
                </div>
                <div className="kpi-value">{dashboard.metrics.interested}</div>
                <div className="kpi-sub">High or medium buying intent</div>
              </div>
              <div className="card kpi-card">
                <div className="kpi-top">
                  <span>Wants Demo</span>
                  <span className="kpi-tag">Hot</span>
                </div>
                <div className="kpi-value">{dashboard.metrics.wants_demo}</div>
                <div className="kpi-sub">Requested live product walkthrough</div>
              </div>
              <div className="card kpi-card">
                <div className="kpi-top">
                  <span>Ready to Buy</span>
                  <span className="kpi-tag warn">Priority</span>
                </div>
                <div className="kpi-value">{dashboard.metrics.ready_to_buy}</div>
                <div className="kpi-sub">Ready for immediate closing</div>
              </div>
            </div>

            {/* Table Card */}
            <div className="card">
              <div className="toolbar">
                <div className="chip-row">
                  {[
                    ["all", "All Leads"],
                    ["interested", "Interested"],
                    ["demo", "Wants Demo"],
                    ["buy", "Ready to Buy"],
                    ["retry", "Retries"],
                    ["completed", "Completed"],
                  ].map(([key, label]) => (
                    <button
                      key={key}
                      className={`chip ${filter === key ? "active" : ""}`}
                      onClick={() => setFilter(key)}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <div style={{ width: 240 }}>
                  <input
                    style={{ marginBottom: 0 }}
                    placeholder="Search name or phone..."
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                </div>
              </div>

              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Lead</th>
                      <th>Phone</th>
                      <th>Status</th>
                      <th>Attempts</th>
                      <th>Interest</th>
                      <th>Signals</th>
                      <th>Duration</th>
                      <th>Dashboard</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filteredLeads.length === 0 ? (
                      <tr>
                        <td colSpan={8} style={{ textAlign: "center", padding: 32, color: "var(--text-muted)" }}>
                          No leads match this filter. Upload a CSV or trigger a single test call to begin.
                        </td>
                      </tr>
                    ) : (
                      filteredLeads.map((l) => (
                        <tr key={l.id} className="clickable-row" onClick={() => setActiveLead(l)}>
                          <td>
                            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                              <div
                                className="avatar"
                                style={{
                                  background: avatarTone(l.name).bg,
                                  color: avatarTone(l.name).fg,
                                }}
                              >
                                {initials(l.name)}
                              </div>
                              <span style={{ fontWeight: 600 }}>{l.name}</span>
                            </div>
                          </td>
                          <td className="mono">{l.phone}</td>
                          <td><span className={`badge ${l.status}`}>{l.status.replace("_", " ")}</span></td>
                          <td className="mono">{l.attempts}/3</td>
                          <td>
                            {l.analysis?.interest_level ? (
                              <span className={`badge ${l.analysis.interest_level}`}>
                                {l.analysis.interest_level}
                              </span>
                            ) : (
                              <span style={{ color: "var(--text-muted)" }}>—</span>
                            )}
                          </td>
                          <td>
                            <div style={{ display: "flex", gap: 4 }}>
                              {l.analysis?.wants_demo && <span className="badge medium">Demo</span>}
                              {l.analysis?.ready_to_buy && <span className="badge high">Buy</span>}
                              {!l.analysis?.wants_demo && !l.analysis?.ready_to_buy && (
                                <span style={{ color: "var(--text-muted)" }}>—</span>
                              )}
                            </div>
                          </td>
                          <td className="mono" style={{ color: "var(--text-muted)" }}>
                            {l.duration_seconds ? formatDuration(l.duration_seconds) : "—"}
                          </td>
                          <td>
                            <button
                              className="btn ghost btn-sm"
                              onClick={(e) => {
                                e.stopPropagation();
                                setActiveLead(l);
                              }}
                            >
                              View →
                            </button>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </>
        )}
          </>
        )}
      </main>

      {/* Auth Modal (shown when guest tries to use an action or clicks Sign In) */}
      {showAuthModal && !token && (
        <div className="backdrop" onClick={() => setShowAuthModal(false)}>
          <div className="auth-card" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <div className="brand-pill" style={{ marginBottom: 0 }}>
                <span className="pulse-dot" /> VoxPulse AI
              </div>
              <button
                type="button"
                className="btn ghost"
                style={{ padding: "4px 10px" }}
                onClick={() => setShowAuthModal(false)}
              >
                Close
              </button>
            </div>
            <h2 style={{ margin: "14px 0 6px" }}>
              {authMode === "login" ? "Sign in to continue" : "Create your workspace"}
            </h2>
            <p style={{ margin: "0 0 22px", color: "var(--text-muted)", fontSize: 14 }}>
              AI outbound voice calling powered by Sarvam AI & Gemini 2.5 Flash
            </p>
            <form onSubmit={handleAuth}>
              <label>Work Email</label>
              <input
                type="email"
                placeholder="you@company.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
              <label>Password</label>
              <input
                type="password"
                placeholder="••••••••"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
              {authMode === "register" && (
                <>
                  <label>Company Name</label>
                  <input
                    placeholder="Acme Inc."
                    value={companyName}
                    onChange={(e) => setCompanyName(e.target.value)}
                  />
                </>
              )}
              <button className="btn" type="submit" style={{ width: "100%", justifyContent: "center", padding: 11 }}>
                {authMode === "login" ? "Sign In to Command Center" : "Create Workspace"}
              </button>
            </form>
            {authError && <p style={{ color: "var(--rose)", fontSize: 13, marginTop: 12 }}>{authError}</p>}
            <button
              type="button"
              className="btn ghost"
              style={{ width: "100%", justifyContent: "center", marginTop: 12 }}
              onClick={() => {
                setAuthError("");
                setAuthMode(authMode === "login" ? "register" : "login");
              }}
            >
              {authMode === "login" ? "New here? Create an account" : "Already have an account? Sign In"}
            </button>
          </div>
        </div>
      )}

      {/* New Campaign Modal */}
      {showNewModal && (
        <div className="backdrop" onClick={() => setShowNewModal(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <h3>Create Voice Campaign</h3>
              <button type="button" className="btn ghost btn-sm" onClick={() => setShowNewModal(false)}>
                Close
              </button>
            </div>
            <form onSubmit={handleCreateCampaign}>
              <label>Campaign Name</label>
              <input value={newName} onChange={(e) => setNewName(e.target.value)} required placeholder="Q1 Outbound Sales" />
              <label>Agent Script & Goal</label>
              <textarea rows={3} value={newScript} onChange={(e) => setNewScript(e.target.value)} required />
              <label>Product Info (Used by Live Demo tool)</label>
              <textarea rows={2} value={newProductInfo} onChange={(e) => setNewProductInfo(e.target.value)} />
              <div style={{ display: "grid", gridTemplateColumns: "2fr 1fr", gap: 12 }}>
                <div>
                  <label>Booking Link (SMS / WhatsApp)</label>
                  <input value={newBookingLink} onChange={(e) => setNewBookingLink(e.target.value)} />
                </div>
                <div>
                  <label>Max Concurrency</label>
                  <input type="number" min={1} max={50} value={newConcurrency} onChange={(e) => setNewConcurrency(e.target.value)} />
                </div>
              </div>
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
                <button type="button" className="btn ghost" onClick={() => setShowNewModal(false)}>Cancel</button>
                <button type="submit" className="btn">Create Campaign</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* CSV Upload Modal */}
      {showCsvModal && (
        <div className="backdrop" onClick={() => setShowCsvModal(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <h3>Upload Leads CSV</h3>
              <button type="button" className="btn ghost btn-sm" onClick={() => setShowCsvModal(false)}>
                Close
              </button>
            </div>
            <p style={{ fontSize: 13, color: "var(--text-muted)" }}>
              Expected columns: <span className="mono">name, phone, details</span>. Do-Not-Call numbers are filtered automatically.
            </p>
            <form onSubmit={handleCsvUpload}>
              <input type="file" accept=".csv" onChange={(e) => setCsvFile(e.target.files[0])} required />
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
                <button type="button" className="btn ghost" onClick={() => setShowCsvModal(false)}>Cancel</button>
                <button type="submit" className="btn" disabled={!csvFile}>Upload & Queue</button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Single Test Call Modal */}
      {showTestCallModal && (
        <div className="backdrop" onClick={() => setShowTestCallModal(false)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-header">
              <h3>Trigger Single Test Call</h3>
              <button type="button" className="btn ghost btn-sm" onClick={() => setShowTestCallModal(false)}>
                Close
              </button>
            </div>
            <form onSubmit={handleTestCall}>
              <label>Recipient Name</label>
              <input value={testName} onChange={(e) => setTestName(e.target.value)} required placeholder="Akash" />
              <label>Phone Number (E.164)</label>
              <input className="mono" value={testPhone} onChange={(e) => setTestPhone(e.target.value)} required placeholder="+919876543210" />
              <div style={{ display: "flex", justifyContent: "flex-end", gap: 10 }}>
                <button type="button" className="btn ghost" onClick={() => setShowTestCallModal(false)}>Cancel</button>
                <button type="submit" className="btn emerald">Place Test Call</button>
              </div>
            </form>
          </div>
        </div>
      )}

      </div>
    </>
  );
}
