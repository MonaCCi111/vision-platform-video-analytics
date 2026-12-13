"""Метки камер: справочник (парковка, остановка, дорога…) и назначение камерам."""
import re

from fastapi import APIRouter, HTTPException, Request
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, field_validator

from . import audit_log, db

router = APIRouter(prefix="/api/labels")


class LabelIn(BaseModel):
    name: str
    color: str = "#39755a"
    is_exclusive: bool = False  # метка не сочетается с другими, например «Не подходит»

    @field_validator("name")
    @classmethod
    def _name(cls, v):
        v = v.strip()
        if not v or len(v) > 60:
            raise ValueError("название метки: от 1 до 60 символов")
        return v

    @field_validator("color")
    @classmethod
    def _color(cls, v):
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
            raise ValueError("цвет метки в формате #rrggbb")
        return v


@router.get("")
def list_labels():
    with db.connect() as con:
        return con.execute(
            """SELECT l.id, l.name, l.color, l.is_exclusive, l.sort_order, COUNT(cl.camera_id) AS cameras
               FROM labels l LEFT JOIN camera_labels cl ON cl.label_id = l.id
               GROUP BY l.id ORDER BY l.sort_order, l.id""").fetchall()


@router.post("", status_code=201)
def add_label(label: LabelIn, request: Request):
    with db.connect() as con:
        audit_log.begin_audit(con, request, "registry_label")
        row = con.execute(
            """INSERT INTO labels (name, color, is_exclusive, sort_order)
               VALUES (%s, %s, %s, (SELECT COALESCE(MAX(sort_order), 0) + 1 FROM labels))
               ON CONFLICT DO NOTHING RETURNING *""",
            (label.name, label.color, label.is_exclusive)).fetchone()
    if not row:
        raise HTTPException(409, "Такая метка уже есть")
    return row


@router.put("/{label_id}")
def edit_label(label_id: int, label: LabelIn, request: Request):
    try:
        with db.connect() as con:
            audit_log.begin_audit(con, request, "registry_label")
            row = con.execute("UPDATE labels SET name = %s, color = %s, is_exclusive = %s WHERE id = %s RETURNING *",
                              (label.name, label.color, label.is_exclusive, label_id)).fetchone()
    except UniqueViolation:
        raise HTTPException(409, "Такая метка уже есть") from None
    if not row:
        raise HTTPException(404, "Метка не найдена")
    return row


@router.delete("/{label_id}", status_code=204)
def delete_label(label_id: int, request: Request):
    """Удаляет метку из справочника и снимает её со всех камер."""
    with db.connect() as con:
        audit_log.begin_audit(con, request, "registry_label")
        if not con.execute("DELETE FROM labels WHERE id = %s", (label_id,)).rowcount:
            raise HTTPException(404, "Метка не найдена")


def set_camera_labels(con, camera_id: int, label_ids: list[int]) -> dict[str, list[int]] | None:
    """Заменяет набор меток камеры. Исключающая метка («Не подходит») снимает остальные."""
    ids = set(label_ids)
    rows = con.execute("SELECT id, is_exclusive FROM labels WHERE id = ANY(%s)", (list(ids),)).fetchall()
    if len(rows) != len(ids):
        raise HTTPException(422, "Такой метки нет")
    exclusive = [r["id"] for r in rows if r["is_exclusive"]]
    if exclusive:
        ids = {exclusive[0]}
    previous = {row["label_id"] for row in con.execute(
        "SELECT label_id FROM camera_labels WHERE camera_id=%s", (camera_id,))}
    if previous == ids:
        return None
    con.execute("DELETE FROM camera_labels WHERE camera_id = %s", (camera_id,))
    for label_id in ids:
        con.execute("INSERT INTO camera_labels (camera_id, label_id) VALUES (%s, %s)", (camera_id, label_id))
    return {"before": sorted(previous), "after": sorted(ids)}
