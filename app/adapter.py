"""转接板排线：把夹具测孔经跳线接到本组线束针（可经一个中转孔）。

规则：
- 每个测孔接本组一根针：直连（测孔—针一根跳线）或经一个中转孔
  （测孔—中转、中转—针两根跳线）；
- 各路不得共用孔（测孔、中转孔、针脚都不能被两路复用）；
- 只有目录中的孔对能跳线；目录注明哪些跳线已有成品（免现压）；
- 现场补报的已压跳线必须全部用在成品接线中；排不全则保留实报、
  停用旧图，并指出卡住的测孔或跳线。
"""
from __future__ import annotations

import json

from .logic import load_groups, utcnow


def pair_key(a: str, b: str) -> tuple[str, str]:
    """孔对规范化（无序）。"""
    return (a, b) if a <= b else (b, a)


def adapter_hole_names(conn) -> set[str]:
    """转接板自有孔名（测孔 + 中转孔），用于和端子名查重。"""
    names = {r["name"] for r in conn.execute("SELECT name FROM adapter_test_points")}
    names |= {r["name"] for r in conn.execute("SELECT name FROM adapter_relay_holes")}
    return names


def all_hole_names(conn) -> set[str]:
    """全板孔名：测孔 + 中转孔 + 各组线束针。"""
    names = adapter_hole_names(conn)
    names |= {r["terminal"] for r in conn.execute("SELECT terminal FROM group_terminals")}
    return names


def load_board(conn) -> dict:
    """当前板况：测孔、中转孔、跳线目录、端子分组、实报已压跳线。"""
    test_points = [
        {"name": r["name"], "group": r["group_name"]}
        for r in conn.execute(
            "SELECT name, group_name FROM adapter_test_points ORDER BY id"
        )
    ]
    relays = [
        r["name"]
        for r in conn.execute("SELECT name FROM adapter_relay_holes ORDER BY id")
    ]
    catalog = {
        (r["hole_a"], r["hole_b"]): bool(r["in_stock"])
        for r in conn.execute("SELECT hole_a, hole_b, in_stock FROM adapter_jumpers")
    }
    groups = {g["name"]: g["terminals"] for g in load_groups(conn)}
    crimped = [
        (r["hole_a"], r["hole_b"])
        for r in conn.execute(
            "SELECT hole_a, hole_b FROM adapter_crimp_reports ORDER BY id"
        )
    ]
    return {
        "test_points": test_points,
        "relays": relays,
        "catalog": catalog,
        "groups": groups,
        "crimped": crimped,
    }


