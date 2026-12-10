from io import BytesIO
from fastapi.testclient import TestClient
from PIL import Image

from app.config import settings
from app.database import init_db
import pytest
from app.main import app


@pytest.fixture(autouse=True)
def _disable_google_oauth_in_tests(monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "")
    monkeypatch.setattr(settings, "google_client_secret", "")


def make_test_image_bytes(color=(255, 255, 255)) -> bytes:
    img = Image.new("RGB", (320, 200), color=color)
    buf = BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def test_full_extract_save_merge_and_review_flow(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "gemini_api_key", "")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    init_db(settings.db_path)

    client = TestClient(app)

    status_res = client.get("/api/status")
    assert status_res.status_code == 200
    assert status_res.json()["extractor_mode"] == "demo"

    # Upload first photo and extract in demo mode
    img1 = make_test_image_bytes((240, 240, 240))
    extract_res = client.post(
        "/api/notes/extract",
        files={"file": ("exam1.jpg", img1, "image/jpeg")},
        data={"source_tag": "113學測", "custom_hint": "紅筆圈選"},
    )
    assert extract_res.status_code == 200
    extracted = extract_res.json()
    assert extracted["extractor_mode"] == "demo"
    assert len(extracted["items"]) >= 2

    # Save extracted cards
    save_res = client.post(
        "/api/cards/batch",
        json={
            "note_id": extracted["note_id"],
            "source_tag": "113學測",
            "items": extracted["items"],
        },
    )
    assert save_res.status_code == 200
    assert save_res.json()["created_count"] == len(extracted["items"])
    assert save_res.json()["merged_count"] == 0

    # Save duplicate term from another tag -> merges and increments encounter_count
    first_item = extracted["items"][0]
    merge_res = client.post(
        "/api/cards/batch",
        json={
            "note_id": extracted["note_id"],
            "source_tag": "北模二",
            "items": [first_item],
        },
    )
    assert merge_res.status_code == 200
    assert merge_res.json()["merged_count"] == 1

    # Check due cards & linked note image
    due_res = client.get("/api/cards/due")
    assert due_res.status_code == 200
    due_cards = due_res.json()["cards"]
    assert len(due_cards) == len(extracted["items"])
    assert due_cards[0]["encounter_count"] == 2
    assert len(due_cards[0]["notes"]) == 1

    # Verify uploaded image endpoint works
    img_res = client.get(due_cards[0]["notes"][0]["image_url"])
    assert img_res.status_code == 200

    # Submit a "Good" review (rating=3)
    card_id = due_cards[0]["id"]
    rev_res = client.post(f"/api/cards/{card_id}/review", json={"rating": 3})
    assert rev_res.status_code == 200
    assert rev_res.json()["card"]["repetitions"] == 1
    assert rev_res.json()["stats"]["reviewed_today"] == 1


