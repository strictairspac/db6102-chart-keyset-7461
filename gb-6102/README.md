# 澄锚海道·海图勘误翻页核收

勘误签发和入库顺序可能不同，换页中到达的新单不能让旧单漏领或领两次。

## 业务流程

1. 勘误交班
2. 签发与收录
3. 翻页回放
4. 勘误核收单

MySQL 复合索引按签发日和收录流水号寻址，用固定收录水位隔离后入队的勘误。

澄锚海图发行处用勘误邮件和已经打开的列表交接。相同签发日翻页顺序不固定，前台页发生位移，补录历史签发件又容易混入本轮取件。上游是签发处，发行处核收本轮清单，下游为海图印务台。

08:50 收齐 CN-1124-航标勘误的原始 5 件，09:00 保存收录批，09:02 领首次两件，09:03 新签发 106，09:04 补录 107，09:05 回放三个翻页策略，09:10 核对本轮水位并导出交接。

签发日与流水号均按降序排序，同日按流水号拆开。游标仅读取严格小于最后一条复合键的记录，水位游标再加首屏流水号上界。本次回放用真实 MySQL 表、二级复合索引与分页 SQL，在同一连接中按脚本写入新记录。默认实时 OFFSET 重复 1 件，实时游标混入 1 件，水位游标无异常。模型要求收录流水按追加顺序递增，覆盖插入间歇，不冻结既有记录的编辑或删除。

## 启动

```sh
cp -n .env.example .env
docker compose config --quiet
docker compose up -d --build --wait
```

打开 <http://localhost:18251>。OpenAPI 在 <http://localhost:19251/docs>，数据库映射到本机 17751。所有暴露端口只绑定回环地址。Compose 启动 frontend、backend、worker、db、redis，各自通过健康探针检查。数据库、Redis 和共享产物目录各有命名卷；任务状态及导出内容以数据库中的证据为准。

首次启动时幂等载入演示数据。手动载入可运行 `docker compose exec -T backend python -m scripts.seed_demo`。常规停止可用 `docker compose down`。验收环境清理才加 `-v`，它会删除本项目的数据卷。

## 角色与交接

演示账号共用口令 `Demo-DbWorkbench-2026`。

| 登录名 | 角色 | 可执行操作 |
|---|---|---|
| operator | 资料操作员 | 登记业务资料、设置「每页条数」、提交、查看和下载结果 |
| reviewer | 业务复核员 | 查看执行证据、签署单次复核、下载交接单 |
| viewer | 只读观察员 | 查看资料、执行结果及审计，下载证据 |

选用「CN-1124-航标勘误」对应的演示资料，保存一份复演资料，再以默认参数 2 提交。worker 保存结果摘要、业务明细和 SHA-256。复核员登录后在「勘误核收单」签署。

## 开发说明

| 部分 | 实现 |
|---|---|
| 前端 | 原生 HTML、CSS、JavaScript ES Modules、Nginx |
| 后端 | Python 3.11、FastAPI、SQLAlchemy、JWT |
| 数据库 | MySQL 8.0 |
| 后台执行 | Redis 通知、数据库持久任务队列和行锁、Python worker |

从 `backend/src/domain/scenario.py` 修改业务入口和演示口径，运行 `docker compose up -d --build --wait` 查看变更。数据库表结构在 `backend/src/models` 和 `backend/migrations`，输入模型在 `backend/src/schemas`。业务页和请求接口在 `frontend/src/pages`、`frontend/src/api`。资料、执行、复核三个工作流实体各有独立表和 API；场景输入及结果保留在所属资料和批次中。

角色枚举在 `backend/src/constants/roles.py`、`frontend/src/constants/roles.js`，用于服务端访问控制、账号初始化、前端导航与签署。批次状态在 `backend/src/constants/job_state.py`、`frontend/src/constants/states.js`，用于队列、状态 API、状态标记与轮询。登记、提交、完成和签署事件写入审计表。

`COMPOSE_PROJECT_NAME` 设置栈名，`FRONTEND_PORT`、`BACKEND_PORT`、`DB_PORT` 设置端口。通过 `DB_PASSWORD`、`JWT_SECRET`、`DEMO_PASSWORD` 配置本地凭据。设置 `SEED_DEMO=false` 可关闭演示数据载入，此时数据库初始没有演示账号。数据库密码调整后，已有数据卷需在数据库内同步修改用户密码。

## 核收查询的主备路由

核收查询默认分给备库，围绕四条口径实现：

| 口径 | 实现 |
|---|---|
| 证据与签字同一时点 | 核收单接口 `GET /runs/{id}/acceptance` 在**同一连接/事务快照**内读取 `runs.result/digest`（完工证据）与 `reviews`（签字），并回读该单版本，避免并发写入时跨快照拼接 |
| 同账号换电脑不倒退 | 新增 `read_journal`（完工/签字同事务追加的单调版本）与 `account_read_cursors`（按“账号 + 核收单”持久化已见版本）；新设备只凭登录账号即可取回水位 |
| 备库没追上只转受影响单 | 纯决策在 `backend/src/domain/read_routing.py`：备库回放版本 `applied_version` 已覆盖这张单所需版本就仍走备库，否则**仅这张单**转主库；其他单不受影响 |
| 主库断开 | 备库版本 `>=` 账号已见水位（能确认没倒退）时降级走备库；否则返回 **503 与“当前核收单暂不可查”** |
| 同步中断恢复 | 拓扑状态机 `streaming → interrupted → catching_up → streaming`；追赶期间不接常规查询，备库追平后自动/手动恢复备库接单 |

每次响应都带 `source`/`read_source`/`served_by`（`primary` | `replica`）、`snapshot_version` 以及 `X-Read-Source`、`X-Read-Version` 响应头；核收页面有「本次从备库/主库查询」徽标和「备库路由与故障演练」面板，可复演延迟、断主库、中断/恢复/追平。拓扑控制接口：`GET /read-topology`、`POST /read-topology/{primary,primary/down,primary/up,lag,interrupt,resume,catch-up,reset}`（另有 `/admin/read-topology` 与 `/replica/state` 别名）。

生产部署可用 `READ_REPLICA_URL` 指向真实只读备库；备库回放位置建议由 GTID / `SHOW REPLICA STATUS` 接入 `src/services/read_topology.py`，验收与单机环境用其内存状态复演。后端验收：`cd backend && python -m pytest tests -q`；零依赖决策演练：`python3 -I test-harness/test_read_routing_sqlite.py`；前端 jsdom 验收见 `test-harness/evidence_dom.test.js`。

## 验收范围

验证插入对翻页的影响，默认样本保留原有记录的排序字段。 当前界面用 JSON 编辑业务资料，以 JSON 下载证据。过程和截图保存在批次的 [验收记录](../../test-artifacts/gb-6102/TESTING.md)。

[MIT License](LICENSE)
