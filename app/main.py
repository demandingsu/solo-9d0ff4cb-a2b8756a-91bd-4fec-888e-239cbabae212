"""FastAPI 入口：无源线束验收服务。/docs 提供交互式演示。"""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import RedirectResponse

from . import logic
from .db import connect, init_db
from .schemas import GroupCreate, ReadingCreate


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="无源线束验收",
    version="1.0.0",
    lifespan=lifespan,
    description=(
        "展台装灯前的无源线束验收：按图录入应相通的端子组，逐笔登记两端子通/断读数；"
        "每组内须有实测通路连起所有端子，每两组间须测到断开，证据齐且无冲突才签单；"
        "补记或作废读数后自动重判，失格立即撤单，恢复合格后签新号；"
        "装配台凭单号查询验收单是否有效。"
    ),
)


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse("/docs")


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"status": "ok"}


# ---------- 端子分组 ----------


@app.post("/groups", status_code=201, tags=["端子分组"])
def create_group(body: GroupCreate):
    """按图录入一组应相通的端子。端子在全表唯一（只能属于一个组）。"""
    with connect() as conn:
        if conn.execute("SELECT 1 FROM groups WHERE name=?", (body.name,)).fetchone():
            raise HTTPException(409, f"组名已存在: {body.name}")
        taken = [
            t
            for t in body.terminals
            if conn.execute(
                "SELECT 1 FROM group_terminals WHERE terminal=?", (t,)
            ).fetchone()
        ]
        if taken:
            raise HTTPException(409, f"端子已属于其他组: {taken}")
        cur = conn.execute(
            "INSERT INTO groups (name, created_at) VALUES (?, ?)",
            (body.name, logic.utcnow()),
        )
        gid = cur.lastrowid
        conn.executemany(
            "INSERT INTO group_terminals (group_id, terminal) VALUES (?, ?)",
            [(gid, t) for t in body.terminals],
        )
        ev, revoked = logic.reevaluate_and_enforce(conn)
        return {
            "id": gid,
            "name": body.name,
            "terminals": body.terminals,
            "evaluation": ev,
            "revoked_certificate": revoked,
        }


@app.get("/groups", tags=["端子分组"])
def list_groups():
    with connect() as conn:
        return logic.load_groups(conn)


# ---------- 实测通断读数 ----------


@app.post("/readings", status_code=201, tags=["实测读数"])
def create_reading(body: ReadingCreate):
    """登记一笔两端子通/断读数，登记后立即重判；若有效验收单失格则立即撤单。"""
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO readings (terminal_a, terminal_b, result, note, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (body.terminal_a, body.terminal_b, body.result, body.note, logic.utcnow()),
        )
        rid = cur.lastrowid
        ev, revoked = logic.reevaluate_and_enforce(conn)
        return {
            "id": rid,
            "terminal_a": body.terminal_a,
            "terminal_b": body.terminal_b,
            "result": body.result,
            "status": "active",
            "evaluation": ev,
            "revoked_certificate": revoked,
        }


@app.get("/readings", tags=["实测读数"])
def list_readings(status: Literal["active", "voided"] | None = None):
    sql = (
        "SELECT id, terminal_a, terminal_b, result, status, note, created_at, voided_at "
        "FROM readings"
    )
    params: tuple = ()
    if status:
        sql += " WHERE status=?"
        params = (status,)
    sql += " ORDER BY id"
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


@app.post("/readings/{reading_id}/void", tags=["实测读数"])
def void_reading(reading_id: int):
    """作废一笔读数并重判；失格即撤单，恢复合格后可签新号。"""
    with connect() as conn:
        row = conn.execute(
            "SELECT status FROM readings WHERE id=?", (reading_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(404, "读数不存在")
        if row["status"] == "voided":
            raise HTTPException(409, "读数已作废")
        conn.execute(
            "UPDATE readings SET status='voided', voided_at=? WHERE id=?",
            (logic.utcnow(), reading_id),
        )
        ev, revoked = logic.reevaluate_and_enforce(conn)
        return {
            "id": reading_id,
            "status": "voided",
            "evaluation": ev,
            "revoked_certificate": revoked,
        }


# ---------- 判定与验收单 ----------


@app.get("/evaluation", tags=["验收判定"])
def get_evaluation():
    """当前判定：是否合格、缺证据的组/组间、跨组导通、报断却间接导通的冲突。"""
    with connect() as conn:
        return logic.evaluate(conn)


@app.post("/certificates", tags=["验收单"])
def sign_certificate(response: Response):
    """签发验收单：证据齐且无冲突才出单；已有有效单则沿用原号，否则签新号。"""
    with connect() as conn:
        result, ev = logic.sign_certificate(conn)
        if result is None:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "证据不齐或存在冲突，不予签单",
                    "evaluation": ev,
                },
            )
        response.status_code = 200 if result["kept"] else 201
        return {**result, "evaluation": ev}


@app.get("/certificates", tags=["验收单"])
def list_certificates():
    with connect() as conn:
        rows = conn.execute("SELECT * FROM certificates ORDER BY id").fetchall()
        return [logic._cert_to_dict(r) for r in rows]


@app.get("/certificates/{number}", tags=["验收单"])
def get_certificate(number: str):
    """装配台凭单号查询验收单是否有效（valid=true 方可上线装配）。"""
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM certificates WHERE number=?", (number,)
        ).fetchone()
        if row is None:
            raise HTTPException(404, "验收单号不存在")
        cert = logic._cert_to_dict(row)
        return {
            **cert,
            "valid": cert["status"] == "valid",
            "snapshot": json.loads(row["snapshot"]) if row["snapshot"] else None,
        }
