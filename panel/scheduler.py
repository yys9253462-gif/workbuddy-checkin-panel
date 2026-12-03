# -*- coding: utf-8 -*-
"""内置轻量定时调度器：固定按北京时间触发，无第三方调度依赖，支持精准倒计时查询。"""

import datetime
import threading

from .runner import RunManager
from .storage import PanelStore, TZ_SHANGHAI, now_shanghai


class ScheduleManager:
    """后台常驻定时触发器。"""

    def __init__(self, store: PanelStore, runner: RunManager):
        self.store = store
        self.runner = runner
        self._stop_event = threading.Event()
        self._thread = None
        self._last_fired = {}
        self._lock = threading.Lock()

    def start(self) -> None:
        """启动后台调度守护线程。"""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True, name="wb-scheduler")
            self._thread.start()

    def stop(self) -> None:
        """通知后台调度线程退出。"""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.tick_once()
            except Exception:
                pass
            self._stop_event.wait(10.0)

    def tick_once(self, current_dt: datetime.datetime = None) -> list:
        """检查当前分钟是否命中定时计划，返回本次触发的任务编号列表（便于单元测试）。"""
        now_dt = current_dt or now_shanghai()
        cfg = self.store.load_config().get("scheduler") or {}
        if not cfg.get("enabled", True):
            return []

        hm = now_dt.strftime("%H:%M")
        minute_key = now_dt.strftime("%Y-%m-%d %H:%M")
        triggered = []

        for item in cfg.get("schedules") or []:
            if not item.get("enabled", True):
                continue
            if str(item.get("time") or "").strip() != hm:
                continue
            sid = str(item.get("id") or hm)
            with self._lock:
                if self._last_fired.get(sid) == minute_key:
                    continue
                self._last_fired[sid] = minute_key
            mode = str(item.get("mode") or "full")
            ok, payload, _ = self.runner.start_run(trigger_type="schedule", mode=mode, target_account="")
            if ok:
                triggered.append(payload["run_id"])
            # 每分钟至多触发一次任务，避免同分钟重叠计划争抢锁
            break

        return triggered

    def get_next_run_info(self, current_dt: datetime.datetime = None) -> dict:
        """计算下一次即将触发的定时计划及其倒计时秒数。"""
        now_dt = current_dt or now_shanghai()
        cfg = self.store.load_config().get("scheduler") or {}
        if not cfg.get("enabled", True):
            return {"enabled": False, "next_run": None}

        candidates = []
        for item in cfg.get("schedules") or []:
            if not item.get("enabled", True):
                continue
            t_str = str(item.get("time") or "").strip()
            parts = t_str.split(":")
            if len(parts) != 2:
                continue
            try:
                hh, mm = int(parts[0]), int(parts[1])
            except ValueError:
                continue
            target = now_dt.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if target <= now_dt:
                target = target + datetime.timedelta(days=1)
            delta_sec = int((target - now_dt).total_seconds())
            candidates.append(
                (
                    delta_sec,
                    {
                        "id": item.get("id", ""),
                        "name": item.get("name", t_str),
                        "time": t_str,
                        "mode": item.get("mode", "full"),
                        "next_at": target.astimezone(TZ_SHANGHAI).strftime("%Y-%m-%d %H:%M"),
                        "in_seconds": delta_sec,
                    },
                )
            )

        if not candidates:
            return {"enabled": True, "next_run": None}
        candidates.sort(key=lambda x: x[0])
        return {"enabled": True, "next_run": candidates[0][1]}
