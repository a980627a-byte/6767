from contextlib import asynccontextmanager, closing
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import hmac
import re
import secrets
import shutil
import socket
import sqlite3
import tempfile
from urllib.parse import urlencode
import uuid
import zipfile

import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps

from app.auth import (
    COOKIE_NAME,
    USER_COOKIE_NAME,
    create_session_token,
    create_user_token,
    get_current_user_claims,
    get_current_user_id,
    get_effective_gemini_api_key,
    is_admin_authenticated,
    is_site_authenticated,
)
from app.config import (
    BASE_DIR,
    mask_api_key,
    persist_env_settings,
    persist_gemini_settings,
    settings,
)
from app.database import get_db, init_db
from app.extractor import (
    enrich_vocab_terms,
    ensure_cloze_sentence,
    extract_vocab_from_image,
    normalize_ceec_strategy,
    verify_gemini_connection,
)
from app.models import (
    ERROR_REASONS,
    AdminSecurityUpdateRequest,
    BatchDeleteRequest,
    CardUpdateRequest,
    ExtractionResponse,
    GeminiSettingsRequest,
    LoginRequest,
    ReviewSubmitRequest,
    SaveCardsRequest,
)
from app.srs import compute_sm2_update, preview_intervals


STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="學測英文訂正筆記｜Smart GSAT Vocab",
    version="1.0.0",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def site_lock_middleware(request: Request, call_next):
    path = request.url.path
    public_prefixes = ("/static/", "/api/auth/", "/api/admin/")
    public_exact = {"/login", "/admin", "/manifest.json", "/sw.js"}

    if path in public_exact or path.startswith(public_prefixes):
        return await call_next(request)

    if not is_site_authenticated(request):
        if path.startswith("/api/") or path.startswith("/uploads/"):
            return JSONResponse({"detail": "請先輸入全站存取密碼"}, status_code=401)
        return RedirectResponse(url="/login", status_code=302)

    return await call_next(request)


def require_admin(request: Request) -> None:
    if not is_admin_authenticated(request):
        raise HTTPException(status_code=401, detail="需要管理員權限，請先登入管理模式")


def normalize_term(term: str) -> str:
    collapsed = re.sub(r"\s+", " ", term.strip().lower())
    return collapsed


def get_lan_urls(port: int) -> list[str]:
    urls: list[str] = []
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        if ip and not ip.startswith("127."):
            urls.append(f"http://{ip}:{port}")
    except OSError:
        pass
    return urls


def process_uploaded_image(raw_bytes: bytes, content_type: str | None) -> tuple[bytes, str, str]:
    """Normalize image orientation, resize large photos, and save as JPEG/PNG."""
    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img)
            max_side = 960
            if max(img.size) > max_side:
                img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            if img.mode in ("RGBA", "P"):
                img = img.convert("RGB")
            out = BytesIO()
            img.save(out, format="JPEG", quality=85, optimize=True)
            return out.getvalue(), "image/jpeg", ".jpg"
    except Exception:
        ext = ".png" if content_type == "image/png" else ".jpg"
        mime = content_type if content_type in ("image/jpeg", "image/png", "image/webp") else "image/jpeg"
        return raw_bytes, mime, ext


def serialize_card(conn, row) -> dict:
    card = dict(row)
    card["is_essay_vocab"] = bool(card.get("is_essay_vocab", 0))
    last_log = conn.execute(
        "SELECT rating FROM review_logs WHERE card_id = ? ORDER BY id DESC LIMIT 1",
        (card["id"],),
    ).fetchone()
    card["last_rating"] = int(last_log["rating"]) if last_log else None
    linked_notes = conn.execute(
        """
        SELECT n.id, n.image_filename, n.source_tag, n.created_at
        FROM notes n
        JOIN note_card_links l ON l.note_id = n.id
        WHERE l.card_id = ?
        ORDER BY n.created_at DESC
        """,
        (card["id"],),
    ).fetchall()
    card["notes"] = [
        {
            "id": n["id"],
            "image_url": f"/uploads/{n['image_filename']}",
            "source_tag": n["source_tag"],
            "created_at": n["created_at"],
        }
        for n in linked_notes
    ]
    card["interval_previews"] = preview_intervals(
        repetitions=card["repetitions"],
        interval_days=card["interval_days"],
        ease_factor=card["ease_factor"],
        lapses=card["lapses"],
    )
    return card


def get_dashboard_stats(conn, user_id: int | None = None) -> dict:
    now_iso = datetime.now(timezone.utc).isoformat()
    today_prefix = datetime.now(timezone.utc).date().isoformat()
    scope_sql, scope_params = _user_scope_clause(user_id)
    c_scope_sql, c_scope_params = _user_scope_clause(user_id, alias="c")

    total_cards = conn.execute(
        f"SELECT COUNT(*) FROM cards WHERE {scope_sql}", scope_params
    ).fetchone()[0]
    due_count = conn.execute(
        f"SELECT COUNT(*) FROM cards WHERE {scope_sql} AND due_at <= ?",
        [*scope_params, now_iso],
    ).fetchone()[0]
    mastered_count = conn.execute(
        f"SELECT COUNT(*) FROM cards WHERE {scope_sql} AND repetitions >= 2 AND interval_days >= 6",
        scope_params,
    ).fetchone()[0]
    hard_cards_count = conn.execute(
        f"SELECT COUNT(*) FROM cards WHERE {scope_sql} AND (encounter_count >= 2 OR lapses >= 2)",
        scope_params,
    ).fetchone()[0]
    total_notes = conn.execute(
        f"SELECT COUNT(*) FROM notes WHERE {scope_sql}", scope_params
    ).fetchone()[0]
    reviewed_today = conn.execute(
        f"""
        SELECT COUNT(*) FROM review_logs r
        JOIN cards c ON c.id = r.card_id
        WHERE {c_scope_sql} AND r.reviewed_at LIKE ?
        """,
        [*c_scope_params, f"{today_prefix}%"],
    ).fetchone()[0]

    tag_rows = conn.execute(
        f"SELECT source_tags FROM cards WHERE {scope_sql} AND source_tags != ''",
        scope_params,
    ).fetchall()
    tags_set: set[str] = set()
    for r in tag_rows:
        for tag in r["source_tags"].split(","):
            clean = tag.strip()
            if clean:
                tags_set.add(clean)

    return {
        "total_cards": total_cards,
        "due_count": due_count,
        "mastered_count": mastered_count,
        "hard_cards_count": hard_cards_count,
        "total_notes": total_notes,
        "reviewed_today": reviewed_today,
        "source_tags": sorted(tags_set),
    }


