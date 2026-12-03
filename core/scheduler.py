"""
CourtCommand scheduling engine.

Pure Python with no Django or database imports, so it can be unit-tested on its
own and reused for the live preview. The same input always produces the same
schedule.

Pipeline
  1. Work out how many games the division should have (mode + max-games override).
  2. Spread those games evenly across the weeks being (re)generated.
  3. For each week, build "rounds" of games:
       - clean round robin -> circle method (perfectly balanced)
       - everything else   -> fairness-weighted pairing + exact min-cost matching
       - scramble          -> partner rotation + opponent matching
  4. Pack each week's games into time slots x courts, never double-booking a
     participant, avoiding back-to-back games when there is slack and rotating
     courts so they're used evenly.
  5. Summarise (finish time, fit, games per team) and explain tradeoffs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import ceil, floor
from typing import Callable, Literal, Optional

ScheduleMode = Literal["ROUND_ROBIN", "TOTAL_GAMES"]
ParticipantKind = Literal["TEAMS", "SCRAMBLE"]
Side = tuple[str, ...]


@dataclass(frozen=True)
class ScheduleConfig:
    kind: ParticipantKind
    mode: ScheduleMode
    games_vs_each: int  # round robin: times each pair meets
    games_per_participant: int  # total-games mode and scramble
    max_games: Optional[int]  # override of the total; may be above OR below the calculated number
    courts: tuple[str, ...]  # court ids in display order
    weeks: int  # 1 for a tournament
    start_minutes: int
    end_minutes: int
    game_minutes: int
    buffer_minutes: int


@dataclass(frozen=True)
class LockedGame:
    """Already played or in progress. Never moved or changed."""

    week: int
    side_a: Side
    side_b: Side


@dataclass(frozen=True)
class Pairing:
    side_a: Side
    side_b: Side


@dataclass(frozen=True)
class PlannedGame:
    week: int
    round: int
    slot: int
    court_id: str
    court_index: int
    start_minutes: int
    end_minutes: int
    side_a: Side
    side_b: Side


@dataclass
class ScheduleSummary:
    participants: int
    calculated_games: int
    target_games: int
    new_games: int
    locked_games: int
    games_min: int
    games_max: int
    games_avg: float
    byes_min: int
    byes_max: int
    rounds: int
    slots_available: int
    slots_needed: int
    capacity_per_week: int
    finish_minutes: int
    fits: bool
    unscheduled: int


@dataclass
class ScheduleResult:
    games: list[PlannedGame]
    summary: ScheduleSummary
    warnings: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def parse_time(hhmm: str) -> int:
    h, _, m = hhmm.partition(":")
    return int(h or 0) * 60 + int(m or 0)


def format_minutes(total: int) -> str:
    h24 = (total // 60) % 24
    m = total % 60
    suffix = "pm" if h24 >= 12 else "am"
    h12 = 12 if h24 % 12 == 0 else h24 % 12
    return f"{h12}:{m:02d}{suffix}"


def _pair_key(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a < b else (b, a)


class Tracker:
    """Fairness counters: games played, byes, times met as opponents, times partnered."""

    def __init__(self) -> None:
        self.games: dict[str, int] = {}
        self.byes: dict[str, int] = {}
        self.met: dict[tuple[str, str], int] = {}
        self.partners: dict[tuple[str, str], int] = {}

    def g(self, pid: str) -> int:
        return self.games.get(pid, 0)

    def bye(self, pid: str) -> int:
        return self.byes.get(pid, 0)

    def met_count(self, a: str, b: str) -> int:
        return self.met.get(_pair_key(a, b), 0)

    def partner_count(self, a: str, b: str) -> int:
        return self.partners.get(_pair_key(a, b), 0)

    def record(self, p: Pairing | LockedGame) -> None:
        for pid in (*p.side_a, *p.side_b):
            self.games[pid] = self.g(pid) + 1
        for a in p.side_a:
            for b in p.side_b:
                k = _pair_key(a, b)
                self.met[k] = self.met.get(k, 0) + 1
        for side in (p.side_a, p.side_b):
            for i in range(len(side)):
                for j in range(i + 1, len(side)):
                    k = _pair_key(side[i], side[j])
                    self.partners[k] = self.partners.get(k, 0) + 1

    def record_byes(self, available: list[str], round_: list[Pairing]) -> None:
        playing = {pid for p in round_ for pid in (*p.side_a, *p.side_b)}
        for pid in available:
            if pid not in playing:
                self.byes[pid] = self.bye(pid) + 1


def calculated_game_count(n: int, kind: ParticipantKind, mode: ScheduleMode, games_vs_each: int, games_per_participant: int) -> int:
    """How many games the format itself calls for (before any max-games override)."""
    if kind == "SCRAMBLE":
        return 0 if n < 4 else ceil(n * max(0, games_per_participant) / 4)
    if n < 2:
        return 0
    if mode == "ROUND_ROBIN":
        return n * (n - 1) // 2 * max(0, games_vs_each)
    return n * max(0, games_per_participant) // 2


def slots_available(start_minutes: int, end_minutes: int, game_minutes: int, buffer_minutes: int) -> int:
    step = game_minutes + buffer_minutes
    if step <= 0:
        return 0
    return max(0, (end_minutes - start_minutes + buffer_minutes) // step)


# ---------------------------------------------------------------------------
# Pairing generators
# ---------------------------------------------------------------------------

_BYE = "__BYE__"


def circle_rounds(ids: list[str], cycles: int) -> list[list[Pairing]]:
    """Circle (polygon) method: fix one participant, rotate the rest. Every pair meets once per cycle."""
    if len(ids) < 2 or cycles <= 0:
        return []
    lst = ids + [_BYE] if len(ids) % 2 else list(ids)
    n = len(lst)
    rounds: list[list[Pairing]] = []
    for c in range(cycles):
        for r in range(n - 1):
            round_: list[Pairing] = []
            for i in range(n // 2):
                a, b = lst[i], lst[n - 1 - i]
                if _BYE in (a, b):
                    continue
                flip = (c + (r if i == 0 else 0)) % 2 == 1  # vary which side is listed first
                round_.append(Pairing((b,), (a,)) if flip else Pairing((a,), (b,)))
            rounds.append(round_)
            lst = [lst[0], lst[-1], *lst[1:-1]]
    return rounds


def _fairness_order(ids: list[str], t: Tracker, round_idx: int) -> list[str]:
    """Participants who have played least (and sat out most) go first."""
    n = max(1, len(ids))
    rot = {pid: (i + round_idx * 3) % n for i, pid in enumerate(ids)}
    return sorted(ids, key=lambda pid: (t.g(pid), -t.bye(pid), rot[pid]))


def min_cost_matching(count: int, cost: Callable[[int, int], float]) -> list[tuple[int, int]]:
    """Minimum-cost perfect matching on `count` items (must be even).
    Exact bitmask DP up to 16 items; greedy with several starting points above that."""
    if count <= 1:
        return []
    if count <= 16:
        full = (1 << count) - 1
        inf = float("inf")
        dp = [inf] * (1 << count)
        choice = [-1] * (1 << count)
        dp[full] = 0.0
        for mask in range(full - 1, -1, -1):
            i = 0
            while i < count and mask & (1 << i):
                i += 1
            if i >= count:
                continue
            best = inf
            for j in range(i + 1, count):
                if mask & (1 << j):
                    continue
                c = cost(i, j) + dp[mask | (1 << i) | (1 << j)]
                if c < best:
                    best = c
                    choice[mask] = j
            dp[mask] = best
        pairs: list[tuple[int, int]] = []
        mask = 0
        while mask != full:
            i = 0
            while mask & (1 << i):
                i += 1
            j = choice[mask]
            if j < 0:
                break
            pairs.append((i, j))
            mask |= (1 << i) | (1 << j)
        return pairs

    best_pairs: list[tuple[int, int]] = []
    best_cost = float("inf")
    for start in range(min(count, 12)):
        pool = [(k + start) % count for k in range(count)]
        pairs = []
        total = 0.0
        while len(pool) > 1:
            a = pool.pop(0)
            bi = min(range(len(pool)), key=lambda k: cost(a, pool[k]))
            total += cost(a, pool[bi])
            pairs.append((a, pool.pop(bi)))
        if total < best_cost:
            best_cost, best_pairs = total, pairs
    return best_pairs


def greedy_team_round(available: list[str], quota: int, t: Tracker, round_idx: int) -> list[Pairing]:
    """Choose the participants who have played least, then pair them to minimise repeat opponents."""
    k = min(quota, len(available) // 2)
    if k <= 0:
        return []
    chosen = _fairness_order(available, t, round_idx)[: k * 2]

    def cost(i: int, j: int) -> float:
        m = t.met_count(chosen[i], chosen[j])
        return m * m * 1000 + m * 100

    return [Pairing((chosen[i],), (chosen[j],)) for i, j in min_cost_matching(len(chosen), cost)]


def scramble_round(available: list[str], quota: int, t: Tracker, round_idx: int) -> list[Pairing]:
    """Choose who plays, rotate partners (fewest repeats), then pair those teams into games."""
    k = min(quota, len(available) // 4)
    if k <= 0:
        return []
    chosen = _fairness_order(available, t, round_idx)[: k * 4]

    def partner_cost(i: int, j: int) -> float:
        p = t.partner_count(chosen[i], chosen[j])
        return p * p * 1000 + t.met_count(chosen[i], chosen[j])

    teams = [(chosen[i], chosen[j]) for i, j in min_cost_matching(len(chosen), partner_cost)]

    def game_cost(i: int, j: int) -> float:
        return sum(t.met_count(p, q) ** 2 for p in teams[i] for q in teams[j])

    return [Pairing(teams[i], teams[j]) for i, j in min_cost_matching(len(teams), game_cost)]


# ---------------------------------------------------------------------------
# Slot + court assignment
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _RoundGame:
    pairing: Pairing
    round: int


def assign_slots(games: list[_RoundGame], n_courts: int, first_slot: int) -> list[tuple[_RoundGame, int, int]]:
    """Returns (game, slot, court_index). Never double-books; avoids back-to-back when possible."""
    out: list[tuple[_RoundGame, int, int]] = []
    if n_courts == 0:
        return out
    queue = list(games)
    slot = first_slot
    prev: set[str] = set()
    while queue:
        in_slot: set[str] = set()
        placed: list[_RoundGame] = []
        for pass_no in (1, 2):  # pass 1 skips anyone who just played; pass 2 fills the remaining courts
            i = 0
            while i < len(queue) and len(placed) < n_courts:
                ps = (*queue[i].pairing.side_a, *queue[i].pairing.side_b)
                if any(p in in_slot for p in ps) or (pass_no == 1 and any(p in prev for p in ps)):
                    i += 1
                    continue
                placed.append(queue.pop(i))
                in_slot.update(ps)
        for j, g in enumerate(placed):
            out.append((g, slot, (j + slot) % n_courts))  # rotate the starting court for even usage
        prev = in_slot
        slot += 1
    return out


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def generate_schedule(
    participants: list[str],
    config: ScheduleConfig,
    locked: Optional[list[LockedGame]] = None,
    from_week: int = 1,
    first_slot: int = 0,
    absences: Optional[dict[int, list[str]]] = None,
    first_round: int = 0,
) -> ScheduleResult:
    participants = list(dict.fromkeys(participants))
    n = len(participants)
    locked = locked or []
    absences = absences or {}
    from_week = max(1, from_week)
    warnings: list[str] = []
    suggestions: list[str] = []
    side_size = 2 if config.kind == "SCRAMBLE" else 1
    min_players = side_size * 2
    weeks = max(1, config.weeks)
    unit = "player" if side_size == 2 or config.kind == "SCRAMBLE" else "team"

    calculated = calculated_game_count(n, config.kind, config.mode, config.games_vs_each, config.games_per_participant)
    target = max(0, config.max_games) if config.max_games is not None else calculated

    if n < min_players:
        warnings.append(
            f"Scramble needs at least 4 players (you have {n})." if config.kind == "SCRAMBLE" else f"Add at least 2 teams or players to build a schedule (you have {n})."
        )
    if not config.courts:
        warnings.append("No courts are assigned to this division.")
    if config.max_games is not None and config.max_games != calculated:
        if config.max_games > calculated:
            warnings.append(
                f"Max games override: {config.max_games - calculated} more than the format's {calculated}."
            )
        else:
            warnings.append(f"Max games capped at {config.max_games} (format: {calculated}).")

    t = Tracker()
    for g in locked:
        t.record(g)

    weeks_to_fill = list(range(from_week, weeks + 1))
    remaining = max(0, target - len(locked))
    any_absence = any(absences.get(w) for w in weeks_to_fill)
    clean = config.kind == "TEAMS" and config.mode == "ROUND_ROBIN" and not locked and from_week == 1 and not any_absence
    circle_queue: list[list[Pairing]] = circle_rounds(participants, config.games_vs_each) if clean else []

    games: list[PlannedGame] = []
    round_idx = max(0, first_round)
    carry = 0
    unscheduled = 0
    max_slots = 0
    step = config.game_minutes + config.buffer_minutes
    p_set = set(participants)
    W = len(weeks_to_fill)

    for i, week in enumerate(weeks_to_fill):
        quota = remaining // W + (1 if i < remaining % W else 0) + carry
        absent = set(absences.get(week, []))
        available = [p for p in participants if p not in absent and p in p_set]
        week_games: list[_RoundGame] = []
        while quota > 0:
            if circle_queue:
                nxt = circle_queue[0]
                round_ = nxt[:quota]
                if len(round_) < len(nxt):
                    circle_queue[0] = nxt[quota:]
                else:
                    circle_queue.pop(0)
            elif config.kind == "SCRAMBLE":
                round_ = scramble_round(available, quota, t, round_idx)
            else:
                round_ = greedy_team_round(available, quota, t, round_idx)
            if not round_:
                break
            for p in round_:
                t.record(p)
            t.record_byes(available, round_)
            week_games.extend(_RoundGame(p, round_idx + 1) for p in round_)
            quota -= len(round_)
            round_idx += 1
        carry = quota
        if i == W - 1:
            unscheduled = quota

        fs = max(0, first_slot) if week == from_week else 0
        placed = assign_slots(week_games, len(config.courts), fs)
        for g, slot, ci in placed:
            start = config.start_minutes + slot * step
            games.append(
                PlannedGame(week, g.round, slot, config.courts[ci], ci, start, start + config.game_minutes, g.pairing.side_a, g.pairing.side_b)
            )
        slots_used = max(s for _, s, _ in placed) + 1 if placed else fs
        max_slots = max(max_slots, slots_used)

    if unscheduled > 0:
        warnings.append(f"{unscheduled} game{'' if unscheduled == 1 else 's'} could not be scheduled because not enough participants are available.")

    counts = [t.g(p) for p in participants]
    byes = [t.bye(p) for p in participants]
    gp_min, gp_max = (min(counts), max(counts)) if counts else (0, 0)
    avail = slots_available(config.start_minutes, config.end_minutes, config.game_minutes, config.buffer_minutes)
    finish = config.start_minutes + max_slots * step - config.buffer_minutes if max_slots > 0 else config.start_minutes
    fits = max_slots <= avail
    max_per_slot = n // (side_size * 2)
    capacity_per_week = avail * max(1, min(len(config.courts), max(1, max_per_slot)))

    if n >= min_players and gp_max - gp_min > 1:
        warnings.append(f"Games per {unit} range from {gp_min} to {gp_max} because of availability or the max-games setting.")
    elif n >= min_players and gp_max != gp_min:
        warnings.append(f"Not everyone can play the same number of games: some play {gp_min}, others {gp_max}.")

    if not fits and games:
        busiest_label = " on the busiest night" if weeks > 1 else ""
        warnings.append(
            f"Needs {max_slots} time slots{busiest_label} but only {avail} fit. The finish moves to {format_minutes(finish)}."
        )
        per_week: dict[int, int] = {}
        for g in games:
            per_week[g.week] = per_week.get(g.week, 0) + 1
        busiest = max(per_week.values())
        if avail > 0:
            courts_needed = ceil(busiest / avail)
            if len(config.courts) < courts_needed <= max_per_slot:
                suggestions.append(f"Use {courts_needed} courts instead of {len(config.courts)}.")
        shorter = floor((config.end_minutes - config.start_minutes + config.buffer_minutes) / max_slots) - config.buffer_minutes
        if 8 <= shorter < config.game_minutes:
            suggestions.append(f"Shorten games to {shorter} minutes.")
        capacity_total = capacity_per_week * W + len(locked)
        if 0 < capacity_total < target:
            suggestions.append(f"Set max games to {capacity_total} so everything fits.")
        suggestions.append(f"Or keep it and finish at {format_minutes(finish)}.")

    summary = ScheduleSummary(
        participants=n,
        calculated_games=calculated,
        target_games=target,
        new_games=len(games),
        locked_games=len(locked),
        games_min=gp_min,
        games_max=gp_max,
        games_avg=round(sum(counts) / len(counts), 1) if counts else 0.0,
        byes_min=min(byes) if byes else 0,
        byes_max=max(byes) if byes else 0,
        rounds=round_idx,
        slots_available=avail,
        slots_needed=max_slots,
        capacity_per_week=capacity_per_week,
        finish_minutes=finish,
        fits=fits,
        unscheduled=unscheduled,
    )
    return ScheduleResult(games, summary, warnings, suggestions)


def describe_tradeoff(before: ScheduleSummary, after: ScheduleSummary, end_minutes: int) -> Optional[str]:
    """Plain-language effect of a change, e.g. 'This adds 4 games and pushes the finish to 9:20pm.'"""
    parts: list[str] = []
    diff = after.target_games - before.target_games
    if diff > 0:
        parts.append(f"adds {diff} game{'' if diff == 1 else 's'}")
    elif diff < 0:
        parts.append(f"removes {-diff} game{'' if diff == -1 else 's'}")
    if after.finish_minutes != before.finish_minutes:
        verb = "pushes" if after.finish_minutes > end_minutes else "moves"
        parts.append(f"{verb} the finish to {format_minutes(after.finish_minutes)}")
    return f"This {' and '.join(parts)}." if parts else None


@dataclass(frozen=True)
class ConflictGame:
    id: str
    court_id: Optional[str]
    week: int
    start_minutes: int
    end_minutes: int
    participants: tuple[str, ...]


def find_conflicts(games: list[ConflictGame]) -> list[tuple[str, str, str]]:
    """Double-booked courts and players (used after manual edits). Returns (id_a, id_b, 'court'|'player')."""
    out: list[tuple[str, str, str]] = []
    for i, x in enumerate(games):
        for y in games[i + 1 :]:
            if x.week != y.week or not (x.start_minutes < y.end_minutes and y.start_minutes < x.end_minutes):
                continue
            if x.court_id and x.court_id == y.court_id:
                out.append((x.id, y.id, "court"))
            elif set(x.participants) & set(y.participants):
                out.append((x.id, y.id, "player"))
    return out
