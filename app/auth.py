import base64
import hashlib
import hmac
import json
import time

from fastapi import Request

from app.config import get_or_create_session_secret, settings


COOKIE_NAME = "gsat_session"
USER_COOKIE_NAME = "gsat_user_session"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 14  # 14 days


def _sign(payload_b64: str) -> str:
    secret = get_or_create_session_secret().encode("utf-8")
    digest = hmac.new(secret, payload_b64.encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def create_session_token(role: str) -> str:
    payload = {
        "role": role,  # "admin" | "member"
        "exp": int(time.time()) + SESSION_TTL_SECONDS,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{payload_b64}.{_sign(payload_b64)}"


def parse_session_token(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    try:
        payload_b64, sig = token.split(".", 1)
        expected = _sign(payload_b64)
        if not hmac.compare_digest(sig, expected):
            return None
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        if int(data.get("exp", 0)) < int(time.time()):
            return None
        return data
    except Exception:
        return None


def get_request_role(request: Request) -> str | None:
    token = request.cookies.get(COOKIE_NAME)
    data = parse_session_token(token)
    if not data:
        return None
    return data.get("role")


def is_admin_authenticated(request: Request) -> bool:
    if not settings.admin_password.strip():
        return True
    return get_request_role(request) == "admin"


def create_user_token(user_id: int, email: str = "", name: str = "", picture: str = "") -> str:
    payload = {
        "uid": int(user_id),
        "email": email,
        "name": name,
        "picture": picture,
        "exp": int(time.time()) + SESSION_TTL_SECONDS,
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{payload_b64}.{_sign(payload_b64)}"


def get_current_user_claims(request: Request) -> dict | None:
    token = request.cookies.get(USER_COOKIE_NAME)
    data = parse_session_token(token)
    if not data or "uid" not in data:
        return None
    return data


def get_current_user_id(request: Request) -> int | None:
    data = get_current_user_claims(request)
    if not data:
        return None
    try:
        return int(data["uid"])
    except (TypeError, ValueError):
        return None


def get_effective_gemini_api_key(conn, user_id: int | None) -> str:
    if user_id is not None:
        row = conn.execute(
            "SELECT gemini_api_key FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if row and (row["gemini_api_key"] or "").strip():
            return row["gemini_api_key"].strip()
    return settings.gemini_api_key.strip()


def is_site_authenticated(request: Request) -> bool:
    if not settings.site_lock_enabled:
        return True
    if not settings.site_passcode.strip() and not settings.admin_password.strip():
        return True
    role = get_request_role(request)
    return role in ("admin", "member")
