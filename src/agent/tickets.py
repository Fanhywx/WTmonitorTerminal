"""Estimate ground battle tickets from live capture points and HUD deaths."""

from dataclasses import dataclass
from math import ceil, isfinite

from .roster import normalize_key


START_TICKETS_BY_ZONE_COUNT = {1: 16_000, 3: 18_000}
CAPTURE_TICKETS_PER_SECOND = 28
TICKETS_PER_DEATH = 100
STANDARD_TEAM_SIZE = 16


def capture_bleed_rate(own: int | None, other: int | None) -> float:
    """Empirical capture bleed: independent imbalance and sparse-population factors.

    Three caps the imbalance factor, not the combined rate. Zero active on
    one side can still mean players are waiting to respawn, not a finished
    battle. Missing/invalid counts and an entirely empty frame use the base.
    """
    if any(type(n) is not int or n < 0 for n in (own, other)):
        return float(CAPTURE_TICKETS_PER_SECOND)
    return _bleed_rate(own, other, own + other)


def _bleed_rate(own: int, other: int, total: int) -> float:
    if total == 0:
        return float(CAPTURE_TICKETS_PER_SECOND)
    imbalance = min(3.0, max(1.0, other / own - 1.0)) if own else 1.0
    sparse = max(1.0, 1.0 + 0.2 * (12 - total))
    return CAPTURE_TICKETS_PER_SECOND * imbalance * sparse


@dataclass(frozen=True)
class PopulationEvidence:
    possible: tuple[int, int]
    visible: tuple[int, int]


def estimate_population(roster, objects=()) -> PopulationEvidence:
    """Estimate possible participants and visible units in a live battle.

    The roster can miss a respawn until the player reappears in the HUD log.
    Count players marked as respawning toward the forecast until they leave.
    """
    known, left, visible = [0, 0], [0, 0], [0, 0]
    teams = {"me": 0, "friend": 0, "enemy": 1}
    for name in roster.display_names():  # also merges aliases of our own name
        team = teams.get(roster.side_of(name))
        if team is not None:
            known[team] += 1
            left[team] += roster.status_of(name) == "left"
    player_seen = False
    for obj in objects:
        if obj.x is None or obj.y is None or obj.is_segment:
            continue
        if obj.is_player:
            if not player_seen:
                visible[0] += 1
                player_seen = True
        elif obj.type in ("ground_model", "aircraft"):
            team = teams.get(obj.side)
            if team is not None:
                visible[team] += 1
    # Map visibility depends on spotting. Only the roster informs team strength.
    possible = [max(STANDARD_TEAM_SIZE, known[t]) - left[t] for t in (0, 1)]
    return PopulationEvidence((possible[0], possible[1]), (visible[0], visible[1]))


class TicketEstimate:
    def __init__(self, freshness: float):
        self.freshness = freshness
        self.reset()

    def reset(self) -> None:
        self.points: tuple[int, int] | None = None
        self.zone_count = 0
        self.losing_team: int | None = None
        self.last_frame_at = 0.0
        self.capture_losses = [0.0, 0.0]
        self.population: PopulationEvidence | None = None
        self._accounted_at: float | None = None
        self.death_losses = [0, 0]
        self.deaths_seen: set[tuple[str, float]] = set()
        self.pending_deaths: dict[tuple[str, float], str] = {}

    def observe(self, objects, now: float) -> bool:
        """Use live single-point or three-point frames, including mid-battle joins."""
        zones = {}
        for obj in objects:
            if obj.type != "capture_zone" and obj.icon != "capture_zone":
                continue
            key = obj.zone_label.upper() if obj.zone_label else obj.zone_id
            if key == -1:
                key = (obj.x, obj.y, obj.sx, obj.sy, obj.ex, obj.ey)
            owner = obj.zone_owner
            if key in zones and zones[key] != owner:
                return False
            zones[key] = owner
        count = len(zones)
        if count not in START_TICKETS_BY_ZONE_COUNT or count < self.zone_count:
            return False

        points = (sum(side == "friend" for side in zones.values()),
                  sum(side == "enemy" for side in zones.values()))
        self._accrue(now, changed_points=points != self.points)
        self.points = points
        self.zone_count = count
        if points[0] == points[1]:
            self.losing_team = None
        else:
            self.losing_team = 0 if points[0] < points[1] else 1
        self.last_frame_at = now
        return True

    def rate(self, team: int) -> float:
        if self.population is None:
            return float(CAPTURE_TICKETS_PER_SECOND)
        possible = self.population.possible
        return capture_bleed_rate(possible[team], possible[1 - team])

    def _accrue(self, now: float, *, changed_points: bool = False) -> None:
        if self._accounted_at is not None and self.losing_team is not None:
            elapsed = max(0.0, now - self._accounted_at)
            if changed_points:
                elapsed = min(elapsed, self.freshness)
            self.capture_losses[self.losing_team] += elapsed * self.rate(self.losing_team)
        self._accounted_at = max(now, self._accounted_at) if self._accounted_at is not None else now

    def update_population(self, population: PopulationEvidence | None, now: float) -> None:
        """Settle the old rate first; never recalculate past bleed at a new rate."""
        if population != self.population:
            self._accrue(now)
            self.population = population

    def record_death(self, name: str | None, timestamp: float) -> None:
        if not name or not isfinite(timestamp) or timestamp <= 0:
            return
        key = (normalize_key(name), timestamp)
        if key not in self.deaths_seen:
            self.deaths_seen.add(key)
            self.pending_deaths[key] = name

    def resolve_deaths(self, side_of) -> None:
        teams = {"me": 0, "friend": 0, "enemy": 1}
        for key, name in tuple(self.pending_deaths.items()):
            team = teams.get(side_of(name))
            if team is not None:
                self.death_losses[team] += TICKETS_PER_DEATH
                del self.pending_deaths[key]

    def seconds_left(self, now: float) -> int | None:
        elapsed = max(0.0, now - self.last_frame_at)
        team = self.losing_team
        if team is None or elapsed > self.freshness:
            return None
        rate = self.rate(team)
        pending = max(0.0, now - self._accounted_at) if self._accounted_at is not None else 0.0
        tickets = (START_TICKETS_BY_ZONE_COUNT[self.zone_count] - self.death_losses[team]
                   - self.capture_losses[team] - pending * rate)
        return max(0, ceil(tickets / rate))
