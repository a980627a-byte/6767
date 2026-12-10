from typing import Literal
from pydantic import BaseModel, Field


ERROR_REASONS = (
    "單字完全不認識",
    "背過但忘記意思",
    "介系詞片語背錯",
    "看錯詞性",
    "長難句結構看不懂",
)


class ExtractedVocabItem(BaseModel):
    term: str = Field(description="英文單字原形或片語，例如 inevitable 或 take into account")
    pos: str = Field(default="", description="詞性縮寫，例如 adj., n., v., phr.")
    phonetic: str = Field(default="", description="KK 或 IPA 音標，例如 /ɪnˈɛvətəbəl/")
    meaning_zh: str = Field(description="繁體中文解釋，優先保留使用者手寫的意思，不足再補充學測常見考義")
    handwritten_note: str = Field(default="", description="從照片手寫註記抓出的補充筆記或錯題原因")
    context_sentence: str = Field(default="", description="考卷或筆記上出現的英文例句")
    cloze_sentence: str = Field(default="", description="將目標單字或片語挖空成 _____ 的克漏字例句")
    synonyms: str = Field(default="", description="常見學測同義或反義字詞，逗號分隔")
    ceec_level: str = Field(
        default="",
        description="大考中心詞彙分級，例如 Level 1-2、Level 3、Level 4、Level 5、Level 6 或 常用片語",
    )
    study_strategy: str = Field(
        default="",
        description="背誦策略：Level 3-4 核心字標「必會拼寫（翻譯/作文）」，Level 5-6 進階字標「閱讀看懂即可」，片語標「熟記介系詞搭配」",
    )
    secondary_meaning: str = Field(
        default="",
        description="熟詞僻義：此單字在學測常考的另一個冷門/進階意思（若無則留空或填常見延伸義）",
    )
    word_family: str = Field(
        default="",
        description="詞性家族變化（名詞/動詞/形容詞/副詞），對應文意選填與混合題考點",
    )
    confusable_words: str = Field(
        default="",
        description="形近或易混淆字對比與區分口訣，例如 adapt（適應）/ adopt（採用）/ adept（熟練的）",
    )
    collocations: str = Field(
        default="",
        description="常用搭配詞，依「英文搭配詞 中文」順序，例如 be exhausted by 因…筋疲力盡 / adapt to 適應",
    )
    is_essay_vocab: bool = Field(
        default=False,
        description="是否為適合用在學測英文作文的高級替換動詞、形容詞、副詞或片語",
    )
    essay_template: str = Field(
        default="",
        description="若適合作文使用，提供一句可直接背誦的中譯英／作文萬用高分句型（含中英文）",
    )
    error_reason: str = Field(
        default="單字完全不認識",
        description="預設錯因標籤，可選：單字完全不認識、背過但忘記意思、介系詞片語背錯、看錯詞性、長難句結構看不懂",
    )


class ExtractionEnvelope(BaseModel):
    summary: str = Field(default="", description="這張訂正照片的主題簡述")
    items: list[ExtractedVocabItem] = Field(default_factory=list)


class ExtractionResponse(BaseModel):
    note_id: int
    image_url: str
    source_tag: str
    extractor_mode: Literal["gemini", "demo"]
    summary: str
    items: list[ExtractedVocabItem]


class SaveCardsRequest(BaseModel):
    note_id: int | None = None
    source_tag: str = "未分類"
    items: list[ExtractedVocabItem]


class CardUpdateRequest(BaseModel):
    term: str | None = None
    pos: str | None = None
    phonetic: str | None = None
    meaning_zh: str | None = None
    handwritten_note: str | None = None
    context_sentence: str | None = None
    cloze_sentence: str | None = None
    synonyms: str | None = None
    ceec_level: str | None = None
    study_strategy: str | None = None
    secondary_meaning: str | None = None
    word_family: str | None = None
    confusable_words: str | None = None
    collocations: str | None = None
    is_essay_vocab: bool | None = None
    essay_template: str | None = None
    error_reason: str | None = None


class ReviewSubmitRequest(BaseModel):
    rating: Literal[1, 2, 3, 4] = Field(
        description="1=忘記(重來), 2=模糊, 3=記得, 4=超熟"
    )


class GeminiSettingsRequest(BaseModel):
    api_key: str = ""
    model: str = "gemini-4-hydrogen"
    verify: bool = True


class LoginRequest(BaseModel):
    password: str = ""
    target: Literal["site", "admin"] = "site"


class AdminSecurityUpdateRequest(BaseModel):
    admin_password: str | None = None
    site_lock_enabled: bool | None = None
    site_passcode: str | None = None


class BatchDeleteRequest(BaseModel):
    ids: list[int] = Field(default_factory=list)
