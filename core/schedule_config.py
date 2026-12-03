"""Turns stored event + division settings into scheduler input (shared by saving and previewing)."""
from __future__ import annotations

from typing import Any, Iterable, Protocol

from .scheduler import ScheduleConfig, parse_time


class EventTiming(Protocol):
    start_time: str
    end_time: str
    game_minutes: int
    buffer_minutes: int
    weeks: int
    format: str


def build_schedule_config(event: EventTiming, division_type: str, s: dict[str, Any], courts: Iterable[tuple[str, int]]) -> ScheduleConfig:
    """`courts` is (id, number) pairs. An empty court list in settings means every event court."""
    courts = list(courts)
    chosen = [c for c in courts if c[1] in s["court_numbers"]] if s["court_numbers"] else courts
    return ScheduleConfig(
        kind="SCRAMBLE" if division_type == "SCRAMBLE" else "TEAMS",
        mode="TOTAL_GAMES" if division_type == "SCRAMBLE" else s["schedule_mode"],
        games_vs_each=s["games_vs_each"],
        games_per_participant=s["games_per_team"],
        max_games=s["max_games"],
        courts=tuple(str(c[0]) for c in sorted(chosen, key=lambda c: c[1])),
        weeks=event.weeks if event.format == "LEAGUE" else 1,
        start_minutes=parse_time(s["start_time"] or event.start_time),
        end_minutes=parse_time(s["end_time"] or event.end_time),
        game_minutes=event.game_minutes,
        buffer_minutes=event.buffer_minutes,
    )


def uses_teams(division_type: str, s: dict[str, Any]) -> bool:
    """Doubles (non-scramble) divisions schedule teams; singles and scramble schedule players."""
    return division_type != "SCRAMBLE" and s["format"] == "DOUBLES"
