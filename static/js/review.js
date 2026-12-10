const $ = (id) => document.getElementById(id);

const FAMILIARITY_LABELS = {
  1: "忘記",
  2: "模糊",
  3: "記得",
  4: "超熟",
};

const state = {
  cards: [],
  currentIndex: 0,
  isRevealed: false,
  markedRatings: {},
};

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function showToast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), 2600);
}

function strategyStampHtml(ceecLevel, studyStrategy) {
  if (studyStrategy === "spell") {
    return `<span class="stamp stamp-spell">L${ceecLevel || "?"} 拼寫</span>`;
  }
  if (studyStrategy === "read") {
    return `<span class="stamp stamp-read">L${ceecLevel || "?"} 閱讀</span>`;
  }
  return `<span class="stamp stamp-neutral">未分級</span>`;
}

function speakEnglish(text) {
  if (!("speechSynthesis" in window)) {
    showToast("此瀏覽器不支援語音朗讀");
    return;
  }
  window.speechSynthesis.cancel();
  const utter = new SpeechSynthesisUtterance(text);
  utter.lang = "en-US";
  utter.rate = 0.92;
  window.speechSynthesis.speak(utter);
}

async function loadTags() {
  try {
    const res = await fetch("/api/stats");
    if (!res.ok) return;
    const stats = await res.json();
    const select = $("reviewTagFilter");
    const current = select.value;
    const tags = stats.source_tags || [];
    select.innerHTML =
      `<option value="">全部來源</option>` +
      tags.map((t) => `<option value="${escapeHtml(t)}">${escapeHtml(t)}</option>`).join("");
    select.value = current;
  } catch {
    // ignore
  }
}

async function loadReviewCards() {
  const tag = $("reviewTagFilter").value;
  const famFilter = $("reviewFamiliarityFilter").value;
  const params = new URLSearchParams();
  if (tag) params.set("source_tag", tag);

  const res = await fetch(`/api/cards?${params.toString()}`);
  const data = await res.json();
  let cards = data.cards || [];

  if (famFilter === "unmarked") {
    cards = cards.filter((c) => !c.last_reviewed_at && !state.markedRatings[c.id]);
  } else if (famFilter === "marked") {
    cards = cards.filter((c) => Boolean(c.last_reviewed_at) || Boolean(state.markedRatings[c.id]));
  }

  for (let i = cards.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [cards[i], cards[j]] = [cards[j], cards[i]];
  }

  state.cards = cards;
  state.currentIndex = 0;
  state.isRevealed = false;
  renderReviewStage();
}

function renderReviewStage() {
  const stage = $("reviewStage");
  if (!state.cards.length || state.currentIndex >= state.cards.length) {
    stage.innerHTML = `
      <div class="card review-card empty-state">
        <p>${state.cards.length === 0 ? "目前沒有符合條件的單字" : "本輪單字已全部瀏覽完畢"}</p>
        <span>可調整上方篩選條件，或點擊「重新整理」再複習一次。</span>
        <div style="margin-top:14px;">
          <button class="btn btn-primary btn-sm" type="button" onclick="restartReview()">重新開始本輪</button>
        </div>
      </div>`;
    return;
  }

  const card = state.cards[state.currentIndex];
  const hasNotes = card.notes && card.notes.length > 0;
  const sessionRating = state.markedRatings[card.id];
  const familiarityBadge = sessionRating
    ? `<span class="stamp stamp-basic">熟悉度：${escapeHtml(FAMILIARITY_LABELS[sessionRating])}</span>`
    : card.last_reviewed_at
    ? `<span class="stamp stamp-neutral">已標記過</span>`
    : `<span class="stamp stamp-neutral">尚未標記</span>`;

  stage.innerHTML = `
    <div class="card review-card">
      <div class="review-meta-row">
        <div style="display:flex;gap:6px;flex-wrap:wrap;">
          <span class="stamp stamp-basic">${state.currentIndex + 1} / ${state.cards.length}</span>
          ${familiarityBadge}
          ${strategyStampHtml(card.ceec_level, card.study_strategy)}
          ${card.is_essay_vocab ? `<span class="stamp stamp-essay">作文可用</span>` : ""}
          ${card.error_reason ? `<span class="stamp stamp-neutral">${escapeHtml(card.error_reason)}</span>` : ""}
          ${card.encounter_count >= 2 ? `<span class="stamp stamp-spell">錯 ${card.encounter_count} 次</span>` : ""}
        </div>
        <div style="display:flex;gap:6px;">
          <button class="btn btn-sm btn-outline" type="button" onclick="speakCardTerm()">發音</button>
          ${hasNotes ? `<button class="btn btn-sm btn-outline" type="button" onclick="openCurrentNoteModal()">看訂正原圖</button>` : ""}
        </div>
      </div>

      <div class="flashcard-front">
        <h2 class="term-title">${escapeHtml(card.term)}</h2>
        <div class="term-sub">${escapeHtml([card.pos, card.phonetic].filter(Boolean).join(" "))}</div>
      </div>

      ${
        !state.isRevealed
          ? `<button id="revealAnswerBtn" class="btn btn-primary btn-block btn-lg" type="button" onclick="revealAnswer()">顯示解答與筆記（空白鍵）</button>`
          : `
        <div class="answer-box">
          <p class="meaning-zh">${escapeHtml(card.term)} — ${escapeHtml(card.meaning_zh)}</p>
          ${card.secondary_meaning ? `<div class="detail-block mark-yellow"><strong>熟詞僻義：</strong>${escapeHtml(card.secondary_meaning)}</div>` : ""}
          ${
            card.word_family
              ? `<div class="detail-block">
                   <strong>詞性家族：</strong>${escapeHtml(card.word_family)}
                   <button class="btn btn-sm btn-outline" style="margin-left:6px;" type="button" onclick="speakCardField('word_family')">朗讀</button>
                 </div>`
              : ""
          }
          ${
            card.confusable_words
              ? `<div class="detail-block mark-red">
                   <strong>易混淆字對比：</strong>${escapeHtml(card.confusable_words)}
                   <button class="btn btn-sm btn-outline" style="margin-left:6px;" type="button" onclick="speakCardField('confusable_words')">朗讀</button>
                 </div>`
              : ""
          }
          ${card.handwritten_note ? `<div class="detail-block"><strong>筆記補充：</strong>${escapeHtml(card.handwritten_note)}</div>` : ""}
          ${
            card.context_sentence
              ? `<div class="detail-block">
                   <strong>原題例句：</strong>${escapeHtml(card.context_sentence)}
                   <button class="btn btn-sm btn-outline" style="margin-left:6px;" type="button" onclick="speakCardSentence()">朗讀</button>
                 </div>`
              : ""
          }
          ${
            card.essay_template
              ? `<div class="detail-block mark-green">
                   <strong>作文萬用句型：</strong>${escapeHtml(card.essay_template)}
                   <button class="btn btn-sm btn-outline" style="margin-left:6px;" type="button" onclick="speakCardEssay()">朗讀</button>
                 </div>`
              : ""
          }
          ${
            card.synonyms
              ? `<div class="detail-block">
                   <strong>同義字：</strong>${escapeHtml(card.synonyms)}
                   <button class="btn btn-sm btn-outline" style="margin-left:6px;" type="button" onclick="speakCardField('synonyms')">朗讀</button>
                 </div>`
              : ""
          }

          <div class="rating-grid">
            <button class="rate-btn rate-1" type="button" onclick="submitCardRating(1)">1. 忘記</button>
            <button class="rate-btn rate-2" type="button" onclick="submitCardRating(2)">2. 模糊</button>
            <button class="rate-btn rate-3" type="button" onclick="submitCardRating(3)">3. 記得</button>
            <button class="rate-btn rate-4" type="button" onclick="submitCardRating(4)">4. 超熟</button>
          </div>
        </div>
      `
      }
    </div>
  `;
}