@app.get("/")
def serve_home() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/login")
def serve_login() -> FileResponse:
    return FileResponse(STATIC_DIR / "login.html")


@app.get("/admin")
def serve_admin() -> FileResponse:
    return FileResponse(STATIC_DIR / "admin.html")


@app.get("/review")
def serve_review() -> FileResponse:
    return FileResponse(STATIC_DIR / "review.html")


@app.get("/auth/google/login")
def google_login(request: Request) -> RedirectResponse:
    if not settings.google_client_id.strip() or not settings.google_client_secret.strip():
        raise HTTPException(
            status_code=400,
            detail="尚未設定 GOOGLE_CLIENT_ID 與 GOOGLE_CLIENT_SECRET，請先於 .env 設定。",
        )
    state_val = secrets.token_urlsafe(24)
    redirect_uri = str(request.url_for("google_callback"))
    params = urlencode(
        {
            "client_id": settings.google_client_id.strip(),
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state_val,
            "access_type": "offline",
            "prompt": "select_account",
        }
    )
    resp = RedirectResponse(f"https://accounts.google.com/o/oauth2/v2/auth?{params}", status_code=302)
    resp.set_cookie("google_oauth_state", state_val, httponly=True, samesite="lax", max_age=600)
    return resp


@app.get("/auth/google/callback", name="google_callback")
def google_callback(
    request: Request,
    code: str = Query(default=""),
    state: str = Query(default=""),
) -> RedirectResponse:
    expected_state = request.cookies.get("google_oauth_state", "")
    if not code or not state or not expected_state or not hmac.compare_digest(state, expected_state):
        raise HTTPException(status_code=400, detail="Google 登入驗證失敗（state 不符或缺少授權碼）")

    redirect_uri = str(request.url_for("google_callback"))
    with httpx.Client(timeout=15.0) as client:
        token_resp = client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": settings.google_client_id.strip(),
                "client_secret": settings.google_client_secret.strip(),
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        if token_resp.status_code != 200:
            raise HTTPException(status_code=400, detail="無法向 Google 換取存取權杖")
        access_token = token_resp.json().get("access_token", "")
        userinfo_resp = client.get(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        if userinfo_resp.status_code != 200:
            raise HTTPException(status_code=400, detail="無法取得 Google 使用者資料")
        info = userinfo_resp.json()

    google_sub = str(info.get("sub", "")).strip()
    email = str(info.get("email", "")).strip()
    name = str(info.get("name", "")).strip()
    picture = str(info.get("picture", "")).strip()
    if not google_sub or not email:
        raise HTTPException(status_code=400, detail="Google 回傳資料不完整")

    now_iso = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        existing = conn.execute("SELECT id FROM users WHERE google_sub = ?", (google_sub,)).fetchone()
        if existing:
            user_id = int(existing["id"])
            conn.execute(
                "UPDATE users SET email = ?, name = ?, picture = ?, updated_at = ? WHERE id = ?",
                (email, name, picture, now_iso, user_id),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO users (google_sub, email, name, picture, gemini_api_key, created_at, updated_at)
                VALUES (?, ?, ?, ?, '', ?, ?)
                """,
                (google_sub, email, name, picture, now_iso, now_iso),
            )
            user_id = int(cur.lastrowid)

    resp = RedirectResponse("/", status_code=302)
    resp.delete_cookie("google_oauth_state")
    resp.set_cookie(
        USER_COOKIE_NAME,
        create_user_token(user_id, email=email, name=name, picture=picture),
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 14,
    )
    return resp


@app.post("/auth/google/logout")
def google_logout(response: Response) -> dict:
    response.delete_cookie(USER_COOKIE_NAME)
    return {"ok": True}


@app.get("/api/me")
def get_me(request: Request) -> dict:
    claims = get_current_user_claims(request)
    oauth_enabled = bool(settings.google_client_id.strip() and settings.google_client_secret.strip())
    if not claims:
        return {"logged_in": False, "google_oauth_enabled": oauth_enabled, "user": None}
    user_id = int(claims["uid"])
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, email, name, picture, gemini_api_key FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    if not row:
        return {
            "logged_in": True,
            "google_oauth_enabled": oauth_enabled,
            "user": {
                "id": user_id,
                "email": claims.get("email", ""),
                "name": claims.get("name", ""),
                "picture": claims.get("picture", ""),
                "has_api_key": False,
                "api_key_masked": "",
            },
        }
    return {
        "logged_in": True,
        "google_oauth_enabled": oauth_enabled,
        "user": {
            "id": row["id"],
            "email": row["email"],
            "name": row["name"],
            "picture": row["picture"],
            "has_api_key": bool((row["gemini_api_key"] or "").strip()),
            "api_key_masked": mask_api_key(row["gemini_api_key"] or ""),
        },
    }


@app.post("/api/me/api-key")
def save_my_api_key(request: Request, payload: dict) -> dict:
    user_id = get_current_user_id(request)
    if user_id is None:
        raise HTTPException(status_code=401, detail="請先登入 Google 帳號")
    api_key = str(payload.get("gemini_api_key", "")).strip()
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        conn.execute(
            "UPDATE users SET gemini_api_key = ?, updated_at = ? WHERE id = ?",
            (api_key, now_iso, user_id),
        )
    return {
        "ok": True,
        "has_api_key": bool(api_key),
        "api_key_masked": mask_api_key(api_key),
    }


@app.get("/manifest.json")
def serve_manifest() -> FileResponse:
    return FileResponse(STATIC_DIR / "manifest.json")


@app.get("/sw.js")
def serve_sw() -> FileResponse:
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")


@app.get("/api/auth/status")
def auth_status(request: Request) -> dict:
    return {
        "admin_password_set": bool(settings.admin_password.strip()),
        "is_admin": is_admin_authenticated(request),
        "site_lock_enabled": settings.site_lock_enabled,
        "is_site_authenticated": is_site_authenticated(request),
    }


@app.post("/api/auth/login")
def auth_login(payload: LoginRequest, response: Response) -> dict:
    candidate = payload.password.strip()
    admin_pw = settings.admin_password.strip()
    site_pw = settings.site_passcode.strip()

    if payload.target == "admin":
        if admin_pw and not hmac.compare_digest(candidate, admin_pw):
            raise HTTPException(status_code=401, detail="管理員密碼錯誤")
        token = create_session_token("admin")
        response.set_cookie(
            key=COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            max_age=60 * 60 * 24 * 14,
        )
        return {"ok": True, "role": "admin"}

    # Site access unlock: accept either site passcode or admin password
    if settings.site_lock_enabled:
        matches_site = bool(site_pw) and hmac.compare_digest(candidate, site_pw)
        matches_admin = bool(admin_pw) and hmac.compare_digest(candidate, admin_pw)
        if not (matches_site or matches_admin):
            raise HTTPException(status_code=401, detail="存取密碼錯誤")
        role = "admin" if matches_admin else "member"
    else:
        role = "member"

    token = create_session_token(role)
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 14,
    )
    return {"ok": True, "role": role}


@app.post("/api/auth/logout")
def auth_logout(response: Response) -> dict:
    response.delete_cookie(COOKIE_NAME)
    return {"ok": True}


@app.get("/uploads/{filename}")
def serve_upload(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    target = settings.uploads_dir / safe_name
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="Image not found")
    return FileResponse(target)


@app.get("/api/status")
def api_status(request: Request) -> dict:
    gemini_configured = bool(settings.gemini_api_key.strip())
    user_id = get_current_user_id(request)
    with get_db() as conn:
        stats = get_dashboard_stats(conn, user_id=user_id)
    return {
        "gemini_configured": gemini_configured,
        "api_key_masked": mask_api_key(settings.gemini_api_key),
        "extractor_mode": "gemini" if gemini_configured else "demo",
        "model": settings.gemini_model,
        "lan_urls": get_lan_urls(settings.port),
        "stats": stats,
    }


@app.post("/api/settings/gemini", dependencies=[Depends(require_admin)])
def update_gemini_settings(payload: GeminiSettingsRequest) -> dict:
    clean_key = payload.api_key.strip()
    clean_model = payload.model.strip() or "gemini-4-hydrogen"

    if clean_key and payload.verify:
        try:
            verify_gemini_connection(clean_key, clean_model)
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Gemini API 連線驗證失敗：{exc}",
            ) from exc

    persist_gemini_settings(clean_key, clean_model)
    return {
        "gemini_configured": bool(clean_key),
        "api_key_masked": mask_api_key(clean_key),
        "extractor_mode": "gemini" if clean_key else "demo",
        "model": clean_model,
    }


@app.get("/api/stats")
def api_stats(request: Request) -> dict:
    user_id = get_current_user_id(request)
    with get_db() as conn:
        return get_dashboard_stats(conn, user_id=user_id)


@app.post("/api/notes/extract", response_model=ExtractionResponse)
async def extract_note(
    request: Request,
    file: UploadFile = File(...),
    source_tag: str = Form("未分類"),
    custom_hint: str = Form(""),
    force_demo: bool = Form(False),
) -> ExtractionResponse:
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="請選擇或拍攝一張圖片")

    processed_bytes, mime_type, ext = process_uploaded_image(raw_bytes, file.content_type)
    filename = ""
    api_key = get_effective_gemini_api_key(
        None, None
    ) if False else settings.gemini_api_key.strip()

    try:
        mode, envelope = extract_vocab_from_image(
            image_bytes=processed_bytes,
            mime_type=mime_type,
            source_tag=source_tag.strip() or "未分類",
            custom_hint=custom_hint.strip(),
            force_demo=force_demo,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"AI 辨識失敗：{exc}") from exc

    now_iso = datetime.now(timezone.utc).isoformat()
    clean_tag = source_tag.strip() or "未分類"
    user_id = require_user_id_if_oauth(request)
    with get_db() as conn:
        cur = conn.execute(
            """
            INSERT INTO notes (image_filename, source_tag, custom_hint, extractor_mode, created_at, user_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (filename, clean_tag, custom_hint.strip(), mode, now_iso, user_id),
        )
        note_id = cur.lastrowid

    return ExtractionResponse(
        note_id=note_id,
        image_url=f"/uploads/{filename}",
        source_tag=clean_tag,
        extractor_mode=mode,
        summary=envelope.summary,
        items=envelope.items,
    )


@app.post("/api/cards/batch")
def save_cards_batch(request: Request, payload: SaveCardsRequest) -> dict:
    if not payload.items:
        raise HTTPException(status_code=400, detail="至少需要保留一個單字或片語")

    user_id = require_user_id_if_oauth(request)
    scope_sql, scope_params = _user_scope_clause(user_id)
    now_iso = datetime.now(timezone.utc).isoformat()
    clean_tag = payload.source_tag.strip() or "未分類"
    created_count = 0
    merged_count = 0
    saved_ids: list[int] = []

    with get_db() as conn:
        if payload.note_id is not None:
            note_exists = conn.execute(
                "SELECT id FROM notes WHERE id = ?", (payload.note_id,)
            ).fetchone()
            if not note_exists:
                raise HTTPException(status_code=404, detail="找不到對應的訂正圖片記錄")

        for item in payload.items:
            term = item.term.strip()
            meaning_zh = item.meaning_zh.strip()
            if not term or not meaning_zh:
                continue

            norm = normalize_term(term)
            cloze = ensure_cloze_sentence(term, item.context_sentence, item.cloze_sentence)
            ceec_lvl, study_strat = normalize_ceec_strategy(
                item.ceec_level, item.study_strategy
            )
            existing = conn.execute(
                f"SELECT * FROM cards WHERE normalized_term = ? AND {scope_sql}",
                [norm, *scope_params],
            ).fetchone()

            if existing:
                card_id = existing["id"]
                existing_tags = [
                    t.strip() for t in existing["source_tags"].split(",") if t.strip()
                ]
                if clean_tag not in existing_tags:
                    existing_tags.append(clean_tag)
                merged_tags = ", ".join(existing_tags)

                merged_note = existing["handwritten_note"]
                new_note = item.handwritten_note.strip()
                if new_note and new_note not in merged_note:
                    merged_note = f"{merged_note}；{new_note}".strip("；")

                new_context = existing["context_sentence"] or item.context_sentence.strip()
                new_cloze = existing["cloze_sentence"] or cloze
                new_synonyms = existing["synonyms"] or item.synonyms.strip()
                new_level = existing["ceec_level"] or ceec_lvl
                new_strategy = existing["study_strategy"] or study_strat
                new_secondary = existing["secondary_meaning"] or item.secondary_meaning.strip()
                new_family = existing["word_family"] or item.word_family.strip()
                new_confusable = existing["confusable_words"] or item.confusable_words.strip()
                new_collocations = existing["collocations"] or item.collocations.strip()
                new_essay_flag = int(bool(existing["is_essay_vocab"]) or item.is_essay_vocab)
                new_essay_tpl = existing["essay_template"] or item.essay_template.strip()
                new_err_reason = item.error_reason.strip() or existing["error_reason"]

                conn.execute(
                    """
                    UPDATE cards
                    SET encounter_count = encounter_count + 1,
                        source_tags = ?,
                        handwritten_note = ?,
                        context_sentence = ?,
                        cloze_sentence = ?,
                        synonyms = ?,
                        ceec_level = ?,
                        study_strategy = ?,
                        secondary_meaning = ?,
                        word_family = ?,
                        confusable_words = ?,
                        collocations = ?,
                        is_essay_vocab = ?,
                        essay_template = ?,
                        error_reason = ?,
                        due_at = CASE WHEN due_at > ? THEN ? ELSE due_at END,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        merged_tags,
                        merged_note,
                        new_context,
                        new_cloze,
                        new_synonyms,
                        new_level,
                        new_strategy,
                        new_secondary,
                        new_family,
                        new_confusable,
                        new_collocations,
                        new_essay_flag,
                        new_essay_tpl,
                        new_err_reason,
                        now_iso,
                        now_iso,
                        now_iso,
                        card_id,
                    ),
                )
                merged_count += 1
            else:
                cur = conn.execute(
                    """
                    INSERT INTO cards (
                        term, normalized_term, pos, phonetic, meaning_zh,
                        handwritten_note, context_sentence, cloze_sentence,
                        synonyms, ceec_level, study_strategy, secondary_meaning,
                        word_family, confusable_words, collocations, is_essay_vocab, essay_template,
                        error_reason, source_tags, encounter_count,
                        repetitions, interval_days, ease_factor, lapses,
                        due_at, created_at, updated_at, user_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, 0, 2.5, 0, ?, ?, ?, ?)
                    """,
                    (
                        term,
                        norm,
                        item.pos.strip(),
                        item.phonetic.strip(),
                        meaning_zh,
                        item.handwritten_note.strip(),
                        item.context_sentence.strip(),
                        cloze,
                        item.synonyms.strip(),
                        ceec_lvl,
                        study_strat,
                        item.secondary_meaning.strip(),
                        item.word_family.strip(),
                        item.confusable_words.strip(),
                        item.collocations.strip(),
                        1 if item.is_essay_vocab else 0,
                        item.essay_template.strip(),
                        item.error_reason.strip(),
                        clean_tag,
                        now_iso,
                        now_iso,
                        now_iso,
                        user_id,
                    ),
                )
                card_id = cur.lastrowid
                created_count += 1

            if payload.note_id is not None:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO note_card_links (note_id, card_id, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (payload.note_id, card_id, now_iso),
                )
            saved_ids.append(card_id)

        stats = get_dashboard_stats(conn, user_id=user_id)

    return {
        "created_count": created_count,
        "merged_count": merged_count,
        "saved_ids": saved_ids,
        "stats": stats,
    }


@app.get("/api/cards/due")
def get_due_cards(
    request: Request,
    source_tag: str = Query(default=""),
    limit: int = Query(default=30, ge=1, le=100),
) -> dict:
    now_iso = datetime.now(timezone.utc).isoformat()
    user_id = get_current_user_id(request)
    scope_sql, scope_params = _user_scope_clause(user_id)
    sql = f"SELECT * FROM cards WHERE {scope_sql} AND due_at <= ?"
    params: list = [*scope_params, now_iso]
    if source_tag.strip():
        sql += " AND source_tags LIKE ?"
        params.append(f"%{source_tag.strip()}%")
    sql += " ORDER BY encounter_count DESC, due_at ASC LIMIT ?"
    params.append(limit)

    with get_db() as conn:
        rows = conn.execute(sql, params).fetchall()
        cards = [serialize_card(conn, row) for row in rows]
        stats = get_dashboard_stats(conn, user_id=user_id)
    return {"cards": cards, "stats": stats}


def _user_scope_clause(user_id: int | None, alias: str = "") -> tuple[str, list]:
    prefix = f"{alias}." if alias else ""
    if user_id is not None:
        return f"{prefix}user_id = ?", [user_id]
    return f"{prefix}user_id IS NULL", []


def require_user_id_if_oauth(request: Request) -> int | None:
    user_id = get_current_user_id(request)
    if settings.google_client_id.strip() and settings.google_client_secret.strip() and user_id is None:
        raise HTTPException(status_code=401, detail="請先使用 Google 帳號登入")
    return user_id


@app.get("/api/cards")
def list_cards(
    request: Request,
    q: str = Query(default=""),
    source_tag: str = Query(default=""),
    filter_mode: str = Query(default="all"),
    error_reason: str = Query(default=""),
) -> dict:
    now_iso = datetime.now(timezone.utc).isoformat()
    user_id = get_current_user_id(request)
    scope_sql, scope_params = _user_scope_clause(user_id)
    clauses = [scope_sql]
    params: list = list(scope_params)

    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append(
            "(term LIKE ? OR meaning_zh LIKE ? OR handwritten_note LIKE ? OR context_sentence LIKE ? OR secondary_meaning LIKE ? OR confusable_words LIKE ?)"
        )
        params.extend([like, like, like, like, like, like])
    if source_tag.strip():
        clauses.append("source_tags LIKE ?")
        params.append(f"%{source_tag.strip()}%")
    if error_reason.strip():
        clauses.append("error_reason = ?")
        params.append(error_reason.strip())
    if filter_mode == "due":
        clauses.append("due_at <= ?")
        params.append(now_iso)
    elif filter_mode == "hard":
        clauses.append("(encounter_count >= 2 OR lapses >= 2)")
    elif filter_mode == "essay":
        clauses.append("is_essay_vocab = 1")

    sql = f"SELECT * FROM cards WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC"
    with get_db() as conn:
        rows = conn.execute(sql, params).fetchall()
        cards = [serialize_card(conn, row) for row in rows]
        stats = get_dashboard_stats(conn, user_id=user_id)
    return {"cards": cards, "stats": stats}


@app.get("/api/analytics/weakness")
def weakness_analytics() -> dict:
    with get_db() as conn:
        total_cards = conn.execute("SELECT COUNT(*) FROM cards").fetchone()[0]
        reason_rows = conn.execute(
            """
            SELECT error_reason, COUNT(*) AS cnt, SUM(lapses) AS total_lapses, SUM(encounter_count) AS total_encounters
            FROM cards
            GROUP BY error_reason
            ORDER BY cnt DESC
            """
        ).fetchall()

        reason_map = {r["error_reason"]: dict(r) for r in reason_rows if r["error_reason"]}
        breakdown: list[dict] = []
        for reason in ERROR_REASONS:
            row = reason_map.pop(reason, None)
            cnt = row["cnt"] if row else 0
            pct = round((cnt / total_cards) * 100) if total_cards else 0
            breakdown.append(
                {
                    "reason": reason,
                    "count": cnt,
                    "percentage": pct,
                    "total_lapses": (row["total_lapses"] or 0) if row else 0,
                }
            )
        for reason, row in reason_map.items():
            cnt = row["cnt"]
            pct = round((cnt / total_cards) * 100) if total_cards else 0
            breakdown.append(
                {
                    "reason": reason,
                    "count": cnt,
                    "percentage": pct,
                    "total_lapses": row["total_lapses"] or 0,
                }
            )

        level_rows = conn.execute(
            """
            SELECT CASE WHEN ceec_level = '' THEN '未分級' ELSE ceec_level END AS level_name, COUNT(*) AS cnt
            FROM cards
            GROUP BY level_name
            ORDER BY cnt DESC
            """
        ).fetchall()

        stubborn_rows = conn.execute(
            """
            SELECT * FROM cards
            WHERE lapses >= 1 OR encounter_count >= 2
            ORDER BY (lapses * 3 + encounter_count * 2) DESC, updated_at DESC
            LIMIT 10
            """
        ).fetchall()
        stubborn_cards = [serialize_card(conn, r) for r in stubborn_rows]

        insight = "上傳並標記錯因後，系統會自動診斷你最常卡關的學測題型與盲點。"
        if total_cards > 0:
            non_zero = [b for b in breakdown if b["count"] > 0]
            if non_zero:
                top_b = max(non_zero, key=lambda x: x["count"])
                insight = f"你的單字庫中，有 {top_b['percentage']}%（{top_b['count']} 筆）屬於「{top_b['reason']}」。"
                if stubborn_cards:
                    top_word = stubborn_cards[0]
                    insight += f" 最頑固錯題是「{top_word['term']}」（累計標記 {top_word['encounter_count']} 次、忘記 {top_word['lapses']} 次）。"

    return {
        "total_cards": total_cards,
        "insight": insight,
        "error_breakdown": breakdown,
        "level_breakdown": [{"level": r["level_name"], "count": r["cnt"]} for r in level_rows],
        "stubborn_cards": stubborn_cards,
    }


@app.get("/api/cheat-sheet")
def get_cheat_sheet(
    limit: int = Query(default=30, ge=1, le=50),
    source_tag: str = Query(default=""),
) -> dict:
    clauses = ["1=1"]
    params: list = []
    if source_tag.strip():
        clauses.append("source_tags LIKE ?")
        params.append(f"%{source_tag.strip()}%")
    params.append(limit)

    sql = f"""
        SELECT * FROM cards
        WHERE {' AND '.join(clauses)}
        ORDER BY (lapses * 3 + encounter_count * 2) DESC, ease_factor ASC, updated_at DESC
        LIMIT ?
    """
    with get_db() as conn:
        rows = conn.execute(sql, params).fetchall()
        cards = [serialize_card(conn, row) for row in rows]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(cards),
        "cards": cards,
    }


@app.get("/api/admin/overview", dependencies=[Depends(require_admin)])
def admin_overview() -> dict:
    with get_db() as conn:
        stats = get_dashboard_stats(conn)
        card_rows = conn.execute(
            """
            SELECT id, term, pos, meaning_zh, ceec_level, study_strategy, error_reason,
                   source_tags, encounter_count, lapses, is_essay_vocab, updated_at
            FROM cards
            ORDER BY updated_at DESC
            """
        ).fetchall()
        note_rows = conn.execute(
            """
            SELECT n.*, COUNT(l.card_id) AS card_count
            FROM notes n
            LEFT JOIN note_card_links l ON l.note_id = n.id
            GROUP BY n.id
            ORDER BY n.created_at DESC
            """
        ).fetchall()

    upload_files = list(settings.uploads_dir.glob("*")) if settings.uploads_dir.exists() else []
    uploads_bytes = sum(f.stat().st_size for f in upload_files if f.is_file())
    db_bytes = settings.db_path.stat().st_size if settings.db_path.exists() else 0

    return {
        "stats": stats,
        "storage": {
            "db_bytes": db_bytes,
            "uploads_bytes": uploads_bytes,
            "upload_file_count": len([f for f in upload_files if f.is_file()]),
        },
        "security": {
            "admin_password_set": bool(settings.admin_password.strip()),
            "site_lock_enabled": settings.site_lock_enabled,
            "site_passcode_set": bool(settings.site_passcode.strip()),
        },
        "gemini": {
            "configured": bool(settings.gemini_api_key.strip()),
            "api_key_masked": mask_api_key(settings.gemini_api_key),
            "model": settings.gemini_model,
        },
        "lan_urls": get_lan_urls(settings.port),
        "cards": [dict(r) for r in card_rows],
        "notes": [
            {
                "id": r["id"],
                "image_url": f"/uploads/{r['image_filename']}",
                "image_filename": r["image_filename"],
                "source_tag": r["source_tag"],
                "extractor_mode": r["extractor_mode"],
                "card_count": r["card_count"],
                "created_at": r["created_at"],
            }
            for r in note_rows
        ],
    }


@app.post("/api/admin/security", dependencies=[Depends(require_admin)])
def admin_update_security(
    payload: AdminSecurityUpdateRequest,
    response: Response,
) -> dict:
    next_lock = (
        payload.site_lock_enabled
        if payload.site_lock_enabled is not None
        else settings.site_lock_enabled
    )
    next_passcode = (
        payload.site_passcode.strip()
        if payload.site_passcode is not None
        else settings.site_passcode
    )
    if next_lock and not next_passcode and not settings.admin_password.strip() and not (payload.admin_password or "").strip():
        raise HTTPException(
            status_code=400,
            detail="啟用全站密碼鎖前，請先設定存取密碼或管理員密碼",
        )

    persist_env_settings(
        admin_password=payload.admin_password,
        site_lock_enabled=next_lock,
        site_passcode=next_passcode,
    )

    if settings.admin_password.strip():
        token = create_session_token("admin")
        response.set_cookie(
            key=COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            max_age=60 * 60 * 24 * 14,
        )

    return {
        "admin_password_set": bool(settings.admin_password.strip()),
        "site_lock_enabled": settings.site_lock_enabled,
        "site_passcode_set": bool(settings.site_passcode.strip()),
    }


@app.post("/api/admin/cards/batch-delete", dependencies=[Depends(require_admin)])
def admin_batch_delete_cards(payload: BatchDeleteRequest) -> dict:
    if not payload.ids:
        return {"deleted_count": 0}
    placeholders = ",".join("?" for _ in payload.ids)
    with get_db() as conn:
        cur = conn.execute(
            f"DELETE FROM cards WHERE id IN ({placeholders})",
            payload.ids,
        )
        deleted_count = cur.rowcount
    return {"deleted_count": deleted_count}


@app.post("/api/admin/notes/batch-delete", dependencies=[Depends(require_admin)])
def admin_batch_delete_notes(payload: BatchDeleteRequest) -> dict:
    if not payload.ids:
        return {"deleted_count": 0}
    placeholders = ",".join("?" for _ in payload.ids)
    with get_db() as conn:
        rows = conn.execute(
            f"SELECT image_filename FROM notes WHERE id IN ({placeholders})",
            payload.ids,
        ).fetchall()
        cur = conn.execute(
            f"DELETE FROM notes WHERE id IN ({placeholders})",
            payload.ids,
        )
        deleted_count = cur.rowcount

    for r in rows:
        target = settings.uploads_dir / Path(r["image_filename"]).name
        if target.exists() and target.is_file():
            target.unlink(missing_ok=True)
    return {"deleted_count": deleted_count}


@app.get("/api/admin/backup", dependencies=[Depends(require_admin)])
def admin_download_backup() -> StreamingResponse:
    init_db()
    buf = BytesIO()
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_db = Path(tmpdir) / "gsat_vocab.db"
        with closing(sqlite3.connect(str(settings.db_path))) as src_conn:
            with closing(sqlite3.connect(str(tmp_db))) as dst_conn:
                src_conn.backup(dst_conn)

        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(tmp_db, arcname="gsat_vocab.db")
            if settings.uploads_dir.exists():
                for img_file in settings.uploads_dir.iterdir():
                    if img_file.is_file():
                        zf.write(img_file, arcname=f"uploads/{img_file.name}")

    buf.seek(0)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    headers = {
        "Content-Disposition": f'attachment; filename="gsat_vocab_backup_{stamp}.zip"'
    }
    return StreamingResponse(buf, media_type="application/zip", headers=headers)


@app.post("/api/admin/restore", dependencies=[Depends(require_admin)])
async def admin_restore_backup(file: UploadFile = File(...)) -> dict:
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="請選擇備份 .zip 檔案")

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_root = Path(tmpdir)
        try:
            with zipfile.ZipFile(BytesIO(raw), "r") as zf:
                for member in zf.infolist():
                    rel = Path(member.filename)
                    if rel.is_absolute() or ".." in rel.parts:
                        raise HTTPException(status_code=400, detail="備份檔包含不安全路徑")
                zf.extractall(tmp_root)
        except zipfile.BadZipFile as exc:
            raise HTTPException(status_code=400, detail="無效的 .zip 備份檔案") from exc

        restored_db = tmp_root / "gsat_vocab.db"
        if not restored_db.exists():
            raise HTTPException(status_code=400, detail="備份檔內缺少 gsat_vocab.db")

        try:
            with closing(sqlite3.connect(str(restored_db))) as check_conn:
                tables = {
                    r[0]
                    for r in check_conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                if not {"cards", "notes"}.issubset(tables):
                    raise HTTPException(status_code=400, detail="資料庫格式不符（缺少 cards/notes）")
        except sqlite3.Error as exc:
            raise HTTPException(status_code=400, detail=f"資料庫損毀或無法讀取：{exc}") from exc

        settings.data_dir.mkdir(parents=True, exist_ok=True)
        settings.uploads_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(restored_db, settings.db_path)

        for existing_file in settings.uploads_dir.iterdir():
            if existing_file.is_file():
                existing_file.unlink(missing_ok=True)

        restored_uploads = tmp_root / "uploads"
        if restored_uploads.exists() and restored_uploads.is_dir():
            for src_file in restored_uploads.iterdir():
                if src_file.is_file():
                    shutil.copy2(src_file, settings.uploads_dir / src_file.name)

    init_db()
    with get_db() as conn:
        stats = get_dashboard_stats(conn)
    return {"restored": True, "stats": stats}


@app.post("/api/cards/enrich-missing")
def enrich_missing_cards() -> dict:
    """Enrich existing cards that do not yet have CEEC level and GSAT strategy."""
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM cards WHERE ceec_level = '' OR study_strategy = '' ORDER BY id ASC LIMIT 40"
        ).fetchall()
        if not rows:
            return {"updated_count": 0}

        payload = [
            {
                "term": r["term"],
                "pos": r["pos"],
                "phonetic": r["phonetic"],
                "meaning_zh": r["meaning_zh"],
                "handwritten_note": r["handwritten_note"],
                "context_sentence": r["context_sentence"],
                "cloze_sentence": r["cloze_sentence"],
                "synonyms": r["synonyms"],
            }
            for r in rows
        ]

    enriched = enrich_vocab_terms(payload)
    by_norm = {normalize_term(item.term): item for item in enriched}
    now_iso = datetime.now(timezone.utc).isoformat()
    updated_count = 0

    with get_db() as conn:
        for r in rows:
            item = by_norm.get(r["normalized_term"])
            if not item:
                continue
            conn.execute(
                """
                UPDATE cards
                SET ceec_level = ?,
                    study_strategy = ?,
                    secondary_meaning = CASE WHEN secondary_meaning = '' THEN ? ELSE secondary_meaning END,
                    word_family = CASE WHEN word_family = '' THEN ? ELSE word_family END,
                    confusable_words = CASE WHEN confusable_words = '' THEN ? ELSE confusable_words END,
                    is_essay_vocab = CASE WHEN is_essay_vocab = 0 THEN ? ELSE is_essay_vocab END,
                    essay_template = CASE WHEN essay_template = '' THEN ? ELSE essay_template END,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    item.ceec_level,
                    item.study_strategy,
                    item.secondary_meaning.strip(),
                    item.word_family.strip(),
                    item.confusable_words.strip(),
                    1 if item.is_essay_vocab else 0,
                    item.essay_template.strip(),
                    now_iso,
                    r["id"],
                ),
            )
            updated_count += 1

    return {"updated_count": updated_count}


@app.patch("/api/cards/{card_id}")
def update_card(card_id: int, payload: CardUpdateRequest) -> dict:
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        existing = conn.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="找不到單字卡片")

        updates = payload.model_dump(exclude_unset=True)
        if not updates:
            return {"card": serialize_card(conn, existing)}

        if "term" in updates and updates["term"]:
            updates["term"] = updates["term"].strip()
            updates["normalized_term"] = normalize_term(updates["term"])

        term_val = updates.get("term", existing["term"])
        ctx_val = updates.get("context_sentence", existing["context_sentence"])
        if "cloze_sentence" not in updates and "context_sentence" in updates:
            updates["cloze_sentence"] = ensure_cloze_sentence(term_val, ctx_val, "")

        updates["updated_at"] = now_iso
        set_clause = ", ".join(f"{k} = ?" for k in updates.keys())
        conn.execute(
            f"UPDATE cards SET {set_clause} WHERE id = ?",
            [*updates.values(), card_id],
        )
        updated = conn.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
        return {"card": serialize_card(conn, updated)}


