"""
Round-robin standings: rank_standings(). Pure Python, unit-tested in core/tests/test_ranking.py.

Tiebreakers, in order:
  1. Win/loss record: most wins. If entities have played different numbers of
     games, win % is used instead.
  2. Head-to-head among ONLY the tied entities (2-way: who won the meeting;
     3+-way: combined record vs the other tied entities). Applied only when every
     tied entity has played every other tied entity; otherwise skipped.
  3. Total points scored.
  4. Still tied -> shared rank ("T-3").
When a tiebreaker splits a group but leaves a smaller tie, that smaller group
starts again at step 2.

Point differential is reported but never used to rank.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Literal, Optional

Result = Literal["W", "L"]


@dataclass(frozen=True)
class RankGame:
    side_a: tuple[str, ...]  # team ids (fixed-partner divisions) or player ids (scramble/singles)
    side_b: tuple[str, ...]
    score_a: int
    score_b: int


@dataclass(frozen=True)
class Streak:
    kind: Optional[Result]
    count: int


@dataclass
class StandingRow:
    id: str
    rank: int
    rank_label: str
    tied: bool
    wins: int
    losses: int
    played: int
    win_pct: float
    points_for: int
    points_against: int
    point_diff: int
    streak: Streak
    hot: bool
    cold: bool
    tiebreak: Optional[str]  # plain-language reason for the position within a tie


RANKING_RULES: list[tuple[str, str]] = [
    ("1. Win/loss record", "Most wins ranks first. If people have played different numbers of games (byes, absences, subs), we rank by win % instead and show both."),
    ("2. Head-to-head", "Two tied? Whoever won their match against the other ranks higher. Three or more tied? We use the combined record among only the tied players. If that's still even (A beat B, B beat C, C beat A) or they haven't all played each other, go to step 3."),
    ("3. Total points scored", "Most total points scored across all games ranks higher."),
    ("4. Shared rank", "Still tied after all three? They share the rank, shown as T-3."),
    ("Point differential", "Shown for information only. It never changes the ranking."),
]


@dataclass
class _Acc:
    wins: int = 0
    losses: int = 0
    played: int = 0
    pf: int = 0
    pa: int = 0
    results: list[Result] = field(default_factory=list)


def _cmp_frac(a_num: int, a_den: int, b_num: int, b_den: int) -> int:
    """Compares a/b with c/d without floating point (0 games counts as 0%)."""
    n1, d1 = (0, 1) if a_den == 0 else (a_num, a_den)
    n2, d2 = (0, 1) if b_den == 0 else (b_num, b_den)
    return n1 * d2 - n2 * d1


def _partition(ids: list[str], cmp: Callable[[str, str], int]) -> list[list[str]]:
    """Orders ids best-first by `cmp` and groups equal ones together."""
    from functools import cmp_to_key

    ordered = sorted(ids, key=cmp_to_key(lambda a, b: cmp(b, a)))
    out: list[list[str]] = []
    for pid in ordered:
        if out and cmp(out[-1][0], pid) == 0:
            out[-1].append(pid)
        else:
            out.append([pid])
    return out


def current_streak(results: list[Result]) -> Streak:
    if not results:
        return Streak(None, 0)
    last = results[-1]
    count = 0
    for r in reversed(results):
        if r != last:
            break
        count += 1
    return Streak(last, count)


def rank_standings(entities: list[str], games: list[RankGame]) -> list[StandingRow]:
    """`games` must be in chronological order (used for streaks)."""
    ids = list(dict.fromkeys(entities))
    acc: dict[str, _Acc] = {pid: _Acc() for pid in ids}
    valid = [g for g in games if g.score_a != g.score_b]

    for g in valid:
        a_won = g.score_a > g.score_b
        for side, mine, theirs, won in ((g.side_a, g.score_a, g.score_b, a_won), (g.side_b, g.score_b, g.score_a, not a_won)):
            for pid in side:
                a = acc.get(pid)
                if a is None:
                    continue
                a.played += 1
                a.pf += mine
                a.pa += theirs
                if won:
                    a.wins += 1
                else:
                    a.losses += 1
                a.results.append("W" if won else "L")

    use_win_pct = len({acc[pid].played for pid in ids}) > 1

    def primary(a: str, b: str) -> int:
        if use_win_pct:
            return _cmp_frac(acc[a].wins, acc[a].played, acc[b].wins, acc[b].played)
        return acc[a].wins - acc[b].wins

    reasons: dict[str, str] = {}

    def opposed(g: RankGame, x: str, y: str) -> bool:
        return (x in g.side_a and y in g.side_b) or (x in g.side_b and y in g.side_a)

    def all_met(group: list[str]) -> bool:
        return all(any(opposed(g, group[i], group[j]) for g in valid) for i in range(len(group)) for j in range(i + 1, len(group)))

    def h2h(pid: str, group: list[str]) -> tuple[int, int]:
        w = l = 0
        others = set(group) - {pid}
        for g in valid:
            on_a, on_b = pid in g.side_a, pid in g.side_b
            if not (on_a or on_b):
                continue
            opp = g.side_b if on_a else g.side_a
            if not others.intersection(opp):
                continue
            won = g.score_a > g.score_b if on_a else g.score_b > g.score_a
            if won:
                w += 1
            else:
                l += 1
        return w, l

    def break_tie(group: list[str], context: str) -> list[list[str]]:
        if len(group) == 1:
            return [group]
        met = all_met(group)

        # Step 2: head-to-head among the tied group only
        if met:
            rec = {pid: h2h(pid, group) for pid in group}
            parts = _partition(group, lambda a, b: _cmp_frac(rec[a][0], sum(rec[a]), rec[b][0], sum(rec[b])))
            if len(parts) > 1:
                out: list[list[str]] = []
                for idx, part in enumerate(parts):
                    for pid in part:
                        w, l = rec[pid]
                        if len(group) == 2:
                            text = "Won head-to-head" if idx == 0 else "Lost head-to-head"
                        else:
                            text = f"Head-to-head vs the {len(group)} tied: {w}-{l}"
                        reasons[pid] = context + text
                    out.extend(break_tie(part, f"{context}Still tied on head-to-head → ") if len(part) > 1 else [part])
                return out

        # Step 3: total points scored
        parts = _partition(group, lambda a, b: acc[a].pf - acc[b].pf)
        note = ("Head-to-head even → " if len(group) > 2 else "Split head-to-head → ") if met else "Haven't all played each other → "
        if len(parts) > 1:
            out = []
            for idx, part in enumerate(parts):
                word = "more" if idx == 0 else "fewer" if idx == len(parts) - 1 else "next-most"
                for pid in part:
                    reasons[pid] = f"{context}{note}{word} total points ({acc[pid].pf})"
                out.extend(break_tie(part, f"{context}Same points → ") if len(part) > 1 else [part])
            return out

        # Step 4: shared rank
        for pid in group:
            reasons[pid] = f"{context}Tied on every tiebreaker — shared rank"
        return [group]

    primary_groups = _partition(ids, primary)
    tied_primary = {pid for grp in primary_groups if len(grp) > 1 for pid in grp}
    ordered: list[list[str]] = []
    for grp in primary_groups:
        ordered.extend(break_tie(grp, ""))

    rows: list[StandingRow] = []
    position = 1
    for bucket in ordered:
        for pid in bucket:
            a = acc[pid]
            s = current_streak(a.results)
            rows.append(
                StandingRow(
                    id=pid,
                    rank=position,
                    rank_label=f"T-{position}" if len(bucket) > 1 else str(position),
                    tied=len(bucket) > 1,
                    wins=a.wins,
                    losses=a.losses,
                    played=a.played,
                    win_pct=a.wins / a.played if a.played else 0.0,
                    points_for=a.pf,
                    points_against=a.pa,
                    point_diff=a.pf - a.pa,
                    streak=s,
                    hot=s.kind == "W" and s.count >= 3,
                    cold=s.kind == "L" and s.count >= 3,
                    tiebreak=reasons.get(pid) if pid in tied_primary else None,
                )
            )
        position += len(bucket)
    return rows


def format_win_pct(p: float) -> str:
    return f"{p:.3f}".lstrip("0") if p < 1 else "1.000"
