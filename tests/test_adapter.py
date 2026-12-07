"""转接板排线 API 测试。

板况（旧夹具测新线束）：
- 组 M（电机）：M1 M2 M3；组 S（信号）：S1 S2 S3
- 测孔 TP1/TP2→M，TP3/TP4/TP5→S；中转孔 R1..R4
- TP4、TP5 初始都只能经 R2 到 S 组（争用中转孔），补登 TP5-R3、R3-S3 后才有解
"""


def make_groups(client):
    assert client.post("/groups", json={"name": "M", "terminals": ["M1", "M2", "M3"]}).status_code == 201
    assert client.post("/groups", json={"name": "S", "terminals": ["S1", "S2", "S3"]}).status_code == 201


def add_test_points(client, points=None):
    points = points or [("TP1", "M"), ("TP2", "M"), ("TP3", "S"), ("TP4", "S"), ("TP5", "S")]
    for name, group in points:
        resp = client.post("/adapter/test-points", json={"name": name, "group": group})
        assert resp.status_code == 201, resp.text


def add_relays(client, names=("R1", "R2", "R3", "R4")):
    resp = client.post("/adapter/relay-holes", json={"names": list(names)})
    assert resp.status_code == 201, resp.text


def add_jumpers(client, pairs):
    resp = client.post("/adapter/jumpers", json={"pairs": pairs})
    assert resp.status_code == 200, resp.text
    return resp


BASE_JUMPERS = [
    {"hole_a": "TP1", "hole_b": "M1", "in_stock": True},   # 成品
    {"hole_a": "TP1", "hole_b": "R1"},                     # 备用孔对（演示压错时用）
    {"hole_a": "TP2", "hole_b": "R1"},
    {"hole_a": "R1", "hole_b": "M2"},
    {"hole_a": "R1", "hole_b": "M3"},
    {"hole_a": "TP3", "hole_b": "S1", "in_stock": True},   # 成品
    {"hole_a": "TP4", "hole_b": "R2"},
    {"hole_a": "TP5", "hole_b": "R2"},
    {"hole_a": "R2", "hole_b": "S2"},
    {"hole_a": "R2", "hole_b": "S3"},
]

FIX_JUMPERS = [
    {"hole_a": "TP5", "hole_b": "R3"},
    {"hole_a": "R3", "hole_b": "S3"},
]


def full_board(client):
    """录完整板（含争用 R2 的 TP4/TP5），尚未修复。"""
    make_groups(client)
    add_test_points(client)
    add_relays(client)
    add_jumpers(client, BASE_JUMPERS)


def fixed_board(client):
    """录完整板并补登 TP5 经 R3 的出路，使整板可排。"""
    full_board(client)
    add_jumpers(client, FIX_JUMPERS)


def plan(client):
    return client.post("/adapter/plan")


def crimp(client, *pairs):
    return client.post(
        "/adapter/crimped",
        json={"pairs": [{"hole_a": a, "hole_b": b} for a, b in pairs]},
    )


def routes_by_tp(diagram):
    return {r["test_point"]: r for r in diagram["routes"]}


# ---------- 排图与接线图 ----------


def test_relay_contention_points_out_stuck_test_point(client):
    """争用中转孔：TP4、TP5 都只能经 R2 到 S 组，必有一路排不上。"""
    full_board(client)
    resp = plan(client)
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert "排不全" in detail["message"]
    assert detail["disabled_plan"] is None  # 还没有旧图可停
    stuck = detail["stuck_test_points"]
    assert [s["test_point"] for s in stuck] == ["TP5"]  # TP4 先排到 R2，TP5 卡住
    assert stuck[0]["group"] == "S"
    assert "争用" in stuck[0]["reason"]
    assert detail["stuck_jumpers"] == []
    # 排不全不产生接线图
    assert client.get("/adapter/plan").status_code == 404


