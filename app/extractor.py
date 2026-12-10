import base64
import hashlib
import re
from typing import Literal

from app.config import settings
from app.models import ExtractedVocabItem, ExtractionEnvelope


EXTRACTION_PROMPT = """你是一位專精台灣高中「學測英文」的筆記整理與考點分析助教。
請仔細觀察這張學測英文考卷、模考題本或筆記照片，並遵守以下規則：
1. **有紅筆標註的單字或片語全部都要抓出來（絕對不可遺漏）**：不論該單字或片語有沒有出現在印刷文章中（包含手寫在空白處、邊欄、題號旁的補充單字），只要有紅筆畫底線、紅筆圈起來、紅筆打勾／打星號、紅筆箭頭、或紅筆手寫的英文／中文翻譯筆記，請務必逐一完整擷取。其他螢光筆或藍筆明顯標記的單字也一併擷取；沒有任何標記的普通印刷單字則不要抓。
2. 若使用者在某字旁邊寫了紅字或手寫中文意思，請將該中文意思經過判斷與整理後，直接作為核心中文解釋放入 `meaning_zh`（例如 `因…筋疲力盡`）；`handwritten_note` 則專門用來補充「這個單字該注意的地方」（例如介系詞搭配、主動/被動用法、文法陷阱或大考常考提醒），不要只重複抄寫紅字中文。
3. 盡量把變形動詞/複數名詞還原為原型（片語保留完整搭配結構，如 `take ... into account`、`attribute A to B`）。
4. `context_sentence` 請從圖片該題目或文章中擷取原句，**並且不管什麼例句都要附上中文翻譯**（格式：`英文例句（中文翻譯）`）；`cloze_sentence` 請將該原句中對應的目標單字/片語替換成 `_____`。
5. **自動補完學測考點網（極重要）**：
   - `ceec_level`：標出大考中心詞彙參考分級（請統一輸出 `Level 1`、`Level 2`、`Level 3`、`Level 4`、`Level 5`、`Level 6` 或 `常用片語`）。
   - `study_strategy`：
     - 若為 `Level 3` 或 `Level 4` 核心字，必須標記為「必須會拼寫（應付中譯英與作文）」。
     - 若為 `Level 5` 或 `Level 6` 進階字，必須標記為「閱讀看懂即可」。
     - 若為 `Level 1` 或 `Level 2`，標記為「基礎必熟」。
     - 若為 `常用片語`，標記為「必須會拼寫與介系詞搭配」。
   - `secondary_meaning`：若此字在學測常考「熟詞僻義」（如 address=處理/演講、harbor=心懷、coin=創造新詞），請務必寫出！
   - `word_family`：列出常用名詞/動詞/形容詞/副詞變化（對應文意選填詞性判斷）。
   - `word_family`：列出詞性家族，請務必依「英文 詞性 中文」順序（例如 `vague (adj.) 模糊的 / vaguely (adv.) 模糊地`）。
   - `confusable_words`：若有形近或易混淆字（如 adapt/adopt/adept），請務必依「英文 詞性 中文」順序列出對比與口訣（例如 `adapt (v.) 適應 vs. adopt (v.) 領養、採用 vs. adept (adj.) 熟練的`）。
   - `collocations`：列出該單字最常見的大考高頻搭配詞（1–3 組），依「英文搭配詞 中文」順序（例如 `be exhausted by 因…筋疲力盡 / adapt to 適應`）。
   - `synonyms`：列出同義字，請務必依「英文 詞性 中文」順序（例如 `adjust (v.) 調整；accommodate (v.) 適應`）。
   - `is_essay_vocab` 與 `essay_template`：若該字適合作文高級替換（如 deteriorate, substantially, attribute...to），設 `is_essay_vocab=true` 並提供一句可直接背誦的英文＋中文萬用句型。
   - `error_reason`：推測或標註最可能的錯因（五選一：`單字完全不認識`、`背過但忘記意思`、`介系詞片語背錯`、`看錯詞性`、`長難句結構看不懂`）。
6. 若圖片中完全沒有手寫標記或無法辨識出英語單字，回傳空陣列 `items: []` 並在 `summary` 說明原因。
"""


