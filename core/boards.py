"""Builds the courts × time grid used by the schedule, preview and spectator boards."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Optional


@dataclass
class BoardCell:
    court_id: str
    start_minutes: int
    matches: list[Any]

    @property
    def conflict(self) -> bool:
        return len(self.matches) > 1


@dataclass
class BoardRow:
    start_minutes: int
    cells: list[BoardCell]


def board_rows(start: int, end: int, step: int, matches: list[Any]) -> list[int]:
    times = set()
    t = start
    while step > 0 and t + step <= end:
        times.add(t)
        t += step
    times.update(m.start_minutes for m in matches)
    ordered = sorted(times)
    if matches:
        lo, hi = min(m.start_minutes for m in matches), max(m.start_minutes for m in matches)
        ordered = [x for x in ordered if lo <= x <= hi]
    return ordered


def build_board(courts: Iterable[Any], matches: list[Any], start: int, end: int, step: int, divisions: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """`courts` need .id and .number; matches need .court_id and .start_minutes (MatchView or similar)."""
    courts = list(courts)
    by_cell: dict[tuple[str, int], list[Any]] = {}
    for m in matches:
        by_cell.setdefault((str(m.court_id), m.start_minutes), []).append(m)
    rows = [
        BoardRow(t, [BoardCell(str(c.id), t, by_cell.get((str(c.id), t), [])) for c in courts])
        for t in board_rows(start, end, step, matches)
    ]
    return {"courts": courts, "rows": rows, "divisions": divisions or {}}
