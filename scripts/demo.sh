#!/usr/bin/env bash
# 无源线束验收全流程演示（对运行中的服务执行，默认 http://127.0.0.1:8000）
# 场景：展台照明线束，组 L(火线)=L1/L2/L3，组 N(零线)=N1/N2，组 PE(地线)=PE1/PE2
set -euo pipefail
BASE="${BASE_URL:-http://127.0.0.1:8000}"

step() { printf '\n=== %s ===\n' "$*"; }
j() { python3 -c "import sys,json;print(json.dumps(json.load(sys.stdin),ensure_ascii=False,indent=2))"; }

step "1. 按图录入三个端子组"
curl -sS -X POST "$BASE/groups" -H 'Content-Type: application/json' \
  -d '{"name":"L","terminals":["L1","L2","L3"]}' | j
curl -sS -X POST "$BASE/groups" -H 'Content-Type: application/json' \
  -d '{"name":"N","terminals":["N1","N2"]}' | j
curl -sS -X POST "$BASE/groups" -H 'Content-Type: application/json' \
  -d '{"name":"PE","terminals":["PE1","PE2"]}' | j

step "2. 尚未登记读数：判定应指出缺在哪些组、哪些组之间"
curl -sS "$BASE/evaluation" | j

step "3. 登记组内通路读数（L1-L2、L2-L3、N1-N2、PE1-PE2 均通）"
curl -sS -X POST "$BASE/readings" -H 'Content-Type: application/json' -d '{"terminal_a":"L1","terminal_b":"L2","result":"connected"}' > /dev/null
curl -sS -X POST "$BASE/readings" -H 'Content-Type: application/json' -d '{"terminal_a":"L2","terminal_b":"L3","result":"connected"}' > /dev/null
curl -sS -X POST "$BASE/readings" -H 'Content-Type: application/json' -d '{"terminal_a":"N1","terminal_b":"N2","result":"connected"}' > /dev/null
curl -sS -X POST "$BASE/readings" -H 'Content-Type: application/json' -d '{"terminal_a":"PE1","terminal_b":"PE2","result":"connected"}' > /dev/null
curl -sS "$BASE/evaluation" | j

step "4. 登记组间断开读数（L1-N1、L1-PE1、N1-PE1 均断）→ 证据齐全"
curl -sS -X POST "$BASE/readings" -H 'Content-Type: application/json' -d '{"terminal_a":"L1","terminal_b":"N1","result":"disconnected"}' > /dev/null
curl -sS -X POST "$BASE/readings" -H 'Content-Type: application/json' -d '{"terminal_a":"L1","terminal_b":"PE1","result":"disconnected"}' > /dev/null
curl -sS -X POST "$BASE/readings" -H 'Content-Type: application/json' -d '{"terminal_a":"N1","terminal_b":"PE1","result":"disconnected"}' | j

step "5. 签发验收单，装配台凭单号查询"
curl -sS -X POST "$BASE/certificates" | j
curl -sS "$BASE/certificates/ACC-0001" | j

step "6. 补记 L1-L3 报断：L1、L3 可沿 L1-L2-L3 实测通路相连 → 间接导通冲突，立即撤单"
curl -sS -X POST "$BASE/readings" -H 'Content-Type: application/json' \
  -d '{"terminal_a":"L1","terminal_b":"L3","result":"disconnected","note":"复测发现矛盾"}' | j
echo "--- ACC-0001 现状 ---"
curl -sS "$BASE/certificates/ACC-0001" | j
echo "--- 冲突未消除，签单应被拒（HTTP 状态码） ---"
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/certificates"

step "7. 作废冲突读数（#8）→ 恢复合格 → 签新号"
curl -sS -X POST "$BASE/readings/8/void" | j
curl -sS -X POST "$BASE/certificates" | j
echo "--- 旧号 ACC-0001 仍作废，新号 ACC-0002 有效 ---"
curl -sS "$BASE/certificates/ACC-0001" | j
curl -sS "$BASE/certificates/ACC-0002" | j

step "8. 补记冗余通读数 L1-L3：仍合格，沿用原验收单号 ACC-0002"
curl -sS -X POST "$BASE/readings" -H 'Content-Type: application/json' \
  -d '{"terminal_a":"L1","terminal_b":"L3","result":"connected"}' | j
curl -sS -X POST "$BASE/certificates" | j

step "9. 误接 L1-N1 相通：跨组导通 → 立即撤单"
curl -sS -X POST "$BASE/readings" -H 'Content-Type: application/json' \
  -d '{"terminal_a":"L1","terminal_b":"N1","result":"connected","note":"误接"}' | j
curl -sS "$BASE/certificates/ACC-0002" | j

step "10. 作废误接读数（#10）→ 恢复合格 → 签新号 ACC-0003"
curl -sS -X POST "$BASE/readings/10/void" > /dev/null
curl -sS -X POST "$BASE/certificates" | j
curl -sS "$BASE/certificates/ACC-0003" | j