window.restartReview = () => {
  state.currentIndex = 0;
  state.isRevealed = false;
  renderReviewStage();
};

window.speakCardTerm = () => {
  const card = state.cards[state.currentIndex];
  if (card) speakEnglish(card.term);
};

window.speakCardField = (field) => {
  const card = state.cards[state.currentIndex];
  if (!card || !card[field]) return;
  const englishMatches = String(card[field]).match(/[A-Za-z][A-Za-z\s'-]*/g);
  const text = englishMatches ? englishMatches.join(", ") : card[field];
  speakEnglish(text);
};

window.speakCardSentence = () => {
  const card = state.cards[state.currentIndex];
  if (card && card.context_sentence) speakEnglish(card.context_sentence);
};

window.speakCardEssay = () => {
  const card = state.cards[state.currentIndex];
  if (card && card.essay_template) {
    const englishPart = card.essay_template.split("（")[0];
    speakEnglish(englishPart);
  }
};

window.revealAnswer = () => {
  state.isRevealed = true;
  renderReviewStage();
};

window.submitCardRating = async (rating) => {
  const card = state.cards[state.currentIndex];
  if (!card) return;
  const res = await fetch(`/api/cards/${card.id}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rating }),
  });
  if (!res.ok) {
    showToast("標記失敗，請稍後再試");
    return;
  }
  state.markedRatings[card.id] = rating;
  card.last_reviewed_at = new Date().toISOString();
  showToast(`已標記「${FAMILIARITY_LABELS[rating]}」`);
  state.currentIndex += 1;
  state.isRevealed = false;
  renderReviewStage();
};

window.openCurrentNoteModal = () => {
  const card = state.cards[state.currentIndex];
  if (!card || !card.notes || !card.notes.length) return;
  const note = card.notes[0];
  $("noteModalTitle").textContent = `${card.term} — 訂正原圖`;
  $("noteModalImg").src = note.image_url;
  $("noteModalMeta").textContent = `來源：${note.source_tag || "未分類"}`;
  $("noteModal").classList.remove("hidden");
};

function closeNoteModal() {
  $("noteModal").classList.add("hidden");
}

function setupKeyboardShortcuts() {
  document.addEventListener("keydown", (e) => {
    if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
    if (e.code === "Space" && !state.isRevealed && state.cards[state.currentIndex]) {
      e.preventDefault();
      window.revealAnswer();
      return;
    }
    if (state.isRevealed && ["1", "2", "3", "4"].includes(e.key)) {
      e.preventDefault();
      window.submitCardRating(Number(e.key));
    }
  });
}

document.addEventListener("DOMContentLoaded", async () => {
  $("reviewTagFilter").addEventListener("change", loadReviewCards);
  $("reviewFamiliarityFilter").addEventListener("change", loadReviewCards);
  $("reloadReviewBtn").addEventListener("click", loadReviewCards);
  $("closeNoteModalBtn").addEventListener("click", closeNoteModal);
  $("closeNoteModalBackdrop").addEventListener("click", closeNoteModal);
  setupKeyboardShortcuts();
  await loadTags();
  await loadReviewCards();
});