def test_full_diagram_after_fixing_contention(client):
    """补登 TP5-R3、R3-S3 后整板可排：直连/经中转、现压清单、剩余中转孔。"""
    fixed_board(client)
    resp = plan(client)
    assert resp.status_code == 201, resp.text
    diagram = resp.json()
    assert diagram["kept"] is False
    assert diagram["status"] == "active"

    routes = routes_by_tp(diagram)
    assert set(routes) == {"TP1", "TP2", "TP3", "TP4", "TP5"}
    # 直连：TP1→M1、TP3→S1（都是成品跳线）
    assert routes["TP1"]["pin"] == "M1" and routes["TP1"]["via"] is None
    assert routes["TP3"]["pin"] == "S1" and routes["TP3"]["via"] is None
    # 经一个中转孔：TP2 经 R1、TP4 经 R2、TP5 经 R3
    assert routes["TP2"]["via"] == "R1" and routes["TP2"]["pin"] in ("M2", "M3")
    assert routes["TP4"]["via"] == "R2" and routes["TP4"]["pin"] in ("S2", "S3")
    assert routes["TP5"]["via"] == "R3" and routes["TP5"]["pin"] == "S3"
    # 每路都接本组的针
    groups = {"TP1": "M", "TP2": "M", "TP3": "S", "TP4": "S", "TP5": "S"}
    pins = {"M": {"M1", "M2", "M3"}, "S": {"S1", "S2", "S3"}}
    for tp, route in routes.items():
        assert route["group"] == groups[tp]
        assert route["pin"] in pins[groups[tp]]
    # 各路不得共用孔：针脚、中转孔各自不重复
    used_pins = [r["pin"] for r in routes.values()]
    used_relays = [r["via"] for r in routes.values() if r["via"]]
    assert len(used_pins) == len(set(used_pins))
    assert len(used_relays) == len(set(used_relays))
    # 经中转的路恰好两根跳线，直连一根
    for r in routes.values():
        assert len(r["jumpers"]) == (2 if r["via"] else 1)

    # 要现压的跳线：非成品且未压；成品对（TP1-M1、TP3-S1）不在其中
    to_crimp = {tuple(p) for p in diagram["jumpers_to_crimp"]}
    assert to_crimp == {
        ("R1", "TP2"), ("M2", "R1"),
        ("R2", "TP4"), ("R2", "S2"),
        ("R3", "TP5"), ("R3", "S3"),
    }
    assert {tuple(p) for p in diagram["stock_jumpers_used"]} == {
        ("M1", "TP1"), ("S1", "TP3"),
    }
    assert diagram["crimped_jumpers_used"] == []
    # 剩余中转孔：R4 未用
    assert sorted(diagram["relays_used"]) == ["R1", "R2", "R3"]
    assert diagram["relays_remaining"] == ["R4"]

    # 板况未变再排：沿用现用图
    again = plan(client)
    assert again.status_code == 200
    assert again.json()["kept"] is True
    assert again.json()["plan_id"] == diagram["plan_id"]


# ---------- 补报已压跳线，按实物重排 ----------


def test_crimp_report_replans_and_uses_every_crimped_jumper(client):
    """按计划压好后补报：已压跳线全部用在成品接线中，要现压的随之减少。"""
    fixed_board(client)
    first = plan(client).json()

    resp = crimp(client, ("TP2", "R1"), ("R1", "M2"))
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert sorted(body["reported"]) == [["M2", "R1"], ["R1", "TP2"]]
    assert body["already_reported"] == []
    diagram = body["plan"]
    assert diagram["plan_id"] != first["plan_id"]  # 实物变了，签新图
    # 每根已压跳线都用在成品接线中
    assert {tuple(p) for p in diagram["crimped_jumpers_used"]} == {
        ("R1", "TP2"), ("M2", "R1"),
    }
    routes = routes_by_tp(diagram)
    assert routes["TP2"]["via"] == "R1" and routes["TP2"]["pin"] == "M2"
    tp2_pairs = {(j["hole_a"], j["hole_b"]) for j in routes["TP2"]["jumpers"]}
    assert tp2_pairs == {("R1", "TP2"), ("M2", "R1")}
    # 要现压的只剩其余四根
    assert {tuple(p) for p in diagram["jumpers_to_crimp"]} == {
        ("R2", "TP4"), ("R2", "S2"), ("R3", "TP5"), ("R3", "S3"),
    }

    # 重复补报同一批：幂等，沿用现用图
    again = crimp(client, ("TP2", "R1"), ("R1", "M2"))
    assert again.status_code == 200
    assert again.json()["already_reported"] == [["R1", "TP2"], ["M2", "R1"]]
    assert again.json()["kept"] is True
    assert again.json()["plan"]["plan_id"] == diagram["plan_id"]


