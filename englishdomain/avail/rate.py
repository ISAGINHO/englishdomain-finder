"""Adaptive per-host rate controller (AIMD): +rate after a clean streak, halve on 429/timeouts, honour Retry-After."""
from __future__ import annotations

import threading
import time


class RateController:
    def __init__(self, floor_interval: float, ceiling_interval: float, start_interval: float,
                 step: float = 0.5, streak: int = 20, clock=time.monotonic, sleep=time.sleep):
        self.floor, self.ceiling = max(0.001, floor_interval), max(floor_interval, ceiling_interval, 0.001)
        self.start = min(max(start_interval, self.floor), self.ceiling)
        self.step, self.streak_needed = step, max(1, streak)
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()
        self._interval: dict = {}
        self._streak: dict = {}
        self._pause_until: dict = {}
        self.slowdowns = self.speedups = 0

    def interval(self, host: str) -> float:
        with self._lock:
            return self._interval.get(host, self.start)

    def rate(self, host: str) -> float:
        """Current allowed requests per second for the host."""
        return 1.0 / self.interval(host)

    def gate(self, host: str) -> None:
        """Block while a back-off pause (Retry-After / 429) is active for this host."""
        while True:
            with self._lock:
                wait = self._pause_until.get(host, 0.0) - self._clock()
            if wait <= 0:
                return
            self._sleep(min(wait, 1.0))

    def ok(self, host: str) -> float:
        """Record a clean result; returns the (possibly shorter) interval."""
        with self._lock:
            cur = self._interval.get(host, self.start)
            n = self._streak.get(host, 0) + 1
            if n >= self.streak_needed:
                n = 0
                cur = max(self.floor, 1.0 / (1.0 / cur + self.step))
                self.speedups += 1
            self._streak[host], self._interval[host] = n, cur
            return cur

    def bad(self, host: str, retry_after: float | None = None) -> float:
        """Record 429/timeout: halve the rate and pause (at least Retry-After). Returns new interval."""
        with self._lock:
            cur = min(self.ceiling, self._interval.get(host, self.start) * 2.0)
            self._interval[host], self._streak[host] = cur, 0
            pause = max(retry_after or 0.0, cur)
            self._pause_until[host] = max(self._pause_until.get(host, 0.0), self._clock() + min(pause, 120.0))
            self.slowdowns += 1
            return cur
