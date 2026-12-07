#!/usr/bin/env bash
# 转接板排线全流程演示（对运行中的服务执行，默认 http://127.0.0.1:8000）
# 场景：旧夹具测新线束。组 M(电机)=M1/M2/M3，组 S(信号)=S1/S2/S3；
# 测孔 TP1/TP2→M、TP3/TP4/TP5→S；中转孔 R1..R4。
set -euo pipefail
BASE="${BASE_URL:-http://127.0.0.1:8000}"

step() { printf '\n=== %s ===\n' "$*"; }
j() { python3 -c "import sys,json;print(json.dumps(json.load(sys.stdin),ensure_ascii=False,indent=2))"; }

step "1. 录入新线束的端子分组：M(电机)=M1/M2/M3，S(信号)=S1/S2/S3"
curl -sS -X POST "$BASE/groups" -H 'Content-Type: application/json' \
  -d '{"name":"M","terminals":["M1","M2","M3"]}' > /dev/null
curl -sS -X POST "$BASE/groups" -H 'Content-Type: application/json' \
  -d '{"name":"S","terminals":["S1","S2","S3"]}' > /dev/null
curl -sS "$BASE/groups" | j

step "2. 录入夹具测孔（各要测的组）与可用中转孔 R1..R4"
for tp in TP1:M TP2:M TP3:S TP4:S TP5:S; do
  curl -sS -X POST "$BASE/adapter/test-points" -H 'Content-Type: application/json' \
    -d "{\"name\":\"${tp%%:*}\",\"group\":\"${tp##*:}\"}" > /dev/null
done
curl -sS -X POST "$BASE/adapter/relay-holes" -H 'Content-Type: application/json' \
  -d '{"names":["R1","R2","R3","R4"]}' | j

step "3. 录入跳线能接的孔对（TP1-M1、TP3-S1 已有成品）"
curl -sS -X POST "$BASE/adapter/jumpers" -H 'Content-Type: application/json' -d '{
  "pairs": [
    {"hole_a":"TP1","hole_b":"M1","in_stock":true},
    {"hole_a":"TP1","hole_b":"R1"},
    {"hole_a":"TP2","hole_b":"R1"},
    {"hole_a":"R1","hole_b":"M2"},
    {"hole_a":"R1","hole_b":"M3"},
    {"hole_a":"TP3","hole_b":"S1","in_stock":true},
    {"hole_a":"TP4","hole_b":"R2"},
    {"hole_a":"TP5","hole_b":"R2"},
    {"hole_a":"R2","hole_b":"S2"},
    {"hole_a":"R2","hole_b":"S3"}
  ]}' | j

step "4. 首次排图：TP4、TP5 争用中转孔 R2 → 409，指出卡住的测孔"
curl -sS -X POST "$BASE/adapter/plan" | j

step "5. 补登 TP5-R3、R3-S3（启用备用孔 R3）→ 重排成功，给出整张接线图"
curl -sS -X POST "$BASE/adapter/jumpers" -H 'Content-Type: application/json' \
  -d '{"pairs":[{"hole_a":"TP5","hole_b":"R3"},{"hole_a":"R3","hole_b":"S3"}]}' > /dev/null
curl -sS -X POST "$BASE/adapter/plan" | j

step "6. 现场按计划压好 TP2-R1、R1-M2，补报后按实物重排：已压全用上，要现压的减少"
curl -sS -X POST "$BASE/adapter/crimped" -H 'Content-Type: application/json' \
  -d '{"pairs":[{"hole_a":"TP2","hole_b":"R1"},{"hole_a":"R1","hole_b":"M2"}]}' | j

step "7. 现场误把 TP1 也压到 R1：与已压的 TP2-R1 争中转孔 → 409，旧图停用，实报保留"
curl -sS -X POST "$BASE/adapter/crimped" -H 'Content-Type: application/json' \
  -d '{"pairs":[{"hole_a":"TP1","hole_b":"R1"}]}' | j

step "8. 现状：现用图已停用（带原因），三笔实报都保留"
echo "--- 最新接线图（disabled） ---"
curl -sS "$BASE/adapter/plan" | j
echo "--- 整板现状（实报仍在） ---"
curl -sS "$BASE/adapter/board" | j
echo "--- 接线图历史 ---"
curl -sS "$BASE/adapter/plans" | j