def solve(board: dict) -> dict:
    """排接线图。

    成功返回 {"ok": True, "routes": [{test_point, group, pin, relay}, ...]}；
    排不全返回 {"ok": False, "stuck_test_points": [...], "stuck_jumpers": [...]}。
    """
    test_points = board["test_points"]
    groups = board["groups"]
    relays = board["relays"]
    catalog = board["catalog"]
    tp_group = {tp["name"]: tp["group"] for tp in test_points}
    relay_set = set(relays)
    pin2group = {p: g for g, pins in groups.items() for p in pins}

    def hole_type(h: str) -> str | None:
        if h in tp_group:
            return "T"
        if h in relay_set:
            return "R"
        if h in pin2group:
            return "P"
        return None

    # ---- 已压跳线 → 强制约束 ----
    stuck_jumpers: list[dict] = []
    oriented = []  # (pair, kind, x, y)：TP=测孔-针 / TR=测孔-中转 / RP=中转-针
    for a, b in board["crimped"]:
        pair = pair_key(a, b)
        ta, tb = hole_type(a), hole_type(b)
        if ta is None or tb is None:
            stuck_jumpers.append({"pair": list(pair), "reason": "孔已不存在"})
            continue
        types = {ta, tb}
        if types == {"T", "P"}:
            oriented.append((pair, "TP", a if ta == "T" else b, b if ta == "T" else a))
        elif types == {"T", "R"}:
            oriented.append((pair, "TR", a if ta == "T" else b, b if ta == "T" else a))
        elif types == {"R", "P"}:
            oriented.append((pair, "RP", a if ta == "R" else b, b if ta == "R" else a))
        else:
            stuck_jumpers.append(
                {
                    "pair": list(pair),
                    "reason": "孔型无法用于接线：有效跳线只能是 测孔-针 / 测孔-中转孔 / 中转孔-针",
                }
            )

    usable = []
    for pair, kind, x, y in oriented:
        if pair not in catalog:
            stuck_jumpers.append(
                {"pair": list(pair), "reason": "不在跳线目录中，无法使用"}
            )
            continue
        if kind == "TP":
            group = tp_group[x]
            if y not in groups.get(group, []):
                stuck_jumpers.append(
                    {
                        "pair": list(pair),
                        "reason": f"针脚 {y} 不属于测孔 {x} 的目标组 {group}",
                    }
                )
                continue
        usable.append((pair, kind, x, y))

    # 占用冲突：测孔/针脚至多一根已压跳线；
    # 中转孔至多一根“测孔-中转”加一根“中转-针”（同一路的两段不算冲突）
    claims: dict[str, dict[str, list]] = {"T": {}, "P": {}, "RT": {}, "RP": {}}
    for pair, kind, x, y in usable:
        if kind == "TP":
            claims["T"].setdefault(x, []).append(pair)
            claims["P"].setdefault(y, []).append(pair)
        elif kind == "TR":
            claims["T"].setdefault(x, []).append(pair)
            claims["RT"].setdefault(y, []).append(pair)
        else:
            claims["RP"].setdefault(x, []).append(pair)
            claims["P"].setdefault(y, []).append(pair)
    conflict_holes: dict[tuple, set] = {}
    for bucket in claims.values():
        for hole, pairs in bucket.items():
            if len(pairs) > 1:
                for pair in pairs:
                    conflict_holes.setdefault(pair, set()).add(hole)
    if conflict_holes:
        usable = [u for u in usable if u[0] not in conflict_holes]
        for pair, holes in sorted(conflict_holes.items()):
            stuck_jumpers.append(
                {
                    "pair": list(pair),
                    "reason": "与其他已压跳线争用孔 "
                    + "、".join(sorted(holes))
                    + "，无法都用上",
                }
            )

    # 单根可行性预检（剔除一根只会放宽其他根的约束，迭代到不动点）
    def rebuild_forced():
        fd, fr, frp = {}, {}, {}
        for _, kind, x, y in usable:
            if kind == "TP":
                fd[x] = y
            elif kind == "TR":
                fr[x] = y
            else:
                frp[x] = y
        return fd, fr, frp

    forced_direct, forced_relay, forced_relay_pin = rebuild_forced()
    changed = True
    while changed:
        changed = False
        for u in list(usable):
            pair, kind, x, y = u
            if kind == "TR":
                pins = groups.get(tp_group[x], [])
                ok = any(
                    pair_key(y, p) in catalog and forced_relay_pin.get(y, p) == p
                    for p in pins
                )
                if not ok:
                    stuck_jumpers.append(
                        {
                            "pair": list(pair),
                            "reason": f"中转孔 {y} 没有通向测孔 {x} "
                            f"目标组（{tp_group[x]}）针脚的跳线",
                        }
                    )
                    usable.remove(u)
                    changed = True
            elif kind == "RP":
                group = pin2group[y]
                ok = any(
                    pair_key(tp["name"], x) in catalog
                    and tp["name"] not in forced_direct
                    and forced_relay.get(tp["name"], x) == x
                    for tp in test_points
                    if tp["group"] == group
                )
                if not ok:
                    stuck_jumpers.append(
                        {
                            "pair": list(pair),
                            "reason": f"没有测孔能经中转孔 {x} 接到针 {y}",
                        }
                    )
                    usable.remove(u)
                    changed = True
        if changed:
            forced_direct, forced_relay, forced_relay_pin = rebuild_forced()

    # ---- 每个测孔的候选接法 ----
    def candidates(tp: dict) -> list[dict]:
        t, group = tp["name"], tp["group"]
        pins = groups.get(group, [])
        if t in forced_direct:
            return [
                {"test_point": t, "group": group, "pin": forced_direct[t], "relay": None}
            ]
        if t in forced_relay:
            r = forced_relay[t]
            return [
                {"test_point": t, "group": group, "pin": p, "relay": r}
                for p in pins
                if forced_relay_pin.get(r, p) == p and pair_key(r, p) in catalog
            ]
        cands = [
            {"test_point": t, "group": group, "pin": p, "relay": None}
            for p in pins
            if pair_key(t, p) in catalog
        ]
        for r in relays:
            if pair_key(t, r) not in catalog:
                continue
            if r in forced_relay_pin:
                p = forced_relay_pin[r]
                if p in pins and pair_key(r, p) in catalog:
                    cands.append({"test_point": t, "group": group, "pin": p, "relay": r})
            else:
                cands.extend(
                    {"test_point": t, "group": group, "pin": p, "relay": r}
                    for p in pins
                    if pair_key(r, p) in catalog
                )
        return cands

    cand_map = {tp["name"]: candidates(tp) for tp in test_points}
    order = sorted(test_points, key=lambda tp: (len(cand_map[tp["name"]]), tp["name"]))
    must_relays = set(forced_relay_pin)  # 已压“中转-针”的中转孔必须被用上

    used_pins: set[str] = set()
    used_relays: set[str] = set()
    assignment: dict[str, dict] = {}

    def backtrack(i: int) -> bool:
        if i == len(order):
            return must_relays <= used_relays
        t = order[i]["name"]
        for c in cand_map[t]:
            r = c["relay"]
            if c["pin"] in used_pins or (r and r in used_relays):
                continue
            used_pins.add(c["pin"])
            if r:
                used_relays.add(r)
            assignment[t] = c
            if backtrack(i + 1):
                return True
            used_pins.discard(c["pin"])
            if r:
                used_relays.discard(r)
            del assignment[t]
        return False

    def diagnostics() -> dict:
        """排不全时的定界：在保留全部可用已压跳线的前提下找最大可接集合。"""
        best = {"must": -1, "count": -1, "routes": {}}
        pins_used: set[str] = set()
        relays_used: set[str] = set()
        assign: dict[str, dict] = {}
        total_must = len(must_relays)

        def bt(i: int, count: int) -> None:
            if (total_must, count + len(order) - i) <= (best["must"], best["count"]):
                return
            if i == len(order):
                satisfied = len(must_relays & relays_used)
                if (satisfied, count) > (best["must"], best["count"]):
                    best["must"] = satisfied
                    best["count"] = count
                    best["routes"] = dict(assign)
                return
            t = order[i]["name"]
            for c in cand_map[t]:
                r = c["relay"]
                if c["pin"] in pins_used or (r and r in relays_used):
                    continue
                pins_used.add(c["pin"])
                if r:
                    relays_used.add(r)
                assign[t] = c
                bt(i + 1, count + 1)
                pins_used.discard(c["pin"])
                if r:
                    relays_used.discard(r)
                del assign[t]
            bt(i + 1, count)  # 该测孔不接

        bt(0, 0)
        routed = best["routes"]
        stuck_tps = []
        for tp in test_points:
            t = tp["name"]
            if t in routed:
                continue
            if not cand_map[t]:
                reason = "没有任何可行接法（检查目标组针脚与跳线目录）"
            else:
                reason = "与其他测孔争用孔位，无法全部接通"
            stuck_tps.append({"test_point": t, "group": tp["group"], "reason": reason})
        relays_routed = {rt["relay"] for rt in routed.values() if rt["relay"]}
        extra_stuck = [
            {
                "pair": list(pair_key(r, forced_relay_pin[r])),
                "reason": "与其他已压跳线冲突，没有测孔能经该中转孔接到此针",
            }
            for r in sorted(must_relays - relays_routed)
        ]
        return {"stuck_test_points": stuck_tps, "extra_stuck_jumpers": extra_stuck}

    if not stuck_jumpers and backtrack(0):
        routes = [assignment[tp["name"]] for tp in test_points]
        return {"ok": True, "routes": routes}
    diag = diagnostics()
    return {
        "ok": False,
        "stuck_test_points": diag["stuck_test_points"],
        "stuck_jumpers": sorted(
            stuck_jumpers + diag["extra_stuck_jumpers"], key=lambda s: s["pair"]
        ),
    }