@app.delete("/api/cards/{card_id}")
def delete_card(card_id: int, request: Request) -> dict:
    user_id = require_user_id_if_oauth(request)
    scope_sql, scope_params = _user_scope_clause(user_id)
    with get_db() as conn:
        cur = conn.execute(
            f"DELETE FROM cards WHERE id = ? AND {scope_sql}",
            [card_id, *scope_params],
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="找不到單字卡片")
        stats = get_dashboard_stats(conn, user_id=user_id)
    return {"deleted": True, "stats": stats}


@app.delete("/api/notes/{note_id}")
def delete_note(note_id: int, request: Request) -> dict:
    user_id = require_user_id_if_oauth(request)
    scope_sql, scope_params = _user_scope_clause(user_id)
    with get_db() as conn:
        note = conn.execute(
            f"SELECT id, image_filename FROM notes WHERE id = ? AND {scope_sql}",
            [note_id, *scope_params],
        ).fetchone()
        if not note:
            raise HTTPException(status_code=404, detail="找不到訂正原圖")
        conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        remaining = conn.execute(
            "SELECT COUNT(*) FROM notes WHERE image_filename = ?",
            (note["image_filename"],),
        ).fetchone()[0]
        if remaining == 0 and note["image_filename"]:
            img_path = settings.uploads_dir / note["image_filename"]
            if img_path.exists():
                img_path.unlink(missing_ok=True)
        stats = get_dashboard_stats(conn, user_id=user_id)
    return {"deleted": True, "stats": stats}


