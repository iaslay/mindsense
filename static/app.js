const els = {
  userIdInput: document.querySelector("#userIdInput"),
  loadUserBtn: document.querySelector("#loadUserBtn"),
  connectionStatus: document.querySelector("#connectionStatus"),
  messageList: document.querySelector("#messageList"),
  chatForm: document.querySelector("#chatForm"),
  messageInput: document.querySelector("#messageInput"),
  sendBtn: document.querySelector("#sendBtn"),
  loadingText: document.querySelector("#loadingText"),
  totalScore: document.querySelector("#totalScore"),
  severityBadge: document.querySelector("#severityBadge"),
  dimensionList: document.querySelector("#dimensionList"),
  diaryBtn: document.querySelector("#diaryBtn"),
  diaryBox: document.querySelector("#diaryBox"),
  copyDiaryBtn: document.querySelector("#copyDiaryBtn"),
  refreshProfileBtn: document.querySelector("#refreshProfileBtn"),
  profileSummary: document.querySelector("#profileSummary"),
  profileJson: document.querySelector("#profileJson"),
  debugToggle: document.querySelector("#debugToggle"),
  debugBox: document.querySelector("#debugBox"),
  resetBtn: document.querySelector("#resetBtn"),
  riskCard: document.querySelector("#riskCard"),
};

const state = {
  userId: localStorage.getItem("mindsense_user_id") || "web_default",
  history: [],
  report: null,
  profile: null,
  profileSummary: null,
  lastStrategy: null,
  profileUpdateInflight: false,
  loading: false,
};

const severityMap = {
  Minimal: "轻微或无明显",
  Mild: "轻度",
  Moderate: "中度",
  "Moderately severe": "中重度",
  Severe: "重度",
  Unknown: "未知",
};

function setStatus(text, type = "") {
  els.connectionStatus.textContent = text;
  els.connectionStatus.className = `status ${type}`.trim();
}

async function api(path, options = {}) {
  const resp = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    throw new Error(data.detail || "请求失败");
  }
  return data;
}

function setLoading(loading) {
  state.loading = loading;
  els.sendBtn.disabled = loading;
  els.diaryBtn.disabled = loading;
  els.loadUserBtn.disabled = loading;
  els.loadingText.classList.toggle("hidden", !loading);
}

function applySnapshot(snapshot) {
  state.userId = snapshot.user_id || state.userId;
  state.history = snapshot.history || [];
  state.report = snapshot.report || state.report;
  state.lastStrategy = snapshot.last_strategy || null;
  state.profileUpdateInflight = Boolean(snapshot.profile_update_inflight);
  if (snapshot.profile_summary) state.profileSummary = snapshot.profile_summary;
  localStorage.setItem("mindsense_user_id", state.userId);
  els.userIdInput.value = state.userId;
  renderAll();
}

function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function renderMessages() {
  if (!state.history.length) {
    els.messageList.innerHTML = `
      <div class="empty-state">
        <div class="avatar">🌿</div>
        <h2>今天想从哪里聊起？</h2>
        <p>可以说说最近的状态、睡眠、压力，或者任何让你挂念的事。</p>
      </div>`;
    return;
  }

  els.messageList.innerHTML = state.history.map((msg) => `
    <div class="message ${msg.role === "user" ? "user" : "assistant"}">
      <div class="bubble">${escapeHtml(msg.content)}</div>
    </div>
  `).join("");
  els.messageList.scrollTop = els.messageList.scrollHeight;
}

function renderReport() {
  const report = state.report || { total: 0, severity: "Unknown", scores: {}, evidence: {}, dimensions: {} };
  els.totalScore.textContent = report.total ?? 0;
  els.severityBadge.textContent = severityMap[report.severity] || report.severity || "未估计";

  const dimensions = report.dimensions || {};
  const scores = report.scores || {};
  const evidence = report.evidence || {};
  const keys = Object.keys(dimensions).length ? Object.keys(dimensions) : ["q1", "q2", "q3", "q4", "q5", "q6", "q7", "q8", "q9"];

  els.dimensionList.innerHTML = keys.map((key) => {
    const score = scores[key];
    const value = Number.isInteger(score) ? score : null;
    const width = value === null ? 0 : Math.max(0, Math.min(100, (value / 3) * 100));
    const ev = Array.isArray(evidence[key]) ? evidence[key].join("；") : "";
    return `
      <div class="dimension-item">
        <div class="dimension-head">
          <strong>${escapeHtml(key)} · ${escapeHtml(dimensions[key] || "待估计")}</strong>
          <span>${value === null ? "未估计" : `${value} 分`}</span>
        </div>
        <div class="bar"><span style="width:${width}%"></span></div>
        ${ev ? `<p class="evidence">依据：${escapeHtml(ev)}</p>` : ""}
      </div>`;
  }).join("");
}

