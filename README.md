# 无源线束验收（展台装灯前）

FastAPI + SQLite 的无源线束验收服务：按图录入应相通的端子组，逐笔登记两端子通/断读数，
证据齐全且无冲突才签发验收单；装配台凭单号查询验收单是否有效。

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
bash scripts/demo.sh               # 对运行中的服务跑全流程演示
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
