"""Доступ к учёту камер через короткую подписанную сессию или CONTROL_TOKEN."""
import hashlib
import hmac
import os
import re
import time

import requests
from fastapi import APIRouter, HTTPException, Request, Response

from . import db

router = APIRouter()
PARKTRACK_API = os.getenv("PARKTRACK_API_URL", "").rstrip("/")
SECRET = os.getenv("CAMERA_REGISTRY_SECRET", "")
CONTROL_TOKEN = os.getenv("CONTROL_TOKEN", "")
PATH_PREFIX = os.getenv("PATH_PREFIX", "").rstrip("/")
VIEW, MANAGE = "view", "manage"
PERMISSIONS = {MANAGE: "admin.camera_registry.manage", VIEW: "admin.camera_registry.view"}
COOKIE = "camera_registry_session"
SESSION_TTL = 15 * 60


def _signature(expires: int, level: str, subject: str | None = None) -> str:
    payload = f"session:{expires}:{level}" if subject is None else f"session:v2:{expires}:{level}:{subject}"
    return hmac.new(SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()


def _valid_subject(subject: str) -> bool:
    return subject == "service" or bool(re.fullmatch(r"[1-9][0-9]{0,9}", subject) and int(subject) <= 2**31 - 1)


def session_claims(request: Request) -> tuple[str, str | None] | None:
    parts = request.cookies.get(COOKIE, "").split(".")
    if not SECRET or len(parts) not in (3, 4):
        return None
    expires, level = parts[:2]
    subject = parts[2] if len(parts) == 4 else None
    if subject is not None and not _valid_subject(subject):
        return None
    if level not in PERMISSIONS or not re.fullmatch(r"[0-9]{1,12}", expires) or int(expires) <= time.time():
        return None
    expected = _signature(int(expires), level, subject)
    if not hmac.compare_digest(parts[-1].encode(), expected.encode()):
        return None
    # Старая cookie сохраняет просмотр до окончания срока. Для записи клиент обновит сессию.
    return (VIEW if subject is None else level, subject)


def request_level(request: Request) -> str | None:
    if has_control_token(request):
        return MANAGE
    claims = session_claims(request)
    return claims[0] if claims else None


def has_control_token(request: Request) -> bool:
    header = request.headers.get("authorization", "")
    return bool(CONTROL_TOKEN) and header.startswith("Bearer ") and hmac.compare_digest(
        header[7:].encode(), CONTROL_TOKEN.encode())


def write_actor(request: Request) -> dict:
    if has_control_token(request):
        return {"actor_id": None, "actor_name": "Сервис учёта камер", "actor_type": "service", "actor_role": None}
    claims = session_claims(request)
    if not claims or claims[0] != MANAGE:
        raise HTTPException(403, "Обновите сессию ParkTrack для изменения данных")
    subject = claims[1]
    if subject == "service":
        return {"actor_id": None, "actor_name": "Сервис основного API", "actor_type": "service", "actor_role": None}
    # Общая БД хранит фактические права. Партнёрские роли не дают camera_registry.manage.
    with db.connect() as con:
        row = con.execute("""
            SELECT u.user_id, u.full_name, u.global_role::text AS role, u.is_active,
                   EXISTS (SELECT 1 FROM public.user_permissions p
                           WHERE p.user_id=u.user_id AND p.permission=%s) AS can_manage
            FROM public.users u WHERE u.user_id=%s
        """, (PERMISSIONS[MANAGE], int(subject))).fetchone()
    if not row or not row["is_active"]:
        raise HTTPException(401, "Войдите в ParkTrack заново")
    if row["role"] == "reviewer" or (row["role"] != "admin" and not row["can_manage"]):
        raise HTTPException(403, "Нет прав на изменение данных учёта камер")
    return {"actor_id": row["user_id"], "actor_name": row["full_name"],
            "actor_type": "user", "actor_role": row["role"]}


@router.post("/api/session", status_code=204)
def open_session(request: Request, response: Response):
    header = request.headers.get("authorization", "")
    if not header.startswith("Bearer "):
        raise HTTPException(401, "Войдите в ParkTrack")
    if not SECRET or not PARKTRACK_API:
        raise HTTPException(503, "Вход через ParkTrack не настроен")
    try:
        me = requests.get(f"{PARKTRACK_API}/auth/registry-access", headers={"Authorization": header},
                          timeout=(3, 10), allow_redirects=False)
    except requests.RequestException:
        raise HTTPException(503, "ParkTrack API недоступен") from None
    if me.status_code == 401:
        raise HTTPException(401, "Войдите в ParkTrack заново")
    if me.status_code == 403:
        raise HTTPException(403, "Нет прав на учёт камер")
    if me.status_code != 200:
        raise HTTPException(503, "ParkTrack API недоступен")
    try:
        grant = me.json()
    except ValueError:
        raise HTTPException(503, "Неверный ответ ParkTrack API") from None
    if not isinstance(grant, dict):
        raise HTTPException(503, "Неверный ответ ParkTrack API")
    level, subject, token_expiry = grant.get("level"), grant.get("subject"), grant.get("expires")
    if level not in PERMISSIONS or not isinstance(subject, str) or not _valid_subject(subject):
        raise HTTPException(503, "Неверный ответ ParkTrack API")
    now = int(time.time())
    expires = now + SESSION_TTL
    if subject != "service":
        if not isinstance(token_expiry, int) or token_expiry <= now:
            raise HTTPException(401, "Войдите в ParkTrack заново")
        expires = min(expires, token_expiry)
    response.set_cookie(COOKIE, f"{expires}.{level}.{subject}.{_signature(expires, level, subject)}",
                        max_age=expires - now, path=PATH_PREFIX or "/", httponly=True, samesite="strict",
                        secure=request.headers.get("x-forwarded-proto", request.url.scheme) == "https")