function flattenProfile(profile) {
  const rows = [];
  const labels = {
    nickname: "称呼", age_range: "年龄段", gender: "性别", occupation: "职业",
    introversion: "性格", expression_style: "表达风格", preferred_response: "期望回应",
    family: "家庭", social: "社交", current_events: "近期事件",
    long_term_mood: "长期情绪", pressure_sources: "压力源", coping_styles: "应对方式", interests: "兴趣爱好",
  };

  for (const section of ["demographics", "personality", "life_context", "psychological"]) {
    const data = profile?.[section] || {};
    for (const [key, value] of Object.entries(data)) {
      if (value && typeof value === "object" && "value" in value && value.value) {
        rows.push(`${labels[key] || key}：${value.value}`);
      } else if (value && typeof value === "object" && Array.isArray(value.items) && value.items.length) {
        rows.push(`${labels[key] || key}：${value.items.map((item) => item.value).filter(Boolean).join("、")}`);
      }
    }
  }
  return rows;
}

function renderProfile() {
  const profile = state.profile;
  if (!profile) {
    const summary = state.profileSummary;
    els.profileSummary.innerHTML = summary
      ? `画像版本：v${escapeHtml(summary.profile_version)}<br>最近更新：${escapeHtml(summary.last_updated_at || "暂无")}`
      : "暂无画像摘要";
    return;
  }

  const rows = flattenProfile(profile);
  els.profileSummary.innerHTML = `
    <div>画像版本：v${escapeHtml(profile.profile_version ?? 0)}</div>
    <div>最近更新：${escapeHtml(profile.last_updated_at || "暂无")}</div>
    ${rows.length ? `<hr>${rows.slice(0, 6).map((row) => `<div>${escapeHtml(row)}</div>`).join("")}` : "<div>画像仍在逐步形成中。</div>"}
  `;
  els.profileJson.textContent = JSON.stringify(profile, null, 2);
}

function renderDebug() {
  const payload = {
    user_id: state.userId,
    profile_update_inflight: state.profileUpdateInflight,
    last_strategy: state.lastStrategy,
    report: state.report,
  };
  els.debugBox.textContent = JSON.stringify(payload, null, 2);
  els.debugBox.classList.toggle("hidden", !els.debugToggle.checked);
}

function renderAll() {
  renderMessages();
  renderReport();
  renderProfile();
  renderDebug();
}

async function loadSession() {
  const userId = els.userIdInput.value.trim() || "web_default";
  setLoading(true);
  try {
    const data = await api("/api/session", {
      method: "POST",
      body: JSON.stringify({ user_id: userId }),
    });
    applySnapshot(data);
    await refreshProfile();
    setStatus("已连接", "ok");
  } catch (err) {
    setStatus(err.message, "error");
  } finally {
    setLoading(false);
  }
}

async function sendMessage(event) {
  event.preventDefault();
  const message = els.messageInput.value.trim();
  if (!message || state.loading) return;

  els.messageInput.value = "";
  els.riskCard.classList.add("hidden");
  setLoading(true);
  try {
    const data = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({ user_id: state.userId, message }),
    });
    applySnapshot(data);
    els.riskCard.classList.toggle("hidden", !data.high_risk);
    setStatus("已连接", "ok");
  } catch (err) {
    setStatus(err.message, "error");
    state.history.push({ role: "user", content: message });
    state.history.push({ role: "assistant", content: `抱歉，这次回复生成失败：${err.message}` });
    renderMessages();
  } finally {
    setLoading(false);
    els.messageInput.focus();
  }
}

async function generateDiary() {
  setLoading(true);
  try {
    const data = await api("/api/diary", {
      method: "POST",
      body: JSON.stringify({ user_id: state.userId }),
    });
    els.diaryBox.textContent = data.diary || "暂无日记内容";
    setStatus("日记已生成", "ok");
  } catch (err) {
    setStatus(err.message, "error");
  } finally {
    setLoading(false);
  }
}

async function refreshProfile() {
  try {
    const data = await api(`/api/profile?user_id=${encodeURIComponent(state.userId)}`);
    state.profile = data.profile;
    state.profileSummary = data.summary;
    renderProfile();
    renderDebug();
  } catch (err) {
    setStatus(err.message, "error");
  }
}

async function resetSession() {
  if (!confirm("确定清空当前会话记录和量表进度吗？本地画像文件不会删除。")) return;
  setLoading(true);
  try {
    const data = await api("/api/session/reset", {
      method: "POST",
      body: JSON.stringify({ user_id: state.userId }),
    });
    state.profile = null;
    els.diaryBox.textContent = "聊一会儿后，可以在这里生成今日情绪日记。";
    els.riskCard.classList.add("hidden");
    applySnapshot(data);
    await refreshProfile();
  } catch (err) {
    setStatus(err.message, "error");
  } finally {
    setLoading(false);
  }
}

els.loadUserBtn.addEventListener("click", loadSession);
els.chatForm.addEventListener("submit", sendMessage);
els.diaryBtn.addEventListener("click", generateDiary);
els.refreshProfileBtn.addEventListener("click", refreshProfile);
els.debugToggle.addEventListener("change", renderDebug);
els.resetBtn.addEventListener("click", resetSession);
els.copyDiaryBtn.addEventListener("click", async () => {
  await navigator.clipboard.writeText(els.diaryBox.textContent || "");
  setStatus("日记已复制", "ok");
});
els.messageInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    els.chatForm.requestSubmit();
  }
});

els.userIdInput.value = state.userId;
renderAll();
loadSession();
