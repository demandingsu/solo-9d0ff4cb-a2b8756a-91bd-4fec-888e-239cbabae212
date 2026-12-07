"""验收流程端到端测试。

场景（展台照明线束）：
- 组 L（火线）：L1 L2 L3
- 组 N（零线）：N1 N2
- 组 PE（地线）：PE1 PE2
"""
import pytest


def make_groups(client):
    assert client.post("/groups", json={"name": "L", "terminals": ["L1", "L2", "L3"]}).status_code == 201
    assert client.post("/groups", json={"name": "N", "terminals": ["N1", "N2"]}).status_code == 201
    assert client.post("/groups", json={"name": "PE", "terminals": ["PE1", "PE2"]}).status_code == 201


def read(client, a, b, result):
    resp = client.post("/readings", json={"terminal_a": a, "terminal_b": b, "result": result})
    assert resp.status_code == 201, resp.text
    return resp.json()


def full_evidence(client):
    """补齐全部证据，返回 {读数id}。"""
    ids = {}
    ids["L1-L2"] = read(client, "L1", "L2", "connected")["id"]
    ids["L2-L3"] = read(client, "L2", "L3", "connected")["id"]
    ids["N1-N2"] = read(client, "N1", "N2", "connected")["id"]
    ids["PE1-PE2"] = read(client, "PE1", "PE2", "connected")["id"]
    ids["L1-N1"] = read(client, "L1", "N1", "disconnected")["id"]
    ids["L1-PE1"] = read(client, "L1", "PE1", "disconnected")["id"]
    ids["N1-PE1"] = read(client, "N1", "PE1", "disconnected")["id"]
    return ids


def sign(client):
    resp = client.post("/certificates")
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def test_missing_evidence_points_to_group_and_pairs(client):
    make_groups(client)
    read(client, "L1", "L2", "connected")
    ev = client.get("/evaluation").json()
    assert ev["qualified"] is False
    # 缺组内通路：L 组被分成 [L1,L2] 与 [L3]，N、PE 两组整组未连通
    missing = {m["group"]: m["components"] for m in ev["missing_group_evidence"]}
    assert missing["L"] == [["L1", "L2"], ["L3"]]
    assert missing["N"] == [["N1"], ["N2"]]
    assert missing["PE"] == [["PE1"], ["PE2"]]
    # 缺组间断开证据：三对组全部缺
    pairs = {(p["group_a"], p["group_b"]) for p in ev["missing_pair_evidence"]}
    assert pairs == {("L", "N"), ("L", "PE"), ("N", "PE")}
    # 补齐组内通路后，组内缺证据消失，组间仍缺
    read(client, "L2", "L3", "connected")
    read(client, "N1", "N2", "connected")
    read(client, "PE1", "PE2", "connected")
    ev = client.get("/evaluation").json()
    assert ev["missing_group_evidence"] == []
    assert len(ev["missing_pair_evidence"]) == 3
    assert ev["qualified"] is False


def test_sign_and_query_validity(client):
    make_groups(client)
    full_evidence(client)
    assert client.get("/evaluation").json()["qualified"] is True

    first = sign(client)
    assert first["kept"] is False
    number = first["certificate"]["number"]
    assert number == "ACC-0001"

    # 装配台凭单号查询：有效
    q = client.get(f"/certificates/{number}")
    assert q.status_code == 200
    assert q.json()["valid"] is True
    assert q.json()["status"] == "valid"

    # 再次签单：沿用原验收单号
    again = sign(client)
    assert again["kept"] is True
    assert again["certificate"]["number"] == number

    assert client.get("/certificates/ACC-9999").status_code == 404


def test_sign_rejected_until_evidence_complete(client):
    make_groups(client)
    resp = client.post("/certificates")
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["message"] == "证据不齐或存在冲突，不予签单"
    assert detail["evaluation"]["missing_group_evidence"]