DEMO_NOTE_SETS: list[tuple[str, list[ExtractedVocabItem]]] = [
    (
        "Demo 模擬辨識：學測綜合測驗與閱讀筆記（高頻動詞與片語）",
        [
            ExtractedVocabItem(
                term="attribute ... to",
                pos="phr.",
                phonetic="/əˈtrɪbjut ... tu/",
                meaning_zh="把……歸因於……",
                handwritten_note="紅筆圈起；注意主動/被動用法 be attributed to",
                context_sentence="Researchers attribute the sharp decline in bee populations to excessive pesticide use.",
                cloze_sentence="Researchers _____ the sharp decline in bee populations _____ excessive pesticide use.",
                synonyms="ascribe ... to, owe ... to",
                ceec_level="Level 4",
                study_strategy="熟記介系詞搭配（必會拼寫）",
                secondary_meaning="n. 特質、屬性（重音在第一音節 /ˈætrɪbjut/）",
                word_family="v. attribute / n. attribution, attribute",
                confusable_words="attribute A to B（歸因於）vs. contribute to（促成/有助於）vs. distribute（分配）",
                is_essay_vocab=True,
                essay_template="This phenomenon can largely be attributed to the rapid pace of modern life.（這現象很大程度可歸因於現代生活的快節奏。）",
                error_reason="介系詞片語背錯",
            ),
            ExtractedVocabItem(
                term="inevitable",
                pos="adj.",
                phonetic="/ɪnˈɛvətəbəl/",
                meaning_zh="不可避免的；必然發生的",
                handwritten_note="螢光筆標記；文意選填高頻字",
                context_sentence="With rapid urbanization, conflicts between wildlife and humans seem almost inevitable.",
                cloze_sentence="With rapid urbanization, conflicts between wildlife and humans seem almost _____.",
                synonyms="unavoidable, inescapable",
                ceec_level="Level 4",
                study_strategy="必會拼寫（翻譯/作文）",
                secondary_meaning="the inevitable (n.) 必然發生的事",
                word_family="adj. inevitable / adv. inevitably / n. inevitability",
                confusable_words="inevitable（不可避免的）vs. invariable（不變的）",
                is_essay_vocab=True,
                essay_template="With the rise of AI, it is inevitable that traditional jobs will undergo dramatic changes.（隨著 AI 崛起，傳統工作無可避免將經歷劇變。）",
                error_reason="背過但忘記意思",
            ),
            ExtractedVocabItem(
                term="adapt",
                pos="v.",
                phonetic="/əˈdæpt/",
                meaning_zh="適應；改編",
                handwritten_note="常與 to 連用；閱測也常考「小說改編成電影」",
                context_sentence="Students need time to adapt to the demanding schedule of senior high school.",
                cloze_sentence="Students need time to _____ to the demanding schedule of senior high school.",
                synonyms="adjust, accommodate",
                ceec_level="Level 3",
                study_strategy="必會拼寫（翻譯/作文）",
                secondary_meaning="改編（劇本/電影），如 be adapted from a novel",
                word_family="v. adapt / n. adaptation / adj. adaptable",
                confusable_words="adapt（a=適應/改編）vs. adopt（o=領養/採用）vs. adept（e=熟練的）",
                is_essay_vocab=True,
                essay_template="Only those who can adapt swiftly to new environments will thrive in the future.（唯有能迅速適應新環境的人，未來才能茁壯。）",
                error_reason="單字完全不認識",
            ),
        ],
    ),
    (
        "Demo 模擬辨識：學測文意選填與閱讀態度詞彙",
        [
            ExtractedVocabItem(
                term="address",
                pos="v.",
                phonetic="/əˈdrɛs/",
                meaning_zh="處理、設法解決；對……演講",
                handwritten_note="熟詞僻義必考！不是「地址」",
                context_sentence="The government proposed urgent measures to address the severe housing shortage.",
                cloze_sentence="The government proposed urgent measures to _____ the severe housing shortage.",
                synonyms="tackle, handle, cope with",
                ceec_level="Level 3",
                study_strategy="必會拼寫（翻譯/作文）",
                secondary_meaning="v. 處理（問題）/ 演講 / 稱呼（熟詞僻義高頻冠軍）",
                word_family="v./n. address / adj. addressable",
                confusable_words="address the issue（解決問題）vs. dress（穿衣/包紮傷口）",
                is_essay_vocab=True,
                essay_template="Effective policies must be implemented immediately to address climate change.（必須立即實施有效政策以因應氣候變遷。）",
                error_reason="背過但忘記意思",
            ),
            ExtractedVocabItem(
                term="deteriorate",
                pos="v.",
                phonetic="/dɪˈtɪriəˌret/",
                meaning_zh="惡化；變壞",
                handwritten_note="作文替換 get worse 的高級動詞",
                context_sentence="If left untreated, air quality in metropolitan areas will continue to deteriorate.",
                cloze_sentence="If left untreated, air quality in metropolitan areas will continue to _____.",
                synonyms="worsen, decline, degenerate",
                ceec_level="Level 5",
                study_strategy="閱讀看懂即可（作文加分字）",
                secondary_meaning="（關係、健康、局勢）逐漸衰退",
                word_family="v. deteriorate / n. deterioration",
                confusable_words="deteriorate（惡化）vs. determine（決定）vs. deter（威懾阻止）",
                is_essay_vocab=True,
                essay_template="Without proper sleep, teenagers' physical and mental health tends to deteriorate rapidly.（若缺乏適當睡眠，青少年身心健康往往會迅速惡化。）",
                error_reason="單字完全不認識",
            ),
            ExtractedVocabItem(
                term="substantially",
                pos="adv.",
                phonetic="/səbˈstænʃəli/",
                meaning_zh="大幅地；實質上",
                handwritten_note="作文替換 very much / a lot",
                context_sentence="Solar panel costs have dropped substantially over the past decade.",
                cloze_sentence="Solar panel costs have dropped _____ over the past decade.",
                synonyms="significantly, considerably, dramatically",
                ceec_level="Level 4",
                study_strategy="必會拼寫（翻譯/作文）",
                secondary_meaning="大致上、基本上（= essentially）",
                word_family="adv. substantially / adj. substantial / n. substance",
                confusable_words="substantial（大量的/實質的）vs. substitute（替代品）",
                is_essay_vocab=True,
                essay_template="Reading extensively can substantially broaden our horizons and critical thinking.（廣泛閱讀能大幅拓展我們的視野與思辨能力。）",
                error_reason="看錯詞性",
            ),
        ],
    ),
]


