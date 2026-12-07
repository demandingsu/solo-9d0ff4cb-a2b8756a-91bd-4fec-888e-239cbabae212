"""验收判定逻辑。

规则（全部基于"有效"读数，作废读数不参与）：
1. 每组内须有实测通路连起所有端子 —— 组内端子须落在同一连通分量；
2. 每两组间须测到断开 —— 每对组之间至少一笔"断"读数；
3. 跨组导通判不合格 —— 实测通路（含经未分组端子的间接通路）不得连通不同组；
4. 一对端子报断却能沿实测通路相连 —— 冲突，不出单，并给出足以复测冲突的一组读数
   （报断读数本身 + 连通路径上的每一笔"通"读数）。

补记或作废读数后重判：仍合格则沿用原验收单号；失格立即撤单；恢复合格后签新号。
"""
from __future__ import annotations

import json
from collections import deque
from datetime import datetime, timezone


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class UnionFind:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def load_groups(conn) -> list[dict]:
    groups = []
    for row in conn.execute("SELECT id, name FROM groups ORDER BY id").fetchall():
        terminals = [
            r["terminal"]
            for r in conn.execute(
                "SELECT terminal FROM group_terminals WHERE group_id=? ORDER BY terminal",
                (row["id"],),
            ).fetchall()
        ]
        groups.append({"id": row["id"], "name": row["name"], "terminals": terminals})
    return groups


def load_active_readings(conn) -> list[dict]:
    return [
        dict(r)
        for r in conn.execute(
            "SELECT id, terminal_a, terminal_b, result FROM readings "
            "WHERE status='active' ORDER BY id"
        ).fetchall()
    ]


def _cert_to_dict(row) -> dict:
    return {
        "number": row["number"],
        "status": row["status"],
        "issued_at": row["issued_at"],
        "revoked_at": row["revoked_at"],
        "revoke_reason": json.loads(row["revoke_reason"]) if row["revoke_reason"] else None,
    }


