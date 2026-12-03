"""Division settings, bulk roster parsing and score rules."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

DIVISION_TYPE_LABEL = {"MENS": "Men's", "WOMENS": "Women's", "MIXED": "Mixed", "SCRAMBLE": "Scramble"}

DEFAULT_SETTINGS: dict[str, Any] = {
    "format": "DOUBLES",  # DOUBLES | SINGLES
    "schedule_mode": "ROUND_ROBIN",  # ROUND_ROBIN | TOTAL_GAMES
    "games_vs_each": 1,
    "games_per_team": 4,
    "max_games": None,
    "court_numbers": [],  # empty = every event court
    "start_time": None,  # division time block (None = event times)
    "end_time": None,
    "expected_teams": 8,
    "color": "emerald",
    "playoff_seeds": [],  # entity ids in seed order, set when playoffs are created
}


def _int(v: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def clean_settings(raw: Optional[dict[str, Any]]) -> dict[str, Any]:
    """Validates/normalises a division settings dict, filling in defaults."""
    raw = raw or {}
    s = {**DEFAULT_SETTINGS}
    s["format"] = "SINGLES" if raw.get("format") == "SINGLES" else "DOUBLES"
    s["schedule_mode"] = "TOTAL_GAMES" if raw.get("schedule_mode") == "TOTAL_GAMES" else "ROUND_ROBIN"
    s["games_vs_each"] = _int(raw.get("games_vs_each"), 1, 1, 10)
    s["games_per_team"] = _int(raw.get("games_per_team"), 4, 1, 200)
    mg = raw.get("max_games")
    s["max_games"] = None if mg in (None, "") else _int(mg, 0, 0, 2000)
    s["court_numbers"] = sorted({_int(c, 1, 1, 64) for c in (raw.get("court_numbers") or [])})
    for k in ("start_time", "end_time"):
        v = raw.get(k)
        s[k] = v if isinstance(v, str) and HHMM.match(v) else None
    s["expected_teams"] = _int(raw.get("expected_teams"), 8, 0, 64)
    s["color"] = str(raw.get("color") or "emerald")[:20]
    s["playoff_seeds"] = [str(x) for x in (raw.get("playoff_seeds") or [])][:64]
    return s


@dataclass
class PlayerInput:
    name: str
    gender: str = "X"
    email: str = ""
    skill: Optional[float] = None


def parse_bulk_players(text: str) -> tuple[list[PlayerInput], list[str]]:
    """One player per line: 'Name, gender, email, skill'. Only the name is required."""
    players: list[PlayerInput] = []
    errors: list[str] = []
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    for i, line in enumerate(lines, start=1):
        parts = [p.strip() for p in line.split(",")]
        name = parts[0][:80]
        if not name:
            errors.append(f"Line {i}: name is required")
            continue
        g = (parts[1] if len(parts) > 1 else "").lower()
        gender = "M" if g.startswith("m") else "F" if g.startswith(("f", "w")) else "X"
        email = parts[2] if len(parts) > 2 else ""
        if email:
            try:
                validate_email(email)
            except ValidationError:
                errors.append(f"Line {i}: '{email}' isn't a valid email")
                continue
        skill = None
        if len(parts) > 3 and parts[3]:
            try:
                skill = max(1.0, min(8.0, float(parts[3])))
            except ValueError:
                errors.append(f"Line {i}: skill should be a number like 3.5")
                continue
        players.append(PlayerInput(name, gender, email, skill))
    return players, errors


def validate_score(a: int, b: int, points_to_win: int, win_by_2: bool) -> Optional[str]:
    if a < 0 or b < 0:
        return "Scores must be whole numbers."
    if a == b:
        return "A game can't end in a tie."
    hi, lo = max(a, b), min(a, b)
    if hi < points_to_win:
        return f"The winner needs at least {points_to_win} points."
    if win_by_2:
        if hi - lo < 2:
            return "Games are win-by-2."
        if hi > points_to_win and hi - lo != 2:
            return f"Past {points_to_win}, the game ends as soon as someone leads by 2."
    elif hi != points_to_win:
        return f"Games end at {points_to_win}."
    return None
