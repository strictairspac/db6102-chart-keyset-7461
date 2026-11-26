# 验收记录 · 核收查询主备路由（gb-6102）

对应需求：核收查询分给备库；复演完工与签字并发写入时证据和签字来自同一时点；
同一账号换电脑见过的完工状态与签字不倒退；备库没追上时仅受影响查询转主库；
主库断开时备库能确认没倒退就照常查，否则显示暂不可查；同步中断恢复、备库追上后
重新接单；核收页面能看出本次从哪边查。

本环境无 Docker/MySQL/Redis 守护进程，因此分三层验证，全部可重复执行：

| 层 | 手段 | 结果 |
|---|---|---|
| 路由决策 + sqlite 版本水位 | `python3 -I test-harness/test_read_routing_sqlite.py`（纯标准库） | 21 项全部 `ok` |
| FastAPI 端到端 | `cd gb-6102/backend && python3 -m pytest tests -q`（TestClient + SQLite 文件库） | 21 passed |
| 前端核收页 | jsdom 渲染真实 `pages/evidence.js`：`node test-harness/evidence_dom.test.js` | 18 项全部 `ok` |

> jsdom 安装在隔离目录 `/tmp/domtest`（`npm i jsdom`），脚本通过 `JSDOM_DIR` 解析。
> 另用真实 `uvicorn` 启动验证 `/openapi.json` 200 且全部新路由注册。

## 需求点 → 验证对照

| 用户口径 | 实现位置 | 验证 |
|---|---|---|
| 证据、签字同一时点 | `services/acceptance.py::_read_pair` 在同一 `engine.begin()` 快照内读 `runs` 与 `reviews`，并在该快照回读版本 | `test_acceptance_engines.py`：独立备库只有完工证据、缺签字时，路由选主库，杜绝“备证据+主签字”拼接 |
| 同账号换电脑不倒退 | `account_read_cursors(account,run_id,version)` 服务端持久化；登录账号即取水位，与设备/令牌无关 | `test_account_cursor_does_not_regress_across_devices...`：重新签发令牌（新电脑）后水位仍在；`test_read_routing_sqlite.py` 换电脑用例 |
| 备库没追上，仅受影响单转主库 | `domain/read_routing.py::plan_read` 按“这张单所需版本 vs `applied_version`”逐单决策 | `test_only_lagging_receipt_goes_primary_others_stay_replica`（A 备库 / B 主库） |
| 主库断开，能确认不倒退就查 | 决策分支：`applied_version >= seen_version` → 降级备库 | `test_..._blocks_on_stale_replica` 中没见过该单的 operator 在主库断时仍由备库服务 |
| 否则显示暂不可查 | 不满足时 `ReadUnavailableError` → **503**，`detail` 含“暂不可查”，`code=read_temporarily_unavailable`；前端 `[data-testid=read-unavailable]` | 同上用例断言 503 与文案；jsdom 断言区块与“暂不可查” |
| 同步中断恢复、追上重新接单 | `read_topology.py` 状态机 `streaming/interrupted/catching_up`；追平回 `streaming` 后恢复备库 | `test_replication_interrupt_resume_catchup_resumes_replica` |
| 页面看出来自哪边 | `[data-testid=read-source][data-source=primary|replica|none]` 徽标“本次从主库/备库查询”，另有版本说明与 `X-Read-Source` 头 | jsdom 默认备库、切主库、503 none 三种断言 |
| 可复演各故障 | 核收页「备库路由与故障演练」面板：延迟/断主库/中断/恢复/追平/复位，操作后自动重新查询 | jsdom 断言按钮调用 `/read-topology/lag` 并触发重新拉取 |

## 主要接口

- `GET /runs/{id}/acceptance`（别名 `/runs/{id}/docket|receipt`、`/acceptance/{id}`、`/dockets/{id}`、`/receipts/{id}`）：核收单聚合体，含 `evidence`、`review/signature`、`source/read_source/served_by`、`snapshot_version`、`replica`、`routing`。
- `GET /runs/{id}/review`：原四字段结构不变（未签字仍为 `null`），作为超集附带来源字段，并始终写 `X-Read-Source` 头；不可查时同样 503。
- `/read-topology` 与一组 POST 演练接口；额外挂载 `/admin/read-topology`、`/replica/state`、`/read-router/state` 别名。

## 真机/生产待演练（本沙箱无 Docker）

- `docker compose up -d --build --wait` 后用 MySQL 8 验证 `metadata.create_all` 建两张新表；并发完工/签字下 `REPEATABLE READ` 单事务快照。
- 配置 `READ_REPLICA_URL` 指向真实 MySQL 只读备库，并把 GTID/`SHOW REPLICA STATUS` 接入 `ReadTopology` 的 `applied_version`。
- 浏览器截图可在栈启动后经演练面板逐状态保存到本目录 `shots/`。