def test_crimped_jumper_forces_replan_around_it(client):
    """已压跳线必须用上：TP1 被压到 R1 后，TP2 改走 R4，整图重排。"""
    make_groups(client)
    add_test_points(client, [("TP1", "M"), ("TP2", "M")])
    add_relays(client, ["R1", "R4"])
    add_jumpers(client, [
        {"hole_a": "TP1", "hole_b": "M1", "in_stock": True},
        {"hole_a": "TP1", "hole_b": "R1"},
        {"hole_a": "R1", "hole_b": "M2"},
        {"hole_a": "TP2", "hole_b": "R1"},
        {"hole_a": "TP2", "hole_b": "R4"},
        {"hole_a": "R4", "hole_b": "M3"},
    ])
    first = plan(client).json()
    routes = routes_by_tp(first)
    assert routes["TP1"]["via"] is None          # TP1 直连成品
    assert routes["TP2"]["via"] == "R1"          # TP2 经 R1

    resp = crimp(client, ("TP1", "R1"))          # 现场把 TP1 压到了 R1
    assert resp.status_code == 201, resp.text
    diagram = resp.json()["plan"]
    routes = routes_by_tp(diagram)
    assert routes["TP1"]["via"] == "R1" and routes["TP1"]["pin"] == "M2"
    assert routes["TP2"]["via"] == "R4" and routes["TP2"]["pin"] == "M3"
    assert [tuple(p) for p in diagram["crimped_jumpers_used"]] == [("R1", "TP1")]
    assert diagram["relays_remaining"] == []


# ---------- 排不全：保留实报、停用旧图、指出卡住项 ----------


def test_conflicting_crimped_jumpers_disable_old_plan(client):
    """补报压错的跳线：与已压的争同一中转孔 → 无解，旧图停用，实报保留。"""
    fixed_board(client)
    plan(client)
    assert crimp(client, ("TP2", "R1"), ("R1", "M2")).status_code == 201
    active_before = client.get("/adapter/board").json()["active_plan"]
    assert active_before is not None

    # 现场误把 TP1 也压到 R1：TP1-R1 与 TP2-R1 争中转孔 R1
    resp = crimp(client, ("TP1", "R1"))
    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["reports_kept"] is True
    assert detail["reported"] == [["R1", "TP1"]]
    assert detail["disabled_plan"] == active_before  # 旧图已停用
    stuck = {tuple(s["pair"]): s["reason"] for s in detail["stuck_jumpers"]}
    assert set(stuck) == {("R1", "TP1"), ("R1", "TP2")}
    assert all("R1" in reason for reason in stuck.values())

    # 实报保留：三笔都在
    board = client.get("/adapter/board").json()
    assert board["active_plan"] is None
    assert {(r["hole_a"], r["hole_b"]) for r in board["crimped_reports"]} == {
        ("R1", "TP2"), ("M2", "R1"), ("R1", "TP1"),
    }
    # 旧图可查，状态 disabled 且带原因
    old = client.get("/adapter/plan").json()
    assert old["plan_id"] == active_before
    assert old["status"] == "disabled"
    assert old["reason"]["stuck_jumpers"]
    # 实报不撤，重排仍无解
    assert plan(client).status_code == 409


