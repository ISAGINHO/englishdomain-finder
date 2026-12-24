"""HuntRunner: runs an engine in a background thread and hands events to the Streamlit page through a
thread-safe queue. The page calls drain() on its own thread, so session_state is never touched from the worker."""
from __future__ import annotations

import queue
import threading
import time
import traceback

from .helpers import FUNNEL_STAGES, redact, trend


class HuntRunner:
    def __init__(self, engine, *, target: int = 20, settings=None, secrets=(), on_finish=None):
        from .settings import UiSettings
        self.engine, self.target = engine, target
        self.settings = settings or UiSettings()
        self._secrets, self._on_finish = tuple(secrets), on_finish
        self._q: queue.Queue = queue.Queue(maxsize=self.settings.queue_max)
        self._thread: threading.Thread | None = None
        self._finished = threading.Event()
        self.started_at = 0.0
        # state below is only mutated by drain() (main thread)
        self.funnel = {k: 0 for k, _ in FUNNEL_STAGES}
        self.feed: list[str] = []
        self.arms: dict[str, dict] = {}
        self.found: list[dict] = []
        self.errors: list[str] = []
        self.done: dict | None = None
        self.result = None
        self.crash: str | None = None

    @classmethod
    def create(cls, builder, **kw) -> "HuntRunner":
        """builder(progress) -> engine. The runner's own emit() is the engine's progress callback."""
        r = cls(None, **kw)
        r.engine = builder(r.emit)
        return r

    # -- worker side -------------------------------------------------------
    def emit(self, ev: dict) -> None:
        """Engine progress callback (called from the worker thread). Never blocks, never raises."""
        try:
            self._q.put_nowait(ev)
        except queue.Full:
            try:
                self._q.get_nowait()              # drop the oldest event, keep the newest
                self._q.put_nowait(ev)
            except Exception:
                pass

    def _work(self) -> None:
        try:
            self.result = self.engine.run()
        except BaseException as e:                # a crash must show up as an error, never as a blank page
            self.crash = redact(f"{type(e).__name__}: {e}", self._secrets)
            self.emit({"type": "error", "msg": f"The hunt crashed: {self.crash}"})
            self._tb = redact(traceback.format_exc(), self._secrets)
        finally:
            if self._on_finish:
                try:
                    self._on_finish(self)
                except Exception:
                    pass
            self._finished.set()

    # -- control -----------------------------------------------------------
    def start(self) -> "HuntRunner":
        self.started_at = time.time()
        self._thread = threading.Thread(target=self._work, name="smart-hunt", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        try:
            self.engine.stop()
        except Exception as e:
            self.errors.append(redact(f"Could not stop cleanly: {e}", self._secrets))

    def join(self, timeout: float | None = None) -> bool:
        self._finished.wait(timeout)
        return self._finished.is_set()

    @property
    def running(self) -> bool:
        return self._thread is not None and not self._finished.is_set()

    @property
    def finished(self) -> bool:
        return self._finished.is_set() and self._q.empty()

    # -- page side ---------------------------------------------------------
    def drain(self) -> int:
        """Apply all queued events to the state. Call from the page thread. Returns how many were applied."""
        n = 0
        while True:
            try:
                ev = self._q.get_nowait()
            except queue.Empty:
                break
            self._apply(ev if isinstance(ev, dict) else {})
            n += 1
        self._refresh_arms()
        return n

    def _say(self, msg) -> None:
        self.feed.append(redact(msg, self._secrets))
        del self.feed[: -self.settings.feed_max]

    def _apply(self, ev: dict) -> None:
        t = ev.get("type")
        if t in ("status", "note") and ev.get("msg"):
            self._say(ev["msg"])
        elif t == "error":
            self.errors.append(redact(ev.get("msg", "error"), self._secrets))
        elif t == "funnel":
            for k, _ in FUNNEL_STAGES:
                if isinstance(ev.get(k), (int, float)):
                    self.funnel[k] = int(ev[k])
        elif t == "found":
            self.found.append({k: ev.get(k) for k in ("domain", "score", "recipe")})
            self._say(f"Found {ev.get('domain', '?')} (score {ev.get('score', '?')}, {ev.get('recipe', '?')}).")
        elif t == "arm":
            a = self.arms.setdefault(str(ev.get("recipe", "?")), {"pulls": 0, "reward": 0.0, "hist": []})
            a["pulls"], a["reward"] = int(ev.get("pulls", 0) or 0), float(ev.get("reward", 0) or 0)
            a["hist"] = (a["hist"] + [a["reward"]])[-12:]
        elif t == "done":
            self.done = {"found": int(ev.get("found", 0) or 0), "msg": str(ev.get("msg", ""))}

    def _refresh_arms(self) -> None:
        """Prefer the engine's own arm_table() when it exists (guarded: it is read while the engine runs)."""
        table = getattr(self.engine, "arm_table", None)
        if not callable(table):
            return
        try:
            for row in table() or []:
                a = self.arms.setdefault(str(row.get("recipe", "?")), {"pulls": 0, "reward": 0.0, "hist": []})
                a["pulls"] = int(row.get("pulls", a["pulls"]) or 0)
                a["reward"] = float(row.get("yield", row.get("reward", a["reward"])) or 0)
        except Exception:
            pass

    def arm_rows(self) -> list[dict]:
        rows = [{"recipe": k, "pulls": v["pulls"], "yield": round(v["reward"], 3), "trend": trend(v["hist"])}
                for k, v in self.arms.items()]
        return sorted(rows, key=lambda r: (-r["yield"], -r["pulls"]))

    def checker_stats(self) -> dict | None:
        fn = getattr(self.engine, "checker_stats", None)
        try:
            return dict(fn()) if callable(fn) else None
        except Exception:
            return None

    def stop_reason(self) -> str:
        if self.crash:
            return "crashed"
        if self.result is not None:
            return str(getattr(self.result, "stop_reason", "") or (self.done or {}).get("msg", ""))
        return (self.done or {}).get("msg", "")

    def rows(self) -> list[dict]:
        return list(getattr(self.result, "rows", None) or [])
