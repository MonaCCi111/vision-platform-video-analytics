"""Тестам нужна пустая база PostgreSQL: TEST_DATABASE_URL=postgresql://user:pass@host:port/db.
ОБЕ схемы public и camera_registry пересоздаются. Только отдельная тестовая БД! Seed камер не загружается."""
import os
import sys
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[1]
URL = os.getenv("TEST_DATABASE_URL")
if not URL:
    pytest.exit("Задайте TEST_DATABASE_URL", returncode=2)
os.environ["DATABASE_URL"] = URL
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session")
def schema():
    with psycopg.connect(URL, autocommit=True) as con:
        name=con.execute('SELECT current_database()').fetchone()[0]
        if not name.startswith('vision_test_'):
            pytest.fail('Registry integration tests reset both schemas: use a dedicated vision_test_* database')
        con.execute("DROP SCHEMA IF EXISTS camera_registry CASCADE")
        con.execute("DROP SCHEMA public CASCADE")
        con.execute("CREATE SCHEMA public")
        for file in sorted((ROOT.parent/'api-server'/'migrations').glob('*.up.sql')):
            con.execute(file.read_text(encoding='utf-8-sig'))
        for file in sorted((ROOT/'migrations').glob('*.up.sql')):
            if file.name.startswith('000002'): continue  # isolated test data, not the public seed catalogue
            con.execute(file.read_text(encoding='utf-8-sig'))



@pytest.fixture
def clean_db(schema):
    with psycopg.connect(URL, autocommit=True) as con:
        con.execute("TRUNCATE public.camera_media_bindings, public.cameras CASCADE")
        con.execute("TRUNCATE camera_registry.creation_requests, camera_registry.cameras RESTART IDENTITY CASCADE")
        con.execute("DELETE FROM camera_registry.labels WHERE sort_order > 5")
