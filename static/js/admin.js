const $ = (id) => document.getElementById(id);

async function loadGoogleAccountStatus() {
  try {
    const res = await fetch("/api/me");
    if (!res.ok) return;
    const data = await res.json();
    const infoEl = $("googleUserInfo");
    const loginBtn = $("googleLoginBtn");
    const logoutBtn = $("googleLogoutBtn");
    const keyRow = $("googleApiKeyRow");
    if (!infoEl) return;

    if (!data.google_oauth_enabled) {
      infoEl.textContent = "尚未設定 GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET（請於 .env 設定後重啟）。";
      loginBtn.classList.add("hidden");
      logoutBtn.classList.add("hidden");
      keyRow.classList.add("hidden");
      return;
    }

    if (data.logged_in && data.user) {
      infoEl.innerHTML = `已登入：<strong>${escapeHtml(data.user.name || data.user.email)}</strong>（${escapeHtml(data.user.email)}）${data.user.has_api_key ? ` · 個人 Key：<code>${escapeHtml(data.user.api_key_masked)}</code>` : ""}`;
      loginBtn.classList.add("hidden");
      logoutBtn.classList.remove("hidden");
      keyRow.classList.remove("hidden");
    } else {
      infoEl.textContent = "尚未登入 Google 帳號";
      loginBtn.classList.remove("hidden");
      logoutBtn.classList.add("hidden");
      keyRow.classList.add("hidden");
    }
  } catch {
    // ignore
  }
}

document.addEventListener("DOMContentLoaded", () => {
  loadGoogleAccountStatus();
  if ($("googleLogoutBtn")) {
    $("googleLogoutBtn").addEventListener("click", async () => {
      await fetch("/auth/google/logout", { method: "POST" });
      showToast("已登出 Google 帳號");
      loadGoogleAccountStatus();
    });
  }
  if ($("savePersonalKeyBtn")) {
    $("savePersonalKeyBtn").addEventListener("click", async () => {
      const key = $("personalGeminiKey").value.trim();
      const res = await fetch("/api/me/api-key", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ gemini_api_key: key }),
      });
      if (!res.ok) {
        showToast("儲存失敗，請確認已登入 Google 帳號");
        return;
      }
      $("personalGeminiKey").value = "";
      showToast("個人 Gemini API Key 已儲存");
      loadGoogleAccountStatus();
    });
  }
});

const admState = {
  cards: [],
  notes: [],
  selectedCardIds: new Set(),
  selectedNoteIds: new Set(),
};

function showToast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => el.classList.add("hidden"), 2800);
}

