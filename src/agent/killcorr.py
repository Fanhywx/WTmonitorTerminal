"""用持续减少的友军图标补充本局阵营证据。地图图标没有玩家名。"""
from __future__ import annotations

from collections import deque
from math import isfinite

from .roster import player_key


PRE_WINDOW = 2.0
PRE_GAP = 0.2
POST_WINDOW = 3.0
MIN_DROP_DURATION = 0.2
HISTORY_SECONDS = 12.0


class KillCorrelator:
    """只有唯一可能的友军阵亡与图标下降重合时，才返回受害者。"""

    def __init__(self):
        self._frames: deque[tuple[float, int]] = deque()
        self._deaths: dict[tuple[str, float], float] = {}
        self._pending: set[tuple[str, float]] = set()

    def reset(self) -> None:
        self._frames.clear()
        self._deaths.clear()
        self._pending.clear()

    @property
    def has_pending(self) -> bool:
        return bool(self._pending)

    def feed_frame(self, friend: int, *, now: float) -> None:
        self._frames.append((now, friend))
        while self._frames and now - self._frames[0][0] > HISTORY_SECONDS:
            self._frames.popleft()

    def record_death(self, name: str, match_time: float, local_time: float) -> None:
        if not name or not isfinite(match_time) or match_time <= 0 or not isfinite(local_time):
            return
        key = player_key(name), match_time
        if key not in self._deaths:
            self._deaths[key] = local_time
            self._pending.add(key)

    def friendly_deaths(self, side_of, *, now: float) -> list[str]:
        stale = [key for key, at in self._deaths.items() if now - at > HISTORY_SECONDS]
        for key in stale:
            del self._deaths[key]
            self._pending.discard(key)
        ready = {key for key in self._pending if now - self._deaths[key] >= POST_WINDOW}
        self._pending.difference_update(ready)
        candidates = {key for key in self._deaths if side_of(key[0]) in ("friend", "unknown")}
        return [
            name for name, match_time in sorted(ready & candidates)
            if side_of(name) == "unknown"
            and sum(abs(other_time - match_time) <= POST_WINDOW for _, other_time in candidates) == 1
            and self._has_sustained_drop(self._deaths[name, match_time])
        ]

    def _has_sustained_drop(self, at: float) -> bool:
        before = [count for time, count in self._frames if at - PRE_WINDOW <= time <= at - PRE_GAP]
        if not before or before[-1] == 0:
            return False
        baseline = before[-1]
        since = None
        for time, count in self._frames:
            if not at - PRE_GAP < time <= at + POST_WINDOW:
                continue
            if count >= baseline:
                since = None
            elif since is None:
                since = time
            elif time - since >= MIN_DROP_DURATION:
                return True
        return False
