# 无源线束验收（展台装灯前）

FastAPI + SQLite 的无源线束验收服务：按图录入应相通的端子组，逐笔登记两端子通/断读数，
证据齐全且无冲突才签发验收单；装配台凭单号查询验收单是否有效。

旧夹具测新线束时，可在夹具与新线束之间加**转接板**：录入夹具各测孔要测的组、
可用中转孔和跳线能接的孔对（注明哪些已有成品），服务自动排出整张接线图；
现场补报已压跳线后按实物重排，排不全则保留实报、停用旧图并指出卡住项。

## 启动（Docker Compose）

```bash
docker compose up --build
```

打开 <http://localhost:8000/docs> 即可交互演示（Swagger UI）。数据持久化在命名卷
`harness-data`（容器内 `/data/harness.db`）。

本地开发（不用 Docker）：

```bash
pip install -r requirements.txt -r requirements-dev.txt
uvicorn app.main:app --reload      # http://127.0.0.1:8000/docs
pytest                             # 运行测试
bash scripts/demo.sh               # 对运行中的服务跑验收全流程演示
bash scripts/demo_adapter.sh       # 对运行中的服务跑转接板排线演示
```

## 验收规则

判定只统计**有效**读数（作废的不参与）：

1. **组内连通**：每组所有端子须落在同一实测通路连通分量，否则报缺在哪一组
   （并列出该组被分成了哪几簇端子）。
2. **组间断开**：每两组之间至少一笔"断"读数，否则报缺在哪两组之间。
3. **跨组导通**：实测通路（含经未分组端子的间接通路）连通不同组 → 不合格。
4. **报断却间接导通**：一对端子报断，却能沿实测通路相连 → 冲突，不出单；
   同时给出一组足以复测冲突的读数（报断读数 + 路径上各笔"通"读数）。

证据齐且无冲突 → 可签单。补记或作废读数后**自动重判**：

- 仍合格 → 沿用原验收单号；
- 失格 → 立即撤单（记录撤单时间与原因）；
- 恢复合格后再次签单 → 签发新号，旧号保持作废。

## API 一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/groups` | 录入端子组（端子全表唯一，只能属于一个组） |
| GET | `/groups` | 查看分组 |
| POST | `/readings` | 登记通/断读数，登记后立即重判，失格即撤单 |
| GET | `/readings` | 读数列表（`?status=active/voided` 过滤） |
| POST | `/readings/{id}/void` | 作废读数并重判 |
| GET | `/evaluation` | 当前判定：是否合格、缺证据位置、跨组导通、冲突及复测读数集 |
| POST | `/certificates` | 签单：合格则出单（已有有效单则沿用原号），否则 409 并附缺项/冲突 |
| GET | `/certificates` | 验收单列表 |
| GET | `/certificates/{number}` | 装配台凭单号查有效性（`valid: true/false`） |
| POST | `/adapter/test-points` | 录入夹具测孔及其要测的组（孔名全板唯一） |
| POST | `/adapter/relay-holes` | 批量录入可用中转孔 |
| POST | `/adapter/jumpers` | 批量录入跳线能接的孔对并注明成品；重复录入更新成品标记 |
| GET | `/adapter/board` | 整板现状：测孔、中转孔、跳线目录、实报已压跳线、现用图号 |
| POST | `/adapter/plan` | 排/重排接线图；无变化则沿用现用图；排不全 409 并停用现用图 |
| GET | `/adapter/plan` | 最新接线图（含停用原因） |
| GET | `/adapter/plans` | 接线图历史（active/superseded/disabled） |
| POST | `/adapter/crimped` | 补报现场已压跳线并按实物重排；排不全 409，实报保留 |

## 转接板排线规则

线束针的组别直接沿用 `/groups` 的端子分组。测孔、中转孔、线束针统称"孔"，
孔名全板唯一（新端子组的针脚也不许与已有孔位重名）。

1. **每测孔接本组一根针**：直连（测孔—针一根跳线）或经一个中转孔
   （测孔—中转、中转—针两根跳线）。