def test_update_gemini_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "env_path", tmp_path / ".env")
    monkeypatch.setattr(settings, "gemini_api_key", "")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    init_db(settings.db_path)

    called = {}

    def fake_verify(api_key: str, model_name: str) -> str:
        called["api_key"] = api_key
        called["model_name"] = model_name
        return "OK"

    monkeypatch.setattr("app.main.verify_gemini_connection", fake_verify)

    client = TestClient(app)
    res = client.post(
        "/api/settings/gemini",
        json={"api_key": "AIzaSyTestKey123456", "model": "gemini-4-hydrogen", "verify": True},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["gemini_configured"] is True
    assert body["extractor_mode"] == "gemini"
    assert body["api_key_masked"] == "AIza...3456"
    assert called["api_key"] == "AIzaSyTestKey123456"
    assert (tmp_path / ".env").exists()

    # Clear back to demo mode
    clear_res = client.post(
        "/api/settings/gemini",
        json={"api_key": "", "model": "gemini-4-hydrogen", "verify": False},
    )
    assert clear_res.status_code == 200
    assert clear_res.json()["extractor_mode"] == "demo"


def test_candidate_model_fallback_order():
    from app.extractor import _candidate_models, _is_transient_capacity_error

    assert _candidate_models("gemini-4-hydrogen")[0] == "gemini-4-hydrogen"
    assert "gemini-3.5-flash-lite" in _candidate_models("gemini-4-hydrogen")
    assert _is_transient_capacity_error(RuntimeError("Error code: 503 service_unavailable"))
    assert not _is_transient_capacity_error(RuntimeError("401 unauthorized"))


def test_weakness_analytics_cheat_sheet_and_essay_filter(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "gemini_api_key", "")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    init_db(settings.db_path)

    client = TestClient(app)
    items = [
        {
            "term": "deteriorate",
            "pos": "v.",
            "meaning_zh": "惡化",
            "ceec_level": "Level 5",
            "study_strategy": "閱讀看懂即可",
            "secondary_meaning": "逐漸衰退",
            "word_family": "v. deteriorate / n. deterioration",
            "confusable_words": "deteriorate vs. determine",
            "is_essay_vocab": True,
            "essay_template": "Air quality may deteriorate.",
            "error_reason": "單字完全不認識",
        },
        {
            "term": "comply with",
            "pos": "phr.",
            "meaning_zh": "遵守",
            "ceec_level": "Level 4",
            "study_strategy": "熟記介系詞搭配",
            "is_essay_vocab": False,
            "error_reason": "介系詞片語背錯",
        },
    ]
    save_res = client.post(
        "/api/cards/batch",
        json={"note_id": None, "source_tag": "北模二", "items": items},
    )
    assert save_res.status_code == 200
    saved_ids = save_res.json()["saved_ids"]

    # Record a lapse on comply with so it ranks first in cheat sheet
    rev_res = client.post(f"/api/cards/{saved_ids[1]}/review", json={"rating": 1})
    assert rev_res.status_code == 200

    # Filter essay vocab
    essay_res = client.get("/api/cards?filter_mode=essay")
    assert essay_res.status_code == 200
    assert [c["term"] for c in essay_res.json()["cards"]] == ["deteriorate"]

    # Filter by error_reason
    err_res = client.get("/api/cards?error_reason=介系詞片語背錯")
    assert err_res.status_code == 200
    assert [c["term"] for c in err_res.json()["cards"]] == ["comply with"]

    # Weakness analytics
    weak_res = client.get("/api/analytics/weakness")
    assert weak_res.status_code == 200
    weak = weak_res.json()
    assert weak["total_cards"] == 2
    assert weak["stubborn_cards"][0]["term"] == "comply with"

    # Cheat sheet top 30
    cheat_res = client.get("/api/cheat-sheet?limit=30")
    assert cheat_res.status_code == 200
    cheat = cheat_res.json()
    assert cheat["count"] == 2
    assert cheat["cards"][0]["term"] == "comply with"


def test_db_migration_adds_missing_columns(tmp_path):
    import sqlite3

    legacy_db = tmp_path / "legacy.db"
    with sqlite3.connect(str(legacy_db)) as conn:
        conn.execute(
            """
            CREATE TABLE cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                term TEXT NOT NULL,
                normalized_term TEXT NOT NULL UNIQUE,
                pos TEXT NOT NULL DEFAULT '',
                phonetic TEXT NOT NULL DEFAULT '',
                meaning_zh TEXT NOT NULL,
                handwritten_note TEXT NOT NULL DEFAULT '',
                context_sentence TEXT NOT NULL DEFAULT '',
                cloze_sentence TEXT NOT NULL DEFAULT '',
                synonyms TEXT NOT NULL DEFAULT '',
                source_tags TEXT NOT NULL DEFAULT '',
                encounter_count INTEGER NOT NULL DEFAULT 1,
                repetitions INTEGER NOT NULL DEFAULT 0,
                interval_days REAL NOT NULL DEFAULT 0,
                ease_factor REAL NOT NULL DEFAULT 2.5,
                lapses INTEGER NOT NULL DEFAULT 0,
                due_at TEXT NOT NULL,
                last_reviewed_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
    init_db(legacy_db)
    with sqlite3.connect(str(legacy_db)) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(cards)").fetchall()}
    assert "ceec_level" in cols
    assert "error_reason" in cols
    assert "is_essay_vocab" in cols


def test_normalize_ceec_strategy_rules():
    from app.extractor import normalize_ceec_strategy

    assert normalize_ceec_strategy("Level 3", "") == ("Level 3", "必須會拼寫（應付中譯英與作文）")
    assert normalize_ceec_strategy("level 4", "任意") == ("Level 4", "必須會拼寫（應付中譯英與作文）")
    assert normalize_ceec_strategy("Level 5", "") == ("Level 5", "閱讀看懂即可")
    assert normalize_ceec_strategy("Level 6", "") == ("Level 6", "閱讀看懂即可")
    assert normalize_ceec_strategy("Level 2", "") == ("Level 2", "基礎必熟")


def test_admin_auth_site_lock_and_backup_restore(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "env_path", tmp_path / ".env")
    monkeypatch.setattr(settings, "gemini_api_key", "")
    monkeypatch.setattr(settings, "admin_password", "admin123")
    monkeypatch.setattr(settings, "site_lock_enabled", True)
    monkeypatch.setattr(settings, "site_passcode", "study99")
    monkeypatch.setattr(settings, "session_secret", "test-secret-key")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    init_db(settings.db_path)

    client = TestClient(app)

    # Site lock blocks unauthenticated API access
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/admin/overview").status_code == 401

    # Unlock with site passcode
    login_site = client.post("/api/auth/login", json={"password": "study99", "target": "site"})
    assert login_site.status_code == 200
    assert client.get("/api/status").status_code == 200
    # Member still cannot access admin
    assert client.get("/api/admin/overview").status_code == 401

    # Login as admin
    login_admin = client.post("/api/auth/login", json={"password": "admin123", "target": "admin"})
    assert login_admin.status_code == 200
    assert client.get("/api/admin/overview").status_code == 200

    # Save a card and download backup zip
    client.post(
        "/api/cards/batch",
        json={
            "note_id": None,
            "source_tag": "113學測",
            "items": [{"term": "resilient", "meaning_zh": "有韌性的", "ceec_level": "Level 5"}],
        },
    )
    backup_res = client.get("/api/admin/backup")
    assert backup_res.status_code == 200
    assert backup_res.headers["content-type"] == "application/zip"
    zip_bytes = backup_res.content

    # Delete card via admin batch delete
    cards = client.get("/api/admin/overview").json()["cards"]
    assert len(cards) == 1
    del_res = client.post("/api/admin/cards/batch-delete", json={"ids": [cards[0]["id"]]})
    assert del_res.status_code == 200
    assert del_res.json()["deleted_count"] == 1
    assert len(client.get("/api/admin/overview").json()["cards"]) == 0

    # Restore from backup zip
    restore_res = client.post(
        "/api/admin/restore",
        files={"file": ("backup.zip", zip_bytes, "application/zip")},
    )
    assert restore_res.status_code == 200
    assert restore_res.json()["stats"]["total_cards"] == 1
