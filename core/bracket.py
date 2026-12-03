"""
Single-elimination playoff brackets. Pure Python, unit-tested in core/tests/test_bracket.py.

Seeds are 1-based (1 = best record). The bracket is padded to the next power of two;
the missing low seeds become byes, so the top seeds skip the first round.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


def bracket_size(n_teams: int) -> int:
    size = 2
    while size < n_teams:
        size *= 2
    return size


def seed_order(size: int) -> list[int]:
    """Standard seeding so 1 and 2 can only meet in the final: 8 -> [1, 8, 4, 5, 2, 7, 3, 6]."""
    order = [1, 2]
    while len(order) < size:
        n = len(order) * 2
        order = [x for s in order for x in (s, n + 1 - s)]
    return order


def total_rounds(n_teams: int) -> int:
    size, rounds = bracket_size(n_teams), 0
    while size > 1:
        size //= 2
        rounds += 1
    return rounds


def round_name(rnd: int, rounds: int) -> str:
    left = rounds - rnd
    return {0: "Final", 1: "Semifinal", 2: "Quarterfinal"}.get(left, f"Round of {2 ** (left + 1)}")


@dataclass(frozen=True)
class BracketGame:
    round: int  # 1 = first round
    slot: int  # 0-based within the round
    seed_a: Optional[int]  # None = not decided yet (or a bye in round 1)
    seed_b: Optional[int]

    @property
    def is_bye(self) -> bool:
        return self.round == 1 and (self.seed_a is None) != (self.seed_b is None)


def feeds_into(rnd: int, slot: int) -> tuple[int, int, str]:
    """Where the winner of (round, slot) goes: (next round, next slot, side 'A' or 'B')."""
    return rnd + 1, slot // 2, "A" if slot % 2 == 0 else "B"


def resolve(n_teams: int, winners: dict[tuple[int, int], int]) -> list[BracketGame]:
    """
    Every game in the bracket with the seeds currently known.
    `winners` maps (round, slot) -> winning seed for games that are finished.
    Byes advance automatically.
    """
    size = bracket_size(n_teams)
    order = seed_order(size)
    rounds = total_rounds(n_teams)
    games: list[BracketGame] = []
    current: list[tuple[Optional[int], Optional[int]]] = []
    for i in range(0, size, 2):
        a, b = order[i], order[i + 1]
        current.append((a if a <= n_teams else None, b if b <= n_teams else None))
    for rnd in range(1, rounds + 1):
        nxt: list[list[Optional[int]]] = [[None, None] for _ in range(len(current) // 2)]
        for slot, (a, b) in enumerate(current):
            games.append(BracketGame(rnd, slot, a, b))
            if rnd == 1 and (a is None) != (b is None):
                winner: Optional[int] = a if a is not None else b  # bye
            else:
                winner = winners.get((rnd, slot))
                if winner not in (a, b):
                    winner = None
            if nxt and winner is not None:
                nxt[slot // 2][slot % 2] = winner
        current = [(x[0], x[1]) for x in nxt]
    return games


def champion(n_teams: int, winners: dict[tuple[int, int], int]) -> Optional[int]:
    rounds = total_rounds(n_teams)
    final = next(g for g in resolve(n_teams, winners) if g.round == rounds)
    w = winners.get((final.round, final.slot))
    return w if w in (final.seed_a, final.seed_b) and None not in (final.seed_a, final.seed_b) else None