function escapeHtml(text = "") {
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatBytes(bytes) {
  if (!bytes) return "0 KB";
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

async function initAdmin() {
  const authRes = await fetch("/api/auth/status");
  const auth = await authRes.json();

  if (auth.admin_password_set && !auth.is_admin) {
    $("adminAuthGate").classList.remove("hidden");
    $("adminWorkspace").classList.add("hidden");
    $("adminLogoutBtn").classList.add("hidden");
    return;
  }

  $("adminAuthGate").classList.add("hidden");
  $("adminWorkspace").classList.remove("hidden");
  $("adminLogoutBtn").classList.toggle("hidden", !auth.admin_password_set);
  await loadOverview();
}

async function loadOverview() {
  const res = await fetch("/api/admin/overview");
  if (res.status === 401) {
    $("adminAuthGate").classList.remove("hidden");
    $("adminWorkspace").classList.add("hidden");
    return;
  }
  const data = await res.json();

  $("admTotalCards").textContent = data.stats.total_cards;
  $("admTotalNotes").textContent = data.stats.total_notes;
  $("admDbSize").textContent = formatBytes(data.storage.db_bytes);
  $("admUploadsSize").textContent = `${formatBytes(data.storage.uploads_bytes)} (${data.storage.upload_file_count} 張)`;

  $("siteLockCheckbox").checked = Boolean(data.security.site_lock_enabled);
  $("sitePasscodeStatus").textContent = data.security.site_passcode_set ? "（已設定）" : "（尚未設定）";
  $("adminPwStatus").textContent = data.security.admin_password_set ? "（已設定）" : "（尚未設定）";

  $("admGeminiStatus").textContent = data.gemini.configured
    ? `目前已啟用真實辨識（金鑰 ${data.gemini.api_key_masked}，模型 ${data.gemini.model}）`
    : "目前為 Demo 模擬辨識模式（填入 API Key 即可切換為真實辨識）";
  $("admGeminiModel").value = data.gemini.model;

  admState.cards = data.cards || [];
  admState.notes = data.notes || [];
  admState.selectedCardIds.clear();
  admState.selectedNoteIds.clear();

  renderCardsTable();
  renderNotesAdmin();
}

function renderCardsTable() {
  const q = ($("admCardSearch").value || "").trim().toLowerCase();
  const filtered = admState.cards.filter(
    (c) =>
      !q ||
      c.term.toLowerCase().includes(q) ||
      c.meaning_zh.toLowerCase().includes(q) ||
      (c.source_tags || "").toLowerCase().includes(q)
  );

  if (!filtered.length) {
    $("admCardsTableWrap").innerHTML = `<div class="empty-state"><p>沒有符合的單字資料</p></div>`;
    return;
  }

  $("admCardsTableWrap").innerHTML = `
    <table style="width:100%;border-collapse:collapse;font-size:0.86rem;">
      <thead>
        <tr style="border-bottom:1.5px solid var(--border-strong);text-align:left;">
          <th style="padding:8px 6px;">選取</th>
          <th style="padding:8px 6px;">單字 / 片語</th>
          <th style="padding:8px 6px;">中文解釋</th>
          <th style="padding:8px 6px;">分級 / 策略</th>
          <th style="padding:8px 6px;">錯因</th>
          <th style="padding:8px 6px;">來源</th>
          <th style="padding:8px 6px;">錯/忘</th>
        </tr>
      </thead>
      <tbody>
        ${filtered
          .map(
            (c) => `
          <tr style="border-bottom:1px solid var(--border);">
            <td style="padding:8px 6px;">
              <input type="checkbox" ${admState.selectedCardIds.has(c.id) ? "checked" : ""} onchange="toggleAdmCard(${c.id}, this.checked)" />
            </td>
            <td style="padding:8px 6px;font-weight:700;">${escapeHtml(c.term)}</td>
            <td style="padding:8px 6px;">${escapeHtml(c.meaning_zh)}</td>
            <td style="padding:8px 6px;">${escapeHtml([c.ceec_level, c.study_strategy].filter(Boolean).join(" · ") || "未分級")}</td>
            <td style="padding:8px 6px;">${escapeHtml(c.error_reason || "-")}</td>
            <td style="padding:8px 6px;">${escapeHtml(c.source_tags || "-")}</td>
            <td style="padding:8px 6px;">${c.encounter_count}/${c.lapses}</td>
          </tr>`
          )
          .join("")}
      </tbody>
    </table>
  `;
}

window.toggleAdmCard = (id, checked) => {
  if (checked) admState.selectedCardIds.add(id);
  else admState.selectedCardIds.delete(id);
};

function renderNotesAdmin() {
  if (!admState.notes.length) {
    $("admNotesGrid").innerHTML = `<div class="empty-state" style="grid-column:1/-1;"><p>尚無訂正原圖</p></div>`;
    return;
  }
  $("admNotesGrid").innerHTML = admState.notes
    .map(
      (n) => `
      <div class="note-tile">
        <img src="${escapeHtml(n.image_url)}" alt="訂正原圖" />
        <div class="note-tile-info" style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <div>
            <strong>${escapeHtml(n.source_tag)}</strong>
            <div style="color:var(--ink-muted);">${n.card_count} 個單字</div>
          </div>
          <label style="display:flex;align-items:center;gap:4px;cursor:pointer;">
            <input type="checkbox" ${admState.selectedNoteIds.has(n.id) ? "checked" : ""} onchange="toggleAdmNote(${n.id}, this.checked)" />
            <span>刪除</span>
          </label>
        </div>
      </div>`
    )
    .join("");
}

window.toggleAdmNote = (id, checked) => {
  if (checked) admState.selectedNoteIds.add(id);
  else admState.selectedNoteIds.delete(id);
};

$("adminLoginForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const res = await fetch("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password: $("adminLoginPw").value, target: "admin" }),
  });
  if (res.ok) {
    $("adminLoginPw").value = "";
    await initAdmin();
  } else {
    showToast("管理員密碼錯誤");
  }
});

$("adminLogoutBtn").addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST" });
  await initAdmin();
});

