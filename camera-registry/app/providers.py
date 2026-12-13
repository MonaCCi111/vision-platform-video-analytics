"""Адаптеры провайдеров: как получить рабочую ссылку на поток для конкретной камеры.

У многих провайдеров ссылка содержит токен, который живёт часы или дни.
Поэтому ссылку из таблицы нельзя использовать напрямую: перед каждым
подключением её нужно «разрешить» (resolve) через адаптер.

Чтобы добавить нового провайдера, напишите функцию resolve_xxx(camera) и
добавьте её в RESOLVERS. Если у провайдера есть API скриншотов (готовый JPEG
без декодирования видео), добавьте функцию в SNAPSHOTS: checker попробует её первой.
"""
import re
import threading
import time
from urllib.parse import urlsplit

import requests

TIMEOUT = 10
HEADERS = {"User-Agent": "Mozilla/5.0 (dataset-service prototype)"}


class Unsupported(Exception):
    """Для этой камеры пока нет способа получить прямой поток."""


def resolve_interra(cam) -> str:
    # https://online.interra.ru/api/v1/cameras/<id> отдаёт JSON со свежим m3u8
    if not cam["refresh_url"]:
        return cam["stream_url"]
    r = requests.get(cam["refresh_url"], timeout=TIMEOUT, headers=HEADERS)
    r.raise_for_status()
    return r.json()["m3u8"]


def resolve_flussonic_embed(cam) -> str:
    # Flussonic (Уфанет, Квант-Телеком, ...): .../embed.html?token=... -> .../index.m3u8?token=...
    url = cam["embed_url"]
    return re.sub(r"/embed\.html", "/index.m3u8", url, count=1)


# ---------- Уфанет (maps.ufanet.ru) ----------
# Страница карты (например, http://maps.ufanet.ru/ufa) рендерится на сервере и содержит
# все камеры раздела прямо в JS: marker.name / server / number / token.
# Токены периодически меняются, поэтому страницу перечитываем (кэш на 10 минут).
# Поток:     http://<server>/<number>/index.m3u8?token=<token>
# Скриншот:  http://cams.ufanet.ru/api/v0/screenshots/<number>.jpg?token=<token>  (полный размер)

UFANET_CACHE_TTL = 600
_UFANET_MARKER = re.compile(
    r"marker\.server = '([^']+)';\s*marker\.number = '([^']+)';\s*marker\.token = '([^']+)'"
)
_ufanet_cache: dict[str, tuple[float, dict]] = {}
_ufanet_lock = threading.Lock()


def _ufanet_section(cam) -> tuple[str, str]:
    """Возвращает (URL страницы раздела, номер камеры)."""
    parts = urlsplit(cam["source_page"] or "")
    number = parts.fragment
    if not number and cam["stream_url"]:  # http://<server>/<number>/index.m3u8?token=...
        number = urlsplit(cam["stream_url"]).path.strip("/").split("/")[0]
    if not parts.path or not number:
        raise Unsupported("Уфанет: не удалось определить раздел карты или номер камеры")
    host = parts.hostname
    if host not in ("maps.ufanet.ru", "maps.vltele.com"):
        raise Unsupported("Неизвестный домен карты провайдера")
    return f"{parts.scheme}://{host}{parts.path}", number


def _ufanet_markers(page_url: str, *, refresh=False) -> dict:
    with _ufanet_lock:  # страница весит ~2 МБ: качаем один раз на все потоки
        cached = _ufanet_cache.get(page_url)
        ttl = 60 if refresh else UFANET_CACHE_TTL
        if cached and time.time() - cached[0] < ttl:
            return cached[1]
        headers = {**HEADERS, "Cache-Control": "no-cache"} if refresh else HEADERS
        r = requests.get(page_url, timeout=30, headers=headers)
        r.raise_for_status()
        markers = {num: (server, token) for server, num, token in _UFANET_MARKER.findall(r.text)}
        if not markers:
            raise RuntimeError(f"На странице {page_url} не найдено камер (сменилась вёрстка или доступ закрыт)")
        _ufanet_cache[page_url] = (time.time(), markers)
        return markers


def _ufanet_lookup(cam, *, refresh=False) -> tuple[str, str, str]:
    page_url, number = _ufanet_section(cam)
    found = _ufanet_markers(page_url, refresh=refresh).get(number)
    if not found:
        raise Unsupported(f"Уфанет: камеры {number} больше нет на карте")
    server, token = found
    return server, number, token


def resolve_ufanet(cam, *, refresh=False) -> str:
    server, number, token = _ufanet_lookup(cam, refresh=refresh)
    return f"http://{server}/{number}/index.m3u8?token={token}"


def snapshot_ufanet(cam) -> str:
    _, number, token = _ufanet_lookup(cam)
    return f"http://cams.ufanet.ru/api/v0/screenshots/{number}.jpg?token={token}"


# ---------- общий случай ----------

def resolve_default(cam) -> str:
    if cam["stream_url"]:
        return cam["stream_url"]
    embed = cam["embed_url"] or ""
    if "ivideon.com" in embed:
        raise Unsupported("Ivideon: прямой поток из embed-плеера не извлекается")
    if "/embed.html" in embed:
        return resolve_flussonic_embed(cam)
    raise Unsupported("Нет прямой ссылки на поток")


RESOLVERS = {
    "Интерра": resolve_interra,
    "Уфанет": resolve_ufanet,
}
SNAPSHOTS = {
    "Уфанет": snapshot_ufanet,
}


def resolve(cam, *, refresh=False) -> str:
    resolver = RESOLVERS.get((cam["provider"] or "").strip(), resolve_default)
    url = resolve_ufanet(cam, refresh=True) if refresh and resolver is resolve_ufanet else resolver(cam)
    if not url:
        raise Unsupported("Адаптер не вернул ссылку")
    return url


def snapshot_url(cam) -> str | None:
    """URL готового JPEG-кадра, если провайдер такое умеет, иначе None."""
    fn = SNAPSHOTS.get((cam["provider"] or "").strip())
    return fn(cam) if fn else None