def test_crimped_pair_not_in_catalog_is_stuck(client):
    """已压跳线不在目录中：卡住并指出该跳线。"""
    fixed_board(client)
    plan(client)
    resp = crimp(client, ("TP3", "S3"))  # 目录里没有 TP3-S3
    assert resp.status_code == 409
    stuck = resp.json()["detail"]["stuck_jumpers"]
    assert [tuple(s["pair"]) for s in stuck] == [("S3", "TP3")]
    assert "目录" in stuck[0]["reason"]


def test_crimped_pin_of_wrong_group_is_stuck(client):
    """已压跳线接到别组的针：卡住并指出该跳线。"""
    fixed_board(client)
    add_jumpers(client, [{"hole_a": "TP3", "hole_b": "M2"}])  # 目录允许但跨组
    plan(client)
    resp = crimp(client, ("TP3", "M2"))  # TP3 要测 S 组，却压到了 M2
    assert resp.status_code == 409
    stuck = resp.json()["detail"]["stuck_jumpers"]
    assert [tuple(s["pair"]) for s in stuck] == [("M2", "TP3")]
    assert "不属于" in stuck[0]["reason"]


# ---------- 录入校验 ----------


def test_board_registration_validation(client):
    fixed_board(client)
    # 测孔要测的组必须存在
    assert client.post(
        "/adapter/test-points", json={"name": "TP9", "group": "ZZ"}
    ).status_code == 404
    # 孔名全板唯一：测孔/中转孔/针脚互不重名
    assert client.post(
        "/adapter/test-points", json={"name": "M1", "group": "M"}
    ).status_code == 409
    assert client.post(
        "/adapter/test-points", json={"name": "TP1", "group": "M"}
    ).status_code == 409
    assert client.post("/adapter/relay-holes", json={"names": ["TP1"]}).status_code == 409
    assert client.post("/adapter/relay-holes", json={"names": ["M1"]}).status_code == 409
    # 新端子组的针脚也不得与转接板孔位重名
    resp = client.post("/groups", json={"name": "X", "terminals": ["R1"]})
    assert resp.status_code == 409
    # 跳线孔对两端须已登记
    assert client.post(
        "/adapter/jumpers", json={"pairs": [{"hole_a": "TP1", "hole_b": "ZZ"}]}
    ).status_code == 409
    # 孔对两端不能相同、同批不能重复
    assert client.post(
        "/adapter/jumpers", json={"pairs": [{"hole_a": "TP1", "hole_b": "TP1"}]}
    ).status_code == 422
    assert client.post(
        "/adapter/jumpers",
        json={"pairs": [
            {"hole_a": "TP1", "hole_b": "M1"},
            {"hole_a": "M1", "hole_b": "TP1"},
        ]},
    ).status_code == 422
    # 实报引用未登记的孔：整批拒绝，不留痕
    assert crimp(client, ("TP1", "ZZ")).status_code == 409
    assert client.get("/adapter/board").json()["crimped_reports"] == []


def test_jumper_in_stock_upsert(client):
    """同一孔对重复录入时更新成品标记。"""
    make_groups(client)
    add_test_points(client, [("TP1", "M")])
    add_jumpers(client, [{"hole_a": "TP1", "hole_b": "M1"}])
    board = client.get("/adapter/board").json()
    assert board["jumpers"] == [{"hole_a": "M1", "hole_b": "TP1", "in_stock": False}]

    resp = add_jumpers(client, [{"hole_a": "M1", "hole_b": "TP1", "in_stock": True}])
    assert resp.json()["pairs"][0]["created"] is False
    board = client.get("/adapter/board").json()
    assert board["jumpers"] == [{"hole_a": "M1", "hole_b": "TP1", "in_stock": True}]
