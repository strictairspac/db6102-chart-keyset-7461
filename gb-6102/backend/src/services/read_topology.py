"""读取拓扑的运行时状态与引擎注入。

真实部署里这里的位置信息应来自 ``SHOW REPLICA STATUS`` / GTID 与健康探针；
验收环境只有一个数据库，因此把“主库是否断开、备库回放位置、同步是否中断”
做成可脚本化的内存状态，控制接口和前端演练台都操作这个单例。测试也可以用
:meth:`ReadTopology.configure_engines` 注入两个 SQLite 引擎验证真实选源。

状态机::

    streaming  ──interrupt()──▶ interrupted ──resume()──▶ catching_up
        ▲                                                       │
        └──────────── catch_up() / 自动追平 ◀──────────────────┘

* streaming：备库正常接单（允许仍有延迟，延迟按单查询判定）。
* interrupted：同步中断，备库退出常规选源。
* catching_up：恢复后追赶中，尚未重新接单；追平后自动回到 streaming。
"""
from __future__ import annotations

import threading
import time
from typing import Any

STREAMING = "streaming"
INTERRUPTED = "interrupted"
CATCHING_UP = "catching_up"


class ReadTopology:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        # 恢复同步后多久自动追平（秒）。测试可置 0 做确定性验证。
        self.auto_catchup_seconds = 1.2
        self.reset()

    # ---------- 状态 ----------
    def reset(self) -> None:
        with self._lock:
            self.primary_available: bool = True
            self.replication: str = STREAMING
            # None 表示健康同步：备库位置随主库最新版本（已追平）。
            # 整数表示备库被钉在某个回放版本（人为延迟/中断冻结）。
            self.pinned_applied: int | None = None
            self.resume_started_at: float | None = None
            self.replica_name: str = "replica-1"
            self._primary_engine: Any = None
            self._replica_engine: Any = None

    # ---------- 引擎注入（测试/真实备库 URL） ----------
    def configure_engines(self, *, primary: Any = None, replica: Any = None) -> None:
        with self._lock:
            if primary is not None:
                self._primary_engine = primary
            if replica is not None:
                self._replica_engine = replica

    def reset_engines(self) -> None:
        with self._lock:
            self._primary_engine = None
            self._replica_engine = None

    def primary_engine_override(self) -> Any:
        return self._primary_engine

    def replica_engine_override(self) -> Any:
        return self._replica_engine

    # ---------- 主库 ----------
    def set_primary_available(self, available: bool) -> dict[str, Any]:
        with self._lock:
            self.primary_available = bool(available)
            return self.state_unlocked(0)

    # ---------- 备库延迟/追平 ----------
    def effective_applied(self, primary_version: int) -> int:
        with self._lock:
            self._maybe_auto_catchup_locked()
            if self.pinned_applied is None:
                return max(0, int(primary_version))
            return max(0, min(int(self.pinned_applied), int(primary_version)))

    def pin_applied_version(self, version: int) -> None:
        with self._lock:
            self.pinned_applied = max(0, int(version))

    def simulate_lag(self, *, behind: int = 1, primary_version: int = 0) -> dict[str, Any]:
        with self._lock:
            behind = max(1, int(behind))
            current = max(0, int(primary_version))
            self.replication = STREAMING
            self.resume_started_at = None
            self.pinned_applied = max(0, current - behind)
            return self.state_unlocked(current)

    def catch_up(self) -> dict[str, Any]:
        with self._lock:
            self.pinned_applied = None
            self.replication = STREAMING
            self.resume_started_at = None
            return self.state_unlocked(0)

    # ---------- 同步中断/恢复 ----------
    def interrupt_replication(self, primary_version: int = 0) -> dict[str, Any]:
        with self._lock:
            applied = self.effective_applied(primary_version)
            self.pinned_applied = applied
            self.replication = INTERRUPTED
            self.resume_started_at = None
            return self.state_unlocked(primary_version)

    def resume_replication(self) -> dict[str, Any]:
        with self._lock:
            if self.replication != INTERRUPTED:
                return self.state_unlocked(0)
            self.replication = CATCHING_UP
            self.resume_started_at = time.monotonic()
            return self.state_unlocked(0)

    def _maybe_auto_catchup_locked(self) -> None:
        if self.replication != CATCHING_UP or self.resume_started_at is None:
            return
        if time.monotonic() - self.resume_started_at >= self.auto_catchup_seconds:
            self.replication = STREAMING
            self.pinned_applied = None
            self.resume_started_at = None

    # ---------- 快照 ----------
    def state(self, primary_version: int = 0) -> dict[str, Any]:
        with self._lock:
            return self.state_unlocked(primary_version)

    def state_unlocked(self, primary_version: int = 0) -> dict[str, Any]:
        self._maybe_auto_catchup_locked()
        applied = self.effective_applied_unlocked(primary_version)
        current = max(0, int(primary_version))
        lag = max(0, current - applied)
        caught_up = self.replication == STREAMING and lag == 0
        return {
            "primary_available": self.primary_available,
            "primary": {"available": self.primary_available, "version": current},
            "replica": {
                "name": self.replica_name,
                "present": True,
                "reachable": True,
                "replication": self.replication,
                "accepting": self.replication == STREAMING,
                "applied_version": applied,
                "lag": lag,
                "caught_up": caught_up,
            },
            # 顶层冗余字段，方便不同前端/测试口径直接取值。
            "replication": self.replication,
            "accepting": self.replication == STREAMING,
            "applied_version": applied,
            "primary_version": current,
            "lag": lag,
            "caught_up": caught_up,
        }

    def effective_applied_unlocked(self, primary_version: int) -> int:
        if self.pinned_applied is None:
            return max(0, int(primary_version))
        return max(0, min(int(self.pinned_applied), int(primary_version)))


# 进程级单例。
topology = ReadTopology()


def reset_topology() -> None:
    """测试夹具/复位接口使用。"""
    topology.reset()
