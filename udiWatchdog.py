#!/usr/bin/env python3
"""External RESTART command and self-healing stuck-node watchdog for udi-yolink.

Modeled on udi-NetatmoEnergy's NetatmoWatchdogMixin, adapted for YoLink's
polling loop (with per-device progress heartbeats) and background worker threads.
"""

import json
import os
import sys
import threading
import time
from pathlib import Path
from threading import Thread

try:
    import udi_interface

    logging = udi_interface.LOGGER
except ImportError:
    import logging


def _is_mock_object(obj) -> bool:
    """Return True if obj is a unittest.mock object."""
    mod = getattr(type(obj), "__module__", "") or ""
    return mod.startswith("unittest.mock")


class YoLinkWatchdogMixin:
    """Mixin adding external RESTART command and self-healing watchdog timer."""

    def _init_watchdog_state(
        self,
        check_interval: float = 30.0,
        op_timeout: float = 180.0,
        startup_grace: float = 300.0,
        max_restarts_per_hour: int = 3,
        healthy_reset_seconds: float = 600.0,
        restart_delay: float = 2.0,
        escalation_timeout: float = 15.0,
        state_file: Path = None,
    ) -> None:
        self._watchdog_check_interval = check_interval
        self._watchdog_op_timeout = op_timeout
        self._watchdog_startup_grace = startup_grace
        self._watchdog_max_restarts_per_hour = max_restarts_per_hour
        self._watchdog_healthy_reset_seconds = healthy_reset_seconds
        self._watchdog_restart_delay = restart_delay
        self._watchdog_escalation_timeout = escalation_timeout
        self._watchdog_state_file = (
            Path(state_file)
            if state_file is not None
            else (Path(__file__).resolve().parent / ".watchdog_restarts.json")
        )
        now = time.monotonic()
        self._watchdog_started_ts = now
        self._last_pg3_activity_ts = getattr(self, "_last_pg3_activity_ts", now)
        self._active_poll_started_ts = None
        self._active_poll_progress_ts = None
        self._active_op_name = None
        self._watchdog_stop_event = threading.Event()
        self._watchdog_thread = None
        self._watchdog_budget_cleared = False
        self._watchdog_cap_notified = False
        self._restart_lock = threading.Lock()
        self._restarting = False
        self._restart_timer = None
        self._escalation_timer = None

    def _start_watchdog(self) -> None:
        self._watchdog_stop_event.clear()
        now = time.monotonic()
        self._watchdog_started_ts = now
        self._last_pg3_activity_ts = now
        if self._watchdog_thread is None or not self._watchdog_thread.is_alive():
            self._watchdog_thread = Thread(
                target=self._watchdog_loop,
                name="YoLinkWatchdog",
                daemon=True,
            )
            self._watchdog_thread.start()

    def _stop_watchdog(self) -> None:
        stop_ev = getattr(self, "_watchdog_stop_event", None)
        if stop_ev is not None:
            stop_ev.set()
        restart_timer = getattr(self, "_restart_timer", None)
        if restart_timer is not None:
            restart_timer.cancel()
            self._restart_timer = None
        esc_timer = getattr(self, "_escalation_timer", None)
        if esc_timer is not None:
            esc_timer.cancel()
            self._escalation_timer = None

    def _mark_poll_start(self, polltype: str) -> None:
        now = time.monotonic()
        self._last_pg3_activity_ts = now
        self._active_poll_started_ts = now
        self._active_poll_progress_ts = now
        self._active_op_name = f"systemPoll({polltype})"

    def _mark_poll_progress(self) -> None:
        now = time.monotonic()
        self._active_poll_progress_ts = now
        self._last_pg3_activity_ts = now

    def _mark_poll_end(self) -> None:
        self._active_poll_started_ts = None
        self._active_poll_progress_ts = None
        self._active_op_name = None
        self._last_pg3_activity_ts = time.monotonic()

    def _get_pg3_short_poll(self) -> int:
        try:
            config = self.poly.getConfig()
            if isinstance(config, dict) and config.get("shortPoll") is not None:
                return int(config["shortPoll"])
        except Exception:
            pass
        return 60

    def _get_watchdog_timeout_override(self):
        params = getattr(self, "Parameters", None)
        if params is None:
            return None
        try:
            if "WATCHDOG_TIMEOUT" not in params:
                return None
            raw = params["WATCHDOG_TIMEOUT"]
        except Exception:
            return None
        if raw is None or str(raw).strip() == "":
            return None
        try:
            return float(str(raw).strip())
        except (TypeError, ValueError):
            return None

    def _is_watchdog_disabled(self) -> bool:
        override = self._get_watchdog_timeout_override()
        return override is not None and override <= 0

    def _get_missed_poll_timeout(self) -> float:
        override = self._get_watchdog_timeout_override()
        if override is not None:
            return 0.0 if override <= 0 else float(override)
        short_poll = self._get_pg3_short_poll()
        if short_poll <= 0:
            return 0.0
        return float(max(3 * short_poll, 900))

    def _load_watchdog_restarts(self, now_wall: float = None) -> list:
        if now_wall is None:
            now_wall = time.time()
        try:
            if not self._watchdog_state_file.exists():
                return []
            data = json.loads(self._watchdog_state_file.read_text(encoding="utf-8"))
            if not isinstance(data, list):
                return []
            return [
                float(ts)
                for ts in data
                if isinstance(ts, (int, float)) and 0 <= (now_wall - float(ts)) < 3600
            ]
        except Exception:
            return []

    def _record_watchdog_restart(self, now_wall: float = None) -> list:
        if now_wall is None:
            now_wall = time.time()
        recent = self._load_watchdog_restarts(now_wall)
        recent.append(float(now_wall))
        try:
            self._watchdog_state_file.write_text(
                json.dumps(recent), encoding="utf-8"
            )
        except Exception as err:
            logging.warning(f"[WATCHDOG] Could not persist restart state: {err}")
        return recent

    def _clear_watchdog_restarts(self) -> None:
        try:
            if self._watchdog_state_file.exists():
                self._watchdog_state_file.unlink()
        except Exception:
            pass
        self._watchdog_cap_notified = False
        notices = getattr(getattr(self, "poly", None), "Notices", None)
        if notices is not None and "watchdog" in notices:
            try:
                if hasattr(notices, "delete"):
                    notices.delete("watchdog")
                else:
                    del notices["watchdog"]
            except Exception:
                pass

    def _check_watchdog_once(self, now_mono: float = None, now_wall: float = None):
        if now_mono is None:
            now_mono = time.monotonic()
        if now_wall is None:
            now_wall = time.time()
        if self._restarting or self._is_watchdog_disabled():
            return None
        if not (
            getattr(self, "nodeDefineDone", False)
            and getattr(self, "pollStart", False)
        ):
            return None
        if (
            not self._watchdog_budget_cleared
            and (now_mono - self._watchdog_started_ts)
            >= self._watchdog_healthy_reset_seconds
        ):
            self._clear_watchdog_restarts()
            self._watchdog_budget_cleared = True
        if (now_mono - self._watchdog_started_ts) < self._watchdog_startup_grace:
            return None

        # 1. Stuck in-flight poll (progress updated per device iteration)
        if self._active_poll_started_ts is not None:
            progress_ts = (
                self._active_poll_progress_ts
                if self._active_poll_progress_ts is not None
                else self._active_poll_started_ts
            )
            if (now_mono - progress_ts) > self._watchdog_op_timeout:
                elapsed = int(now_mono - progress_ts)
                return f"{self._active_op_name or 'systemPoll'} stuck for {elapsed}s"

        # 2. Dead YoLink background worker threads on active connections
        for label, pac in (
            ("cloud", getattr(self, "yoAccess", None)),
            ("local", getattr(self, "yoLocal", None)),
        ):
            if pac is None or _is_mock_object(pac):
                continue
            stop_ev = getattr(pac, "STOP", None)
            if isinstance(stop_ev, threading.Event) and stop_ev.is_set():
                continue
            for attr_name, thread_desc in (
                ("_token_monitor_thread", "token monitor"),
                ("_retry_thread", "retry queue"),
            ):
                worker = getattr(pac, attr_name, None)
                if worker is None or _is_mock_object(worker):
                    continue
                is_alive = getattr(worker, "is_alive", None)
                if callable(is_alive) and not is_alive():
                    return f"YoLink {label} {thread_desc} thread died unexpectedly"

        # 3. Missed PG3x polls (uses dynamic shortPoll; default max(3*shortPoll, 900))
        missed_poll_timeout = self._get_missed_poll_timeout()
        if missed_poll_timeout > 0 and (
            now_mono - self._last_pg3_activity_ts
        ) > missed_poll_timeout:
            elapsed = int(now_mono - self._last_pg3_activity_ts)
            return (
                f"No PG3x poll activity for {elapsed}s "
                f"(threshold {int(missed_poll_timeout)}s)"
            )

        return None

    def _handle_watchdog_trigger(self, reason: str, now_wall: float = None) -> bool:
        recent = self._load_watchdog_restarts(now_wall)
        if len(recent) >= self._watchdog_max_restarts_per_hour:
            logging.error(
                f"[WATCHDOG] Restart cap reached ({len(recent)}/{self._watchdog_max_restarts_per_hour} "
                f"in past hour); not restarting for: {reason}"
            )
            if not self._watchdog_cap_notified:
                notices = getattr(getattr(self, "poly", None), "Notices", None)
                if notices is not None:
                    notices["watchdog"] = (
                        f"Watchdog paused after {self._watchdog_max_restarts_per_hour} restarts "
                        f"in 1 hour ({reason}). Check logs and restart manually."
                    )
                self._watchdog_cap_notified = True
            return False

        self._record_watchdog_restart(now_wall)
        logging.error(f"[WATCHDOG] Triggering plugin restart: {reason}")
        return self._schedule_restart(
            reason=f"watchdog: {reason}", escalate_on_hang=True
        )

    def _watchdog_loop(self) -> None:
        while not self._watchdog_stop_event.wait(self._watchdog_check_interval):
            try:
                reason = self._check_watchdog_once()
                if reason:
                    self._handle_watchdog_trigger(reason)
            except Exception as err:
                logging.error(f"[WATCHDOG] Error in watchdog loop: {err}")

    def restart(self, command=None) -> bool:
        logging.info("[RESTART] Restart Plugin command received")
        self._clear_watchdog_restarts()
        return self._schedule_restart(
            reason="IoX RESTART command", escalate_on_hang=False
        )

    def _schedule_restart(self, reason: str, escalate_on_hang: bool = False) -> bool:
        with self._restart_lock:
            if self._restarting:
                logging.info(
                    f"[RESTART] Restart already scheduled; ignoring request ({reason})"
                )
                return False
            self._restarting = True
        self._watchdog_stop_event.set()
        timer = threading.Timer(
            self._watchdog_restart_delay,
            self._execute_restart,
            args=(reason, escalate_on_hang),
        )
        timer.daemon = True
        self._restart_timer = timer
        timer.start()
        return True

    def _execute_restart(self, reason: str, escalate_on_hang: bool = False) -> None:
        logging.warning(f"[RESTART] Executing plugin restart ({reason})")
        restarter = getattr(getattr(self, "poly", None), "restart", None)
        if callable(restarter):
            if escalate_on_hang and self._watchdog_escalation_timeout > 0:
                esc_timer = threading.Timer(
                    self._watchdog_escalation_timeout,
                    self._execv_restart,
                    args=(f"escalation after poly.restart timeout: {reason}",),
                )
                esc_timer.daemon = True
                self._escalation_timer = esc_timer
                esc_timer.start()
            try:
                restarter()
            except Exception as err:
                logging.error(
                    f"[RESTART] poly.restart() failed ({err}); falling back to os.execv"
                )
                self._execv_restart(reason)
        else:
            self._execv_restart(reason)

    def _execv_restart(self, reason: str) -> None:
        logging.warning(f"[RESTART] Replacing process via os.execv ({reason})")
        save_names = getattr(self, "saveNodeNames", None)
        if callable(save_names):
            try:
                save_names()
            except Exception:
                pass
        try:
            from udiYolinkLib import save_all_node_states

            poly = getattr(self, "poly", None)
            if poly is not None:
                save_all_node_states(poly)
        except Exception:
            pass
        for pac in (getattr(self, "yoAccess", None), getattr(self, "yoLocal", None)):
            if pac is not None:
                stopper = getattr(pac, "shut_down", None)
                if callable(stopper):
                    try:
                        stopper()
                    except Exception:
                        pass
        for stream in (sys.stdout, sys.stderr):
            try:
                if stream is not None:
                    stream.flush()
            except Exception:
                pass
        try:
            for handler in getattr(logging, "handlers", ()):
                try:
                    handler.flush()
                except Exception:
                    pass
        except Exception:
            pass
        os.execv(sys.executable, [sys.executable] + sys.argv)
