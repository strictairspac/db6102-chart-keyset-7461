#!/usr/bin/env python3
"""核收查询主备路由：纯标准库验收脚本。

运行：
    python3 -I test-harness/test_read_routing_sqlite.py

它不依赖 FastAPI/SQLAlchemy/pytest：
1. 直接加载生产代码 src/domain/read_routing.py 验证路由决策表；
2. 用内存 sqlite3 复刻 read_journal / account_read_cursors 的版本坐标，
   演练“备库延迟只转受影响单、同账号换电脑不倒退、主库断开的 503 与
   降级、同步中断恢复追平后重新接单”。
"""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = ROOT / "gb-6102" / "backend" / "src" / "domain"
sys.path.insert(0, str(DOMAIN))

import read_routing as rr  # noqa: E402

failures = []


def check(name, condition, detail=""):
    print(f"{'ok  ' if condition else 'FAIL'} {name}" + (f" :: {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


# ---------- 1. 生产决策表 ----------
check("备库追平时走备库", rr.plan_read(required_version=5, applied_version=5).source == rr.REPLICA)
check("延迟时受影响单转主库", rr.plan_read(required_version=9, applied_version=6).source == rr.PRIMARY)
check("其他单仍走备库", rr.plan_read(required_version=4, applied_version=6).source == rr.REPLICA)
check("账号高水位强迫主库", rr.plan_read(seen_version=8, required_version=8, applied_version=6).source == rr.PRIMARY)
down_safe = rr.plan_read(seen_version=4, required_version=9, applied_version=5, primary_available=False)
check("主库断+备库覆盖水位->备库", down_safe.source == rr.REPLICA and down_safe.snapshot_version == 5)
down_bad = rr.plan_read(seen_version=9, required_version=9, applied_version=5, primary_available=False)
check("主库断+备库低于水位->不可查", not down_bad.available)
fresh = rr.plan_read(seen_version=0, required_version=9, applied_version=1, primary_available=False)
check("没见过的账号主库断也可备库", fresh.source == rr.REPLICA)
suspended = rr.plan_read(required_version=1, applied_version=9, replica_accepting=False)
check("同步中断时不接常规单", suspended.source == rr.PRIMARY)


# ---------- 2. sqlite3 版本日志 + 账号水位 ----------
con = sqlite3.connect(":memory:")
con.execute("CREATE TABLE read_journal (version INTEGER PRIMARY KEY AUTOINCREMENT, run_id INT, kind TEXT)")
con.execute("""CREATE TABLE account_read_cursors (
    account TEXT, run_id INT, version INT NOT NULL DEFAULT 0, PRIMARY KEY(account, run_id))""")


def commit(run_id, kind):
    cur = con.execute("INSERT INTO read_journal(run_id, kind) VALUES (?,?)", (run_id, kind))
    return cur.lastrowid


def receipt_version(run_id):
    return con.execute("SELECT COALESCE(MAX(version),0) FROM read_journal WHERE run_id=?", (run_id,)).fetchone()[0]


def seen(account, run_id):
    return con.execute("SELECT COALESCE(MAX(version),0) FROM account_read_cursors WHERE account=? AND run_id=?",
                       (account, run_id)).fetchone()[0]


def advance(account, run_id, observed):
    current = seen(account, run_id)
    merged = rr.merge_cursor(current, observed)
    if current:
        con.execute("UPDATE account_read_cursors SET version=? WHERE account=? AND run_id=?",
                    (merged, account, run_id))
    else:
        con.execute("INSERT INTO account_read_cursors(account,run_id,version) VALUES (?,?,?)",
                    (account, run_id, merged))
    con.commit()
    return merged


# 两张核收单：A 完工+签字(v1,v2)，B 完工+签字(v3,v4)。
a, b = 101, 202
commit(a, "completion"); commit(a, "signature")
commit(b, "completion"); commit(b, "signature")
con.commit()
check("A/B 版本坐标", receipt_version(a) == 2 and receipt_version(b) == 4)


def route(account, run_id, applied, primary_up=True, accepting=True):
    return rr.plan_read(
        seen_version=seen(account, run_id), required_version=receipt_version(run_id),
        applied_version=applied, primary_available=primary_up, replica_accepting=accepting)


# 备库停在 v2：A 备库，B 主库（只有 B 受影响）。
plan_a = route("viewer", a, 2)
plan_b = route("viewer", b, 2)
check("延迟：A 照常备库", plan_a.source == rr.REPLICA)
check("延迟：B 转主库", plan_b.source == rr.PRIMARY)

# reviewer 在备库延迟时从主库看 B，服务端记下 B 的高水位（换电脑也在）。
plan_b_primary = route("reviewer", b, 1)
check("reviewer 看 B 走主库", plan_b_primary.source == rr.PRIMARY)
advance("reviewer", b, plan_b_primary.snapshot_version)
check("B 水位=4 已按账号落库", seen("reviewer", b) == 4)

# 模拟“换台电脑”：新会话不带任何本地状态，只凭账号取水位。
check("换电脑水位不丢", seen("reviewer", b) == 4)

# 主库断开、备库只到 v1 < reviewer 已见 v4 -> 不可查（接口据此回 503 暂不可查）。
blocked = route("reviewer", b, 1, primary_up=False)
check("主库断且备库倒退风险->暂不可查", blocked.status == rr.STATUS_UNAVAILABLE)
# 同账号看 A：备库 v1 低于 A 所需 v2，但 reviewer 没在 A 上记过更高水位(seen=0)，
# 主库断时备库仍可证明“对该账号没见过更高”，降级备库。
plan_a_down = route("reviewer", a, 1, primary_up=False)
check("主库断：A 可由备库兜底", plan_a_down.source == rr.REPLICA)
# 其他账号对 B 没水位：备库可服务。
other = route("operator", b, 1, primary_up=False)
check("其他账号 B 仍可备库", other.source == rr.REPLICA)

# 备库追平到 v4：reviewer 的 B 立即恢复备库查询。
recovered = route("reviewer", b, 4, primary_up=False)
check("追平后主库仍断也能查", recovered.source == rr.REPLICA and recovered.applied_version >= 4)

# 同步中断：备库不接单 -> 主库；恢复追赶中仍主库；追平后重新备库。
check("中断期转主库", route("viewer", a, 4, accepting=False).source == rr.PRIMARY)
check("追赶中不接单", rr.plan_read(required_version=2, applied_version=3, replica_accepting=False).source == rr.PRIMARY)
check("追平后重新备库", route("viewer", a, 4, accepting=True).source == rr.REPLICA)

print()
if failures:
    print(f"{len(failures)} FAILURES: {failures}")
    sys.exit(1)
print("ALL STDLIB CHECKS PASSED")