def _route_jumpers(route: dict, catalog: dict, crimped_set: set) -> list[dict]:
    """一路的跳线清单：直连一根；经中转两根。"""
    t, p, r = route["test_point"], route["pin"], route["relay"]
    pairs = [pair_key(t, r), pair_key(r, p)] if r else [pair_key(t, p)]
    return [
        {
            "hole_a": a,
            "hole_b": b,
            "in_stock": catalog.get((a, b), False),
            "already_crimped": (a, b) in crimped_set,
        }
        for a, b in pairs
    ]


def store_plan(conn, board: dict, routes: list[dict]) -> int:
    """存新接线图（现用图转为 superseded），快照各路跳线的成品/已压标记。"""
    now = utcnow()
    conn.execute(
        "UPDATE adapter_plans SET status='superseded', closed_at=? WHERE status='active'",
        (now,),
    )
    cur = conn.execute(
        "INSERT INTO adapter_plans (status, created_at, relays_snapshot) "
        "VALUES ('active', ?, ?)",
        (now, json.dumps(board["relays"], ensure_ascii=False)),
    )
    pid = cur.lastrowid
    crimped_set = {pair_key(a, b) for a, b in board["crimped"]}
    for route in routes:
        conn.execute(
            "INSERT INTO adapter_plan_routes (plan_id, test_point, group_name, pin, relay) "
            "VALUES (?, ?, ?, ?, ?)",
            (pid, route["test_point"], route["group"], route["pin"], route["relay"]),
        )
        for j in _route_jumpers(route, board["catalog"], crimped_set):
            conn.execute(
                "INSERT INTO adapter_plan_jumpers "
                "(plan_id, hole_a, hole_b, in_stock, already_crimped) "
                "VALUES (?, ?, ?, ?, ?)",
                (pid, j["hole_a"], j["hole_b"], int(j["in_stock"]), int(j["already_crimped"])),
            )
    return pid