def normalize_ceec_strategy(ceec_level: str, study_strategy: str) -> tuple[str, str]:
    """Normalize CEEC level label and enforce canonical GSAT study strategy."""
    lvl_raw = (ceec_level or "").strip()
    upper = lvl_raw.upper()

    if "6" in upper:
        return "Level 6", "閱讀看懂即可"
    if "5" in upper:
        return "Level 5", "閱讀看懂即可"
    if "4" in upper:
        return "Level 4", "必須會拼寫（應付中譯英與作文）"
    if "3" in upper:
        return "Level 3", "必須會拼寫（應付中譯英與作文）"
    if "2" in upper:
        return "Level 2", "基礎必熟"
    if "1" in upper:
        return "Level 1", "基礎必熟"
    if "片語" in lvl_raw or "PHR" in upper:
        return "常用片語", "必須會拼寫與介系詞搭配"
    return lvl_raw, (study_strategy or "").strip()


def ensure_cloze_sentence(term: str, context_sentence: str, cloze_sentence: str) -> str:
    if cloze_sentence.strip() and "_____" in cloze_sentence:
        return cloze_sentence.strip()
    if not context_sentence.strip():
        return ""
    clean_term = term.replace("...", " ").strip()
    if not clean_term:
        return context_sentence
    pattern = re.compile(re.escape(clean_term), re.IGNORECASE)
    if pattern.search(context_sentence):
        return pattern.sub("_____", context_sentence, count=1)
    return context_sentence


def extract_vocab_demo(image_bytes: bytes, source_tag: str, custom_hint: str) -> ExtractionEnvelope:
    digest = hashlib.sha256(image_bytes).digest()
    set_idx = digest[0] % len(DEMO_NOTE_SETS)
    summary, items = DEMO_NOTE_SETS[set_idx]
    hint_suffix = f"（備註條件：{custom_hint}）" if custom_hint.strip() else ""
    return ExtractionEnvelope(
        summary=f"{summary}｜來源：{source_tag}{hint_suffix}",
        items=[item.model_copy() for item in items],
    )


def _candidate_models(preferred: str) -> list[str]:
    candidates = [
        preferred,
        "gemini-3.5-flash-lite",
        "gemini-4-hydrogen",
        "gemini-4-neon",
    ]
    seen: list[str] = []
    for model in candidates:
        if model and model not in seen:
            seen.append(model)
    return seen


def _is_transient_capacity_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        token in msg
        for token in ("503", "service_unavailable", "high demand", "429", "resource_exhausted")
    )