def current_certificate(conn) -> dict | None:
    row = conn.execute(
        "SELECT * FROM certificates WHERE status='valid' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return _cert_to_dict(row) if row else None


def evaluate(conn) -> dict:
    groups = load_groups(conn)
    readings = load_active_readings(conn)
    connected = [r for r in readings if r["result"] == "connected"]
    disconnected = [r for r in readings if r["result"] == "disconnected"]

    uf = UnionFind()
    for r in connected:
        uf.union(r["terminal_a"], r["terminal_b"])
    for g in groups:  # 确保未出现在任何读数中的组内端子也入集
        for t in g["terminals"]:
            uf.find(t)

    # 规则 1：组内连通性
    missing_group_evidence = []
    for g in groups:
        components: dict[str, list[str]] = {}
        for t in g["terminals"]:
            components.setdefault(uf.find(t), []).append(t)
        if len(components) > 1:
            missing_group_evidence.append(
                {
                    "group_id": g["id"],
                    "group": g["name"],
                    "components": sorted(sorted(c) for c in components.values()),
                    "detail": "组内端子未被实测通路全部连通，缺组内通路证据",
                }
            )

    # 规则 3：跨组导通（同一连通分量落入两个及以上组）
    gid2name = {g["id"]: g["name"] for g in groups}
    gid2terminals = {g["id"]: g["terminals"] for g in groups}
    root2gids: dict[str, set[int]] = {}
    for g in groups:
        for t in g["terminals"]:
            root2gids.setdefault(uf.find(t), set()).add(g["id"])
    cross_group_continuity = []
    for gids in root2gids.values():
        if len(gids) > 1:
            cross_group_continuity.append(
                {
                    "groups": sorted(gid2name[i] for i in gids),
                    "terminals": sorted({t for i in gids for t in gid2terminals[i]}),
                    "detail": "实测通路把不同组的端子连在一起，跨组导通",
                }
            )

    # 规则 2：每两组之间至少一笔"断"读数
    missing_pair_evidence = []
    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            ta = set(groups[i]["terminals"])
            tb = set(groups[j]["terminals"])
            has_gap_reading = any(
                (r["terminal_a"] in ta and r["terminal_b"] in tb)
                or (r["terminal_a"] in tb and r["terminal_b"] in ta)
                for r in disconnected
            )
            if not has_gap_reading:
                missing_pair_evidence.append(
                    {
                        "group_a": groups[i]["name"],
                        "group_b": groups[j]["name"],
                        "detail": "两组之间缺少实测断开读数",
                    }
                )

    # 规则 4：报断却间接导通的冲突，并给出复测读数集
    adjacency: dict[str, list[tuple[str, int]]] = {}
    for r in connected:
        adjacency.setdefault(r["terminal_a"], []).append((r["terminal_b"], r["id"]))
        adjacency.setdefault(r["terminal_b"], []).append((r["terminal_a"], r["id"]))

    def shortest_path(a: str, b: str) -> tuple[list[str], list[int]] | None:
        queue = deque([(a, [a], [])])
        seen = {a}
        while queue:
            node, tpath, rpath = queue.popleft()
            if node == b:
                return tpath, rpath
            for nxt, rid in adjacency.get(node, []):
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append((nxt, tpath + [nxt], rpath + [rid]))
        return None

    conflicts = []
    for r in disconnected:
        a, b = r["terminal_a"], r["terminal_b"]
        if uf.find(a) == uf.find(b):
            found = shortest_path(a, b)
            tpath, rpath = found if found else ([a, b], [])
            conflicts.append(
                {
                    "reading_id": r["id"],
                    "terminal_a": a,
                    "terminal_b": b,
                    "path": tpath,
                    "retest_reading_ids": rpath + [r["id"]],
                    "detail": "该对端子报断，却能沿实测通路相连；"
                    "复测读数=报断读数+路径上各笔通路读数",
                }
            )

    qualified = (
        len(groups) > 0
        and not missing_group_evidence
        and not missing_pair_evidence
        and not cross_group_continuity
        and not conflicts
    )
    return {
        "qualified": qualified,
        "group_count": len(groups),
        "missing_group_evidence": missing_group_evidence,
        "missing_pair_evidence": missing_pair_evidence,
        "cross_group_continuity": cross_group_continuity,
        "conflicts": conflicts,
        "valid_certificate": current_certificate(conn),
    }


def _failure_reason(ev: dict) -> str:
    return json.dumps(
        {
            "missing_group_evidence": ev["missing_group_evidence"],
            "missing_pair_evidence": ev["missing_pair_evidence"],
            "cross_group_continuity": ev["cross_group_continuity"],
            "conflicts": ev["conflicts"],
        },
        ensure_ascii=False,
    )


def reevaluate_and_enforce(conn) -> tuple[dict, str | None]:
    """分组或读数变更后重判：有效验收单一旦失格立即撤单；仍合格则沿用原号。"""
    ev = evaluate(conn)
    revoked = None
    cert = ev["valid_certificate"]
    if cert and not ev["qualified"]:
        conn.execute(
            "UPDATE certificates SET status='revoked', revoked_at=?, revoke_reason=? "
            "WHERE number=?",
            (utcnow(), _failure_reason(ev), cert["number"]),
        )
        revoked = cert["number"]
        ev["valid_certificate"] = None
    return ev, revoked


def sign_certificate(conn) -> tuple[dict | None, dict]:
    """签单：证据不齐或存在冲突则拒签；已有有效单则沿用原号；否则签新号。"""
    ev = evaluate(conn)
    if not ev["qualified"]:
        return None, ev
    if ev["valid_certificate"]:
        return {"certificate": ev["valid_certificate"], "kept": True}, ev
    cur = conn.execute(
        "INSERT INTO certificates (number, status, issued_at, snapshot) "
        "SELECT printf('ACC-%04d', COALESCE(MAX(id), 0) + 1), 'valid', ?, '' "
        "FROM certificates",
        (utcnow(),),
    )
    cid = cur.lastrowid
    snapshot = {
        "groups": load_groups(conn),
        "active_reading_ids": [r["id"] for r in load_active_readings(conn)],
    }
    conn.execute(
        "UPDATE certificates SET snapshot=? WHERE id=?",
        (json.dumps(snapshot, ensure_ascii=False), cid),
    )
    row = conn.execute("SELECT * FROM certificates WHERE id=?", (cid,)).fetchone()
    return {"certificate": _cert_to_dict(row), "kept": False}, ev