$("saveSecurityBtn").addEventListener("click", async () => {
  const payload = {
    site_lock_enabled: $("siteLockCheckbox").checked,
  };
  const sitePw = $("sitePasscodeInput").value.trim();
  const adminPw = $("adminPasswordInput").value.trim();
  if (sitePw) payload.site_passcode = sitePw;
  if (adminPw) payload.admin_password = adminPw;

  const res = await fetch("/api/admin/security", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok) {
    showToast(data.detail || "儲存失敗");
    return;
  }
  $("sitePasscodeInput").value = "";
  $("adminPasswordInput").value = "";
  showToast("安全設定已儲存");
  await initAdmin();
});

$("admEnrichBtn").addEventListener("click", async () => {
  const btn = $("admEnrichBtn");
  btn.disabled = true;
  btn.textContent = "補齊中...";
  try {
    const res = await fetch("/api/cards/enrich-missing", { method: "POST" });
    const data = await res.json();
    showToast(`已補齊 ${data.updated_count} 筆單字分級`);
    await loadOverview();
  } finally {
    btn.disabled = false;
    btn.textContent = "一鍵補齊缺漏大考分級";
  }
});

$("restoreZipBtn").addEventListener("click", async () => {
  const file = $("restoreZipInput").files[0];
  if (!file) {
    showToast("請先選擇 .zip 備份檔");
    return;
  }
  if (!confirm("確定要從此備份檔還原？目前的單字與圖片會被備份內容取代。")) return;

  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch("/api/admin/restore", { method: "POST", body: fd });
  const data = await res.json();
  if (!res.ok) {
    showToast(data.detail || "還原失敗");
    return;
  }
  $("restoreZipInput").value = "";
  showToast(`還原成功！已載入 ${data.stats.total_cards} 筆單字`);
  await loadOverview();
});

$("admSaveGeminiBtn").addEventListener("click", async () => {
  const apiKey = $("admGeminiKey").value.trim();
  const model = $("admGeminiModel").value;
  if (!apiKey) {
    showToast("請先輸入新的 API Key，或點「切為 Demo 模擬模式」");
    return;
  }
  const btn = $("admSaveGeminiBtn");
  btn.disabled = true;
  btn.textContent = "驗證中...";
  try {
    const res = await fetch("/api/settings/gemini", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ api_key: apiKey, model, verify: true }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "驗證失敗");
    $("admGeminiKey").value = "";
    showToast("API 金鑰已更新並驗證成功");
    await loadOverview();
  } catch (err) {
    showToast(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "驗證並套用金鑰";
  }
});

$("admSwitchDemoBtn").addEventListener("click", async () => {
  const res = await fetch("/api/settings/gemini", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ api_key: "", model: $("admGeminiModel").value, verify: false }),
  });
  if (res.ok) {
    showToast("已切為 Demo 模擬模式");
    await loadOverview();
  }
});

$("admCardSearch").addEventListener("input", renderCardsTable);

$("admSelectAllCardsBtn").addEventListener("click", () => {
  if (admState.selectedCardIds.size === admState.cards.length) {
    admState.selectedCardIds.clear();
  } else {
    admState.cards.forEach((c) => admState.selectedCardIds.add(c.id));
  }
  renderCardsTable();
});

$("admDeleteCardsBtn").addEventListener("click", async () => {
  const ids = Array.from(admState.selectedCardIds);
  if (!ids.length) {
    showToast("請先勾選要刪除的單字");
    return;
  }
  if (!confirm(`確定刪除這 ${ids.length} 筆單字？`)) return;
  const res = await fetch("/api/admin/cards/batch-delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids }),
  });
  const data = await res.json();
  showToast(`已刪除 ${data.deleted_count} 筆單字`);
  await loadOverview();
});

$("admDeleteNotesBtn").addEventListener("click", async () => {
  const ids = Array.from(admState.selectedNoteIds);
  if (!ids.length) {
    showToast("請先勾選要刪除的訂正原圖");
    return;
  }
  if (!confirm(`確定刪除這 ${ids.length} 張訂正原圖及其檔案？`)) return;
  const res = await fetch("/api/admin/notes/batch-delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids }),
  });
  const data = await res.json();
  showToast(`已清理 ${data.deleted_count} 張原圖`);
  await loadOverview();
});

initAdmin();