@app.post("/api/cards/{card_id}/review")
def submit_review(card_id: int, payload: ReviewSubmitRequest, request: Request) -> dict:
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    user_id = get_current_user_id(request)
    scope_sql, scope_params = _user_scope_clause(user_id)
    with get_db() as conn:
        card = conn.execute(
            f"SELECT * FROM cards WHERE id = ? AND {scope_sql}",
            [card_id, *scope_params],
        ).fetchone()
        if not card:
            raise HTTPException(status_code=404, detail="找不到單字卡片")

        srs = compute_sm2_update(
            rating=payload.rating,
            repetitions=card["repetitions"],
            interval_days=card["interval_days"],
            ease_factor=card["ease_factor"],
            lapses=card["lapses"],
            now=now,
        )

        conn.execute(
            """
            UPDATE cards
            SET repetitions = ?,
                interval_days = ?,
                ease_factor = ?,
                lapses = ?,
                due_at = ?,
                last_reviewed_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                srs.repetitions,
                srs.interval_days,
                srs.ease_factor,
                srs.lapses,
                srs.due_at,
                now_iso,
                now_iso,
                card_id,
            ),
        )
        conn.execute(
            """
            INSERT INTO review_logs (card_id, rating, reviewed_at, interval_before, interval_after)
            VALUES (?, ?, ?, ?, ?)
            """,
            (card_id, payload.rating, now_iso, card["interval_days"], srs.interval_days),
        )
        updated = conn.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
        serialized = serialize_card(conn, updated)
        stats = get_dashboard_stats(conn, user_id=user_id)
    return {"card": serialized, "stats": stats}


@app.get("/api/notes")
def list_notes(request: Request) -> dict:
    user_id = get_current_user_id(request)
    scope_sql, scope_params = _user_scope_clause(user_id, alias="n")
    with get_db() as conn:
        rows = conn.execute(
            f"""
            SELECT n.*, COUNT(l.card_id) AS card_count
            FROM notes n
            LEFT JOIN note_card_links l ON l.note_id = n.id
            WHERE {scope_sql}
            GROUP BY n.id
            ORDER BY n.created_at DESC
            """,
            scope_params,
        ).fetchall()
        notes = [
            {
                "id": r["id"],
                "image_url": f"/uploads/{r['image_filename']}",
                "source_tag": r["source_tag"],
                "custom_hint": r["custom_hint"],
                "extractor_mode": r["extractor_mode"],
                "card_count": r["card_count"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    return {"notes": notes}
