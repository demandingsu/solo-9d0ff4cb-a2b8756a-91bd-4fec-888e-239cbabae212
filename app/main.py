"""FastAPI 入口：无源线束验收 + 转接板排线服务。/docs 提供交互式演示。"""
from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import RedirectResponse

from . import adapter, logic
from .db import connect, init_db
from .schemas import (
    CrimpReportCreate,
    GroupCreate,
    JumpersRegister,
    ReadingCreate,
    RelayHolesCreate,
    TestPointCreate,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="无源线束验收",
    version="1.1.0",
    lifespan=lifespan,
    description=(
        "展台装灯前的无源线束验收：按图录入应相通的端子组，逐笔登记两端子通/断读数；"
        "每组内须有实测通路连起所有端子，每两组间须测到断开，证据齐且无冲突才签单；"
        "补记或作废读数后自动重判，失格立即撤单，恢复合格后签新号；"
        "装配台凭单号查询验收单是否有效。"
        "旧夹具测新线束时加转接板：录入夹具各测孔要测的组、可用中转孔、"
        "跳线能接的孔对（注明哪些已有成品），自动排出整张接线图"
        "（每测孔接本组一根针，可直连或经一个中转孔，各路不共用孔），"
        "列出要现压的跳线与剩余中转孔；补报现场已压跳线后按实物重排，"
        "每根已压跳线必须用在成品接线中；排不全则保留实报、停用旧图，"
        "并指出卡住的测孔或跳线。"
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
        clash = [t for t in body.terminals if t in adapter.adapter_hole_names(conn)]
        if clash:
            raise HTTPException(409, f"端子名与转接板孔位重名: {clash}")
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


# ---------- 转接板排线 ----------


@app.post("/adapter/test-points", status_code=201, tags=["转接板排线"])
def add_test_point(body: TestPointCreate):
    """录入夹具测孔及其要测的端子组。孔名全板唯一（不与中转孔、线束针重名）。"""
    with connect() as conn:
        if not conn.execute(
            "SELECT 1 FROM groups WHERE name=?", (body.group,)
        ).fetchone():
            raise HTTPException(404, f"端子组不存在: {body.group}")
        if body.name in adapter.all_hole_names(conn):
            raise HTTPException(409, f"孔名已被占用: {body.name}")
        cur = conn.execute(
            "INSERT INTO adapter_test_points (name, group_name, created_at) "
            "VALUES (?, ?, ?)",
            (body.name, body.group, logic.utcnow()),
        )
        return {"id": cur.lastrowid, "name": body.name, "group": body.group}


@app.post("/adapter/relay-holes", status_code=201, tags=["转接板排线"])
def add_relay_holes(body: RelayHolesCreate):
    """批量录入可用的中转孔。孔名全板唯一。"""
    with connect() as conn:
        existing = adapter.all_hole_names(conn)
        taken = [n for n in body.names if n in existing]
        if taken:
            raise HTTPException(409, f"孔名已被占用: {taken}")
        now = logic.utcnow()
        for name in body.names:
            conn.execute(
                "INSERT INTO adapter_relay_holes (name, created_at) VALUES (?, ?)",
                (name, now),
            )
        return {"relays": body.names}


@app.post("/adapter/jumpers", tags=["转接板排线"])
def register_jumpers(body: JumpersRegister):
    """录入跳线能接的孔对，注明哪些已有成品（in_stock=true 免现压）。

    同一孔对重复录入时更新成品标记。孔对两端须是已登记的孔
    （测孔、中转孔或线束针）。
    """
    with connect() as conn:
        holes = adapter.all_hole_names(conn)
        unknown = sorted({h for p in body.pairs for h in (p.hole_a, p.hole_b)} - holes)
        if unknown:
            raise HTTPException(409, f"孔对引用了未登记的孔: {unknown}")
        now = logic.utcnow()
        out = []
        for p in body.pairs:
            a, b = adapter.pair_key(p.hole_a, p.hole_b)
            row = conn.execute(
                "SELECT id FROM adapter_jumpers WHERE hole_a=? AND hole_b=?", (a, b)
            ).fetchone()
            if row:
                conn.execute(
                    "UPDATE adapter_jumpers SET in_stock=? WHERE id=?",
                    (int(p.in_stock), row["id"]),
                )
                created = False
            else:
                conn.execute(
                    "INSERT INTO adapter_jumpers (hole_a, hole_b, in_stock, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    (a, b, int(p.in_stock), now),
                )
                created = True
            out.append(
                {"hole_a": a, "hole_b": b, "in_stock": p.in_stock, "created": created}
            )
        return {"pairs": out}


@app.get("/adapter/board", tags=["转接板排线"])
def get_board():
    """整板现状：测孔、中转孔、跳线目录（含成品标记）、实报已压跳线、现用接线图号。"""
    with connect() as conn:
        active = conn.execute(
            "SELECT id FROM adapter_plans WHERE status='active' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return {
            "test_points": [
                dict(r)
                for r in conn.execute(
                    'SELECT id, name, group_name AS "group", created_at '
                    "FROM adapter_test_points ORDER BY id"
                )
            ],
            "relay_holes": [
                dict(r)
                for r in conn.execute(
                    "SELECT id, name, created_at FROM adapter_relay_holes ORDER BY id"
                )
            ],
            "jumpers": [
                {
                    "hole_a": r["hole_a"],
                    "hole_b": r["hole_b"],
                    "in_stock": bool(r["in_stock"]),
                }
                for r in conn.execute(
                    "SELECT hole_a, hole_b, in_stock FROM adapter_jumpers ORDER BY id"
                )
            ],
            "crimped_reports": [
                dict(r)
                for r in conn.execute(
                    "SELECT id, hole_a, hole_b, created_at "
                    "FROM adapter_crimp_reports ORDER BY id"
                )
            ],
            "active_plan": active["id"] if active else None,
        }


@app.post("/adapter/plan", tags=["转接板排线"])
def make_plan(response: Response):
    """按当前板况与实报已压跳线排接线图。

    每个测孔接本组一根针（直连或经一个中转孔），各路不得共用孔，
    已压跳线必须全部用上。结果与现用图一致则沿用（kept=true）。
    排不全则 409：实报保留、现用图停用，并指出卡住的测孔或跳线。
    """
    with connect() as conn:
        diagram, detail, kept = adapter.attempt_plan(conn)
    if diagram is None:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "排不全：实报保留"
                + ("，现用接线图已停用" if detail["disabled_plan"] else ""),
                **detail,
            },
        )
    response.status_code = 200 if kept else 201
    return {**diagram, "kept": kept}