def disable_active_plan(conn, reason: str) -> int | None:
    """停用现用接线图（排不全时调用），返回被停用的图号。"""
    row = conn.execute(
        "SELECT id FROM adapter_plans WHERE status='active' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None
    conn.execute(
        "UPDATE adapter_plans SET status='disabled', closed_at=?, reason=? WHERE id=?",
        (utcnow(), reason, row["id"]),
    )
    return row["id"]


def _plan_matches(conn, plan_id: int, board: dict, routes: list[dict]) -> bool:
    """新排结果与现用图是否一致（一致则沿用旧图号）。"""
    plan = conn.execute(
        "SELECT relays_snapshot FROM adapter_plans WHERE id=?", (plan_id,)
    ).fetchone()
    if json.loads(plan["relays_snapshot"]) != board["relays"]:
        return False
    old_routes = [
        (r["test_point"], r["group_name"], r["pin"], r["relay"])
        for r in conn.execute(
            "SELECT * FROM adapter_plan_routes WHERE plan_id=? ORDER BY rowid", (plan_id,)
        )
    ]
    new_routes = [(r["test_point"], r["group"], r["pin"], r["relay"]) for r in routes]
    if old_routes != new_routes:
        return False
    crimped_set = {pair_key(a, b) for a, b in board["crimped"]}
    new_jumpers = sorted(
        (j["hole_a"], j["hole_b"], j["in_stock"], j["already_crimped"])
        for route in routes
        for j in _route_jumpers(route, board["catalog"], crimped_set)
    )
    old_jumpers = sorted(
        (j["hole_a"], j["hole_b"], bool(j["in_stock"]), bool(j["already_crimped"]))
        for j in conn.execute(
            "SELECT * FROM adapter_plan_jumpers WHERE plan_id=?", (plan_id,)
        )
    )
    return new_jumpers == old_jumpers


def plan_diagram(conn, plan_id: int) -> dict:
    """整张接线图：各路接法、要现压的跳线、成品/已压跳线、剩余中转孔。"""
    plan = conn.execute("SELECT * FROM adapter_plans WHERE id=?", (plan_id,)).fetchone()
    jmap = {
        (j["hole_a"], j["hole_b"]): j
        for j in conn.execute(
            "SELECT * FROM adapter_plan_jumpers WHERE plan_id=?", (plan_id,)
        )
    }
    routes = []
    for r in conn.execute(
        "SELECT * FROM adapter_plan_routes WHERE plan_id=? ORDER BY rowid", (plan_id,)
    ):
        t, p, relay = r["test_point"], r["pin"], r["relay"]
        pairs = [pair_key(t, relay), pair_key(relay, p)] if relay else [pair_key(t, p)]
        routes.append(
            {
                "test_point": t,
                "group": r["group_name"],
                "pin": p,
                "via": relay,
                "jumpers": [
                    {
                        "hole_a": a,
                        "hole_b": b,
                        "in_stock": bool(jmap[(a, b)]["in_stock"]),
                        "already_crimped": bool(jmap[(a, b)]["already_crimped"]),
                    }
                    for a, b in pairs
                ],
            }
        )
    used = [j for route in routes for j in route["jumpers"]]
    to_crimp = sorted(
        {(j["hole_a"], j["hole_b"]) for j in used if not j["in_stock"] and not j["already_crimped"]}
    )
    stock = sorted({(j["hole_a"], j["hole_b"]) for j in used if j["in_stock"]})
    crimped_used = sorted({(j["hole_a"], j["hole_b"]) for j in used if j["already_crimped"]})
    relays_used = sorted({route["via"] for route in routes if route["via"]})
    relays_all = json.loads(plan["relays_snapshot"])
    return {
        "plan_id": plan["id"],
        "status": plan["status"],
        "created_at": plan["created_at"],
        "closed_at": plan["closed_at"],
        "reason": json.loads(plan["reason"]) if plan["reason"] else None,
        "routes": routes,
        "jumpers_to_crimp": [list(p) for p in to_crimp],
        "stock_jumpers_used": [list(p) for p in stock],
        "crimped_jumpers_used": [list(p) for p in crimped_used],
        "relays_used": relays_used,
        "relays_remaining": sorted(set(relays_all) - set(relays_used)),
    }


def attempt_plan(conn) -> tuple[dict | None, dict | None, bool]:
    """按当前板况与实报重排。

    返回 (diagram, None, kept)；排不全返回 (None, detail, False)，
    此时现用图已停用（detail["disabled_plan"] 为被停用的图号）。
    """
    board = load_board(conn)
    result = solve(board)
    if not result["ok"]:
        detail = {
            "stuck_test_points": result["stuck_test_points"],
            "stuck_jumpers": result["stuck_jumpers"],
        }
        detail["disabled_plan"] = disable_active_plan(
            conn, json.dumps(detail, ensure_ascii=False)
        )
        return None, detail, False
    active = conn.execute(
        "SELECT id FROM adapter_plans WHERE status='active' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if active and _plan_matches(conn, active["id"], board, result["routes"]):
        return plan_diagram(conn, active["id"]), None, True
    pid = store_plan(conn, board, result["routes"])
    return plan_diagram(conn, pid), None, False