def extract_vocab_with_gemini(
    image_bytes: bytes,
    mime_type: str,
    source_tag: str,
    custom_hint: str,
    api_key: str,
    model_name: str,
) -> ExtractionEnvelope:
    from google import genai

    client = genai.Client(api_key=api_key, http_options={"timeout": 45_000})
    prompt_parts = [EXTRACTION_PROMPT]
    if source_tag.strip():
        prompt_parts.append(f"考卷／筆記來源標籤：{source_tag.strip()}")
    if custom_hint.strip():
        prompt_parts.append(f"使用者額外指定條件：{custom_hint.strip()}")

    image_b64 = base64.b64encode(image_bytes).decode("utf-8")
    last_exc: Exception | None = None
    interaction = None

    for candidate in _candidate_models(model_name):
        try:
            interaction = client.interactions.create(
                model=candidate,
                input=[
                    {"type": "text", "text": "\n".join(prompt_parts)},
                    {
                        "type": "image",
                        "data": image_b64,
                        "mime_type": mime_type,
                    },
                ],
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": ExtractionEnvelope.model_json_schema(),
                },
                store=False,
            )
            break
        except Exception as exc:
            last_exc = exc
            if _is_transient_capacity_error(exc):
                continue
            raise

    if interaction is None:
        if last_exc is not None:
            raise last_exc
        return ExtractionEnvelope(summary="AI 暫時無法回應，請稍後再試。", items=[])

    if not interaction.output_text:
        return ExtractionEnvelope(summary="AI 未回傳內容，請重試或確認照片清晰度。", items=[])

    parsed = ExtractionEnvelope.model_validate_json(interaction.output_text)
    normalized_items: list[ExtractedVocabItem] = []
    for item in parsed.items:
        item.cloze_sentence = ensure_cloze_sentence(
            item.term, item.context_sentence, item.cloze_sentence
        )
        item.ceec_level, item.study_strategy = normalize_ceec_strategy(
            item.ceec_level, item.study_strategy
        )
        normalized_items.append(item)
    parsed.items = normalized_items
    return parsed


def extract_vocab_from_image(
    *,
    image_bytes: bytes,
    mime_type: str,
    source_tag: str = "未分類",
    custom_hint: str = "",
    force_demo: bool = False,
) -> tuple[Literal["gemini", "demo"], ExtractionEnvelope]:
    api_key = settings.gemini_api_key.strip()
    if force_demo or not api_key:
        return "demo", extract_vocab_demo(image_bytes, source_tag, custom_hint)

    envelope = extract_vocab_with_gemini(
        image_bytes=image_bytes,
        mime_type=mime_type,
        source_tag=source_tag,
        custom_hint=custom_hint,
        api_key=api_key,
        model_name=settings.gemini_model,
    )
    return "gemini", envelope


def verify_gemini_connection(api_key: str, model_name: str) -> str:
    """Perform a minimal text interaction to confirm the API key and model work."""
    from google import genai

    client = genai.Client(api_key=api_key.strip(), http_options={"timeout": 30_000})
    interaction = client.interactions.create(
        model=model_name,
        input="Reply with exactly OK.",
        store=False,
    )
    return (interaction.output_text or "OK").strip()


class EnrichedCardMeta(ExtractedVocabItem):
    pass


class EnrichBatchEnvelope(ExtractionEnvelope):
    pass


def enrich_vocab_terms(terms: list[dict]) -> list[ExtractedVocabItem]:
    """Fill CEEC level, study strategy, and GSAT insights for existing cards."""
    if not terms:
        return []
    api_key = settings.gemini_api_key.strip()
    if not api_key:
        return []

    from google import genai
    import json

    client = genai.Client(api_key=api_key, http_options={"timeout": 45_000})
    prompt = (
        "你是一位台灣高中學測英文教師。請為以下單字/片語補齊：\n"
        "1. `ceec_level`（Level 1 ~ Level 6 或 常用片語）\n"
        "2. `study_strategy`（Level 3-4 填「必須會拼寫（應付中譯英與作文）」；Level 5-6 填「閱讀看懂即可」）\n"
        "3. `secondary_meaning`（熟詞僻義，若無則留空）\n"
        "4. `word_family`（詞性家族）\n"
        "5. `confusable_words`（形近/易混淆字對比口訣，若無則留空）\n"
        "6. `is_essay_vocab` 與 `essay_template`（若適合作文高級替換則提供例句）\n"
        "7. 請完整保留原本的 `term`、`pos`、`phonetic`、`meaning_zh`、`handwritten_note`、`context_sentence`、`cloze_sentence`、`synonyms`。\n\n"
        f"待補齊清單：\n{json.dumps(terms, ensure_ascii=False)}"
    )

    interaction = None
    for candidate in _candidate_models(settings.gemini_model):
        try:
            interaction = client.interactions.create(
                model=candidate,
                input=prompt,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": EnrichBatchEnvelope.model_json_schema(),
                },
                store=False,
            )
            break
        except Exception as exc:
            if _is_transient_capacity_error(exc):
                continue
            raise

    if not interaction or not interaction.output_text:
        return []

    parsed = EnrichBatchEnvelope.model_validate_json(interaction.output_text)
    for item in parsed.items:
        item.ceec_level, item.study_strategy = normalize_ceec_strategy(
            item.ceec_level, item.study_strategy
        )
    return parsed.items