@app.get("/adapter/plan", tags=["转接板排线"])
def get_plan():
    """最新一张接线图（含停用原因）；还没有排过图则 404。"""
    with connect() as conn:
        row = conn.execute("SELECT id FROM adapter_plans ORDER BY id DESC LIMIT 1").fetchone()
        if row is None:
            raise HTTPException(404, "还没有接线图")
        return adapter.plan_diagram(conn, row["id"])


@app.get("/adapter/plans", tags=["转接板排线"])
def list_plans():
    """接线图历史：active=现用，superseded=被取代，disabled=排不全被停用。"""
    with connect() as conn:
        return [
            {
                "plan_id": r["id"],
                "status": r["status"],
                "created_at": r["created_at"],
                "closed_at": r["closed_at"],
                "reason": json.loads(r["reason"]) if r["reason"] else None,
            }
            for r in conn.execute(
                "SELECT id, status, created_at, closed_at, reason "
                "FROM adapter_plans ORDER BY id"
            )
        ]


@app.post("/adapter/crimped", tags=["转接板排线"])
def report_crimped(body: CrimpReportCreate, response: Response):
    """补报现场已压接的跳线，随后按实物重排：每根已压跳线必须用在成品接线中。

    排不全则 409：实报保留、现用图停用，并指出卡住的测孔或跳线。
    """
    with connect() as conn:
        holes = adapter.all_hole_names(conn)
        unknown = sorted({h for p in body.pairs for h in (p.hole_a, p.hole_b)} - holes)
        if unknown:
            raise HTTPException(409, f"孔对引用了未登记的孔: {unknown}")
        now = logic.utcnow()
        reported, already = [], []
        for p in body.pairs:
            a, b = adapter.pair_key(p.hole_a, p.hole_b)
            if conn.execute(
                "SELECT 1 FROM adapter_crimp_reports WHERE hole_a=? AND hole_b=?", (a, b)
            ).fetchone():
                already.append([a, b])
                continue
            conn.execute(
                "INSERT INTO adapter_crimp_reports (hole_a, hole_b, created_at) "
                "VALUES (?, ?, ?)",
                (a, b, now),
            )
            reported.append([a, b])
        diagram, detail, kept = adapter.attempt_plan(conn)
    if diagram is None:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "排不全：实报已保留"
                + ("，现用接线图已停用" if detail["disabled_plan"] else ""),
                "reported": reported,
                "already_reported": already,
                "reports_kept": True,
                **detail,
            },
        )
    response.status_code = 201 if reported else 200
    return {
        "reported": reported,
        "already_reported": already,
        "kept": kept,
        "plan": diagram,
    }
