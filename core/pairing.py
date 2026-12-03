"""Pure helpers for building doubles teams."""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Literal, Optional, Sequence

PairMethod = Literal["RANDOM", "BALANCED"]


@dataclass(frozen=True)
class Pairable:
    id: str
    name: str
    gender: str
    skill: float


def auto_pair(players: Sequence[Pairable], method: PairMethod, mixed: bool, seed: Optional[int] = None) -> tuple[list[tuple[Pairable, Pairable]], list[Pairable]]:
    """Balanced: strongest with weakest so team averages are close. Mixed: always 1 M + 1 F."""
    rng = random.Random(seed)

    def order(lst: list[Pairable]) -> list[Pairable]:
        if method == "RANDOM":
            lst = list(lst)
            rng.shuffle(lst)
            return lst
        return sorted(lst, key=lambda p: -p.skill)

    if mixed:
        men = order([p for p in players if p.gender == "M"])
        women = order([p for p in players if p.gender == "F"])
        n = min(len(men), len(women))
        pairs = [(men[i], women[n - 1 - i] if method == "BALANCED" else women[i]) for i in range(n)]
        leftover = men[n:] + women[n:] + [p for p in players if p.gender not in ("M", "F")]
        return pairs, leftover

    lst = order(list(players))
    if method == "BALANCED":
        pairs = []
        i, j = 0, len(lst) - 1
        while i < j:
            pairs.append((lst[i], lst[j]))
            i, j = i + 1, j - 1
        return pairs, [lst[i]] if i == j else []
    pairs = [(lst[k], lst[k + 1]) for k in range(0, len(lst) - 1, 2)]
    return pairs, [lst[-1]] if len(lst) % 2 else []


def validate_mixed_team(genders: Sequence[str]) -> Optional[str]:
    if len(genders) != 2:
        return "Mixed teams need exactly 2 players."
    return None if sorted(genders) == ["F", "M"] else "Mixed teams must be 1 man + 1 woman."


def team_name_for(names: Sequence[str]) -> str:
    return " / ".join(n.split()[-1] if n.split() else n for n in names)
