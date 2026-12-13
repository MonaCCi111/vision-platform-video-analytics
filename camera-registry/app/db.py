"""Хранилище реестра камер: PostgreSQL ParkTrack, отдельная схема camera_registry.

В ParkTrack уже есть своя таблица cameras (камеры анализа парковок) с другими полями,
поэтому у реестра своя схема. Таблицы создают миграции из папки migrations/.
"""
import os
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
THUMBS_DIR = DATA_DIR / "thumbs"
SMALL_DIR = THUMBS_DIR / "small"   # уменьшенные превью для сетки (быстро грузятся через туннель)
SMALL_WIDTH = 480
DATABASE_URL = os.getenv("DATABASE_URL", "")
SCHEMA = "camera_registry"
CAMERA_LOCK = 7173  # класс advisory-блокировок: одна операция с видеоисточником камеры за раз


def init() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    THUMBS_DIR.mkdir(exist_ok=True)
    SMALL_DIR.mkdir(exist_ok=True)


@contextmanager
def connect():
    """Транзакция: при выходе из блока фиксируется, при исключении откатывается."""
    with psycopg.connect(DATABASE_URL, row_factory=dict_row, options=f"-c search_path={SCHEMA}") as con:
        yield con


def lock_camera(con, camera_id: int) -> None:
    """Блокирует камеру до конца транзакции (между потоками и процессами сервиса)."""
    con.execute("SELECT pg_advisory_xact_lock(%s, %s)", (CAMERA_LOCK, camera_id))


def thumb_path(camera_id: int) -> Path:
    return THUMBS_DIR / f"{camera_id}.jpg"


def small_path(camera_id: int) -> Path:
    return SMALL_DIR / f"{camera_id}.jpg"


def sync_thumbs() -> None:
    """Сбрасывает has_thumb у камер, чей файл превью пропал (или не записался)."""
    with connect() as con:
        ids = [r["id"] for r in con.execute("SELECT id FROM cameras WHERE has_thumb")]
        missing = [i for i in ids if not thumb_path(i).exists()]
        if missing:
            con.execute("UPDATE cameras SET has_thumb = FALSE WHERE id = ANY(%s)", (missing,))
    if missing:
        print(f"Превью не найдено у {len(missing)} камер — они будут перепроверены")