2. **各路不得共用孔**：测孔、中转孔、针脚都不能被两路复用。
3. **只走目录**：只有录入的孔对能跳线；`in_stock=true` 表示已有成品（免现压）。
4. **接线图**给出：每路接法（针脚、是否经中转、每根跳线的成品/已压标记）、
   要现压的跳线（非成品且未压）、剩余中转孔。
5. **实报优先**：补报的已压跳线必须全部用在成品接线中；排图结果与现用图
   一致时沿用旧图号，否则签新图（旧图转 superseded）。
6. **排不全**：实报保留、现用图停用（disabled，记录原因），并指出卡住的
   测孔（没有任何可行接法 / 与其他测孔争用孔位）或跳线（不在目录、接到别组的
   针、已压跳线互相争孔等）；修正目录或孔位后重新 `POST /adapter/plan` 即可。

## 排线演示流程（scripts/demo_adapter.sh 同款）

场景：旧夹具测新线束，组 M(电机)=M1/M2/M3，组 S(信号)=S1/S2/S3；
测孔 TP1/TP2→M、TP3/TP4/TP5→S；中转孔 R1..R4。

1. 录两组 → 录 5 个测孔、4 个中转孔 → 录跳线目录（TP1-M1、TP3-S1 有成品）；
2. 首次排图：TP4、TP5 都只能经 R2 到 S 组，**争用中转孔** → 409，
   指出卡住的测孔 TP5；
3. 补登 TP5-R3、R3-S3 → 重排成功：TP1→M1、TP3→S1 直连（成品），
   TP2 经 R1→M2、TP4 经 R2→S2、TP5 经 R3→S3；要现压 6 根，剩余中转孔 R4；
4. 补报已压 TP2-R1、R1-M2 → 按实物重排：两根已压全用上，要现压剩 4 根；
5. 误把 TP1 也压到 R1 → 与已压的 TP2-R1 争中转孔 → 409：**实报保留、
   旧图停用**，指出卡住的跳线 TP1-R1 与 TP2-R1；
6. `/adapter/plan` 可查被停用的旧图及原因，`/adapter/board` 可见三笔实报都在。

## 演示流程（scripts/demo.sh 同款）

场景：组 L(火线)=L1/L2/L3，组 N(零线)=N1/N2，组 PE(地线)=PE1/PE2。

1. 录三组 → `/evaluation` 报三组都缺组内通路、三对组间都缺断开读数；
2. 补 L1-L2、L2-L3、N1-N2、PE1-PE2 四笔"通" → 组内证据齐，仍缺三对组间断开；
3. 补 L1-N1、L1-PE1、N1-PE1 三笔"断" → 合格，签 **ACC-0001**；
4. 补记 L1-L3"断"：L1、L3 可沿 L1-L2-L3 相连 → 间接导通冲突，
   复测读数集 `[1,2,8]`，**ACC-0001 立即撤单**，签单被拒（409）；
5. 作废读数 #8 → 恢复合格 → 签新号 **ACC-0002**，旧号仍作废；
6. 补冗余 L1-L3"通" → 仍合格，**沿用 ACC-0002**；
7. 误接 L1-N1"通" → 跨组导通，**ACC-0002 撤单**（原 L1-N1"断"读数同时被列为冲突）；
8. 作废误接读数 → 恢复合格 → 签 **ACC-0003**。

## 数据模型（SQLite）

- `groups` / `group_terminals`：端子分组；`group_terminals.terminal` 有唯一索引，
  保证一个端子只属于一个组。
- `readings`：通断读数，`result ∈ {connected, disconnected}`，
  `status ∈ {active, voided}`，作废保留痕迹（`voided_at`）。
- `certificates`：验收单，`status ∈ {valid, revoked}`，含签发/撤单时间、
  撤单原因（失格判定快照）与签单时的分组+读数快照。
- `adapter_test_points` / `adapter_relay_holes`：夹具测孔（含要测的组名）与中转孔。
- `adapter_jumpers`：跳线能接的孔对（规范化存储），`in_stock` 标记已有成品。
- `adapter_crimp_reports`：现场实报已压接的跳线，排不全也保留。
- `adapter_plans` / `adapter_plan_routes` / `adapter_plan_jumpers`：接线图及其
  各路接法、跳线快照（成品/已压标记）；图状态
  `status ∈ {active, superseded, disabled}`，停用时记录原因。