def test_indirect_continuity_conflict_revokes_and_lists_retest_set(client):
    make_groups(client)
    ids = full_evidence(client)
    number = sign(client)["certificate"]["number"]

    # 补记一笔 L1-L3 报断：L1、L3 可沿 L1-L2-L3 实测通路相连 → 冲突，立即撤单
    conflict = read(client, "L1", "L3", "disconnected")
    ev = conflict["evaluation"]
    assert ev["qualified"] is False
    assert conflict["revoked_certificate"] == number
    assert len(ev["conflicts"]) == 1
    c = ev["conflicts"][0]
    assert c["terminal_a"] == "L1" and c["terminal_b"] == "L3"
    assert c["path"] == ["L1", "L2", "L3"]
    # 复测读数集 = 路径上的通读数 + 该笔报断读数
    assert c["retest_reading_ids"] == [ids["L1-L2"], ids["L2-L3"], conflict["id"]]

    # 装配台查询：已撤单
    q = client.get(f"/certificates/{number}").json()
    assert q["valid"] is False
    assert q["status"] == "revoked"
    assert q["revoked_at"] is not None
    assert q["revoke_reason"]["conflicts"]

    # 冲突未消除前拒签
    assert client.post("/certificates").status_code == 409


def test_void_conflicting_reading_recovers_and_issues_new_number(client):
    make_groups(client)
    full_evidence(client)
    old = sign(client)["certificate"]["number"]
    conflict_id = read(client, "L1", "L3", "disconnected")["id"]
    assert client.get(f"/certificates/{old}").json()["valid"] is False

    # 作废冲突读数 → 恢复合格 → 签新号，旧号维持作废
    voided = client.post(f"/readings/{conflict_id}/void")
    assert voided.status_code == 200
    assert voided.json()["evaluation"]["qualified"] is True

    renewed = sign(client)
    assert renewed["kept"] is False
    new = renewed["certificate"]["number"]
    assert new != old
    assert client.get(f"/certificates/{new}").json()["valid"] is True
    assert client.get(f"/certificates/{old}").json()["valid"] is False


def test_supplementary_reading_keeps_original_number(client):
    make_groups(client)
    full_evidence(client)
    number = sign(client)["certificate"]["number"]

    # 补记一笔冗余通读数：仍合格，不撤单、沿用原号
    extra = read(client, "L1", "L3", "connected")
    assert extra["revoked_certificate"] is None
    assert extra["evaluation"]["valid_certificate"]["number"] == number
    again = sign(client)
    assert again["kept"] is True
    assert again["certificate"]["number"] == number


def test_cross_group_continuity_fails_and_revokes(client):
    make_groups(client)
    full_evidence(client)
    number = sign(client)["certificate"]["number"]

    # 误接：L1 与 N1 实测相通 → 跨组导通，立即撤单
    bad = read(client, "L1", "N1", "connected")
    ev = bad["evaluation"]
    assert ev["qualified"] is False
    assert bad["revoked_certificate"] == number
    cross = ev["cross_group_continuity"]
    assert any(set(c["groups"]) == {"L", "N"} for c in cross)
    assert client.get(f"/certificates/{number}").json()["valid"] is False


def test_terminal_belongs_to_single_group(client):
    make_groups(client)
    resp = client.post("/groups", json={"name": "X", "terminals": ["L1", "X1"]})
    assert resp.status_code == 409
    assert "L1" in resp.json()["detail"]


def test_void_reading_guards(client):
    make_groups(client)
    rid = read(client, "L1", "L2", "connected")["id"]
    assert client.post(f"/readings/{rid}/void").status_code == 200
    assert client.post(f"/readings/{rid}/void").status_code == 409
    assert client.post("/readings/9999/void").status_code == 404


def test_reading_validation(client):
    make_groups(client)
    assert client.post(
        "/readings", json={"terminal_a": "L1", "terminal_b": "L1", "result": "connected"}
    ).status_code == 422
    assert client.post(
        "/readings", json={"terminal_a": "L1", "terminal_b": "L2", "result": "maybe"}
    ).status_code == 422
