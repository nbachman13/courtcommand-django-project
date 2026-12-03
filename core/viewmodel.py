"""Loads an event once into plain Python objects that every page and the standings/stats code read from."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Optional

from .bracket import round_name, total_rounds
from .colors import color_for
from .models import Event, Match
from .schedule_config import uses_teams
from .scheduler import format_minutes
from .validation import clean_settings


@dataclass
class TeamView:
    id: str
    name: str
    active: bool
    member_ids: list[str]
    member_names: list[str]


@dataclass
class PlayerView:
    id: str
    name: str
    initials: str
    gender: str
    skill: float
    email: str
    is_sub: bool
    active: bool
    team_id: Optional[str]


@dataclass
class DivisionView:
    id: str
    obj: Any
    level_id: str
    level_name: str
    name: str
    full_name: str
    type: str
    type_label: str
    settings: dict[str, Any]
    team_mode: bool
    code: Any
    color: dict[str, str]
    players: list[PlayerView] = field(default_factory=list)
    teams: list[TeamView] = field(default_factory=list)


@dataclass
class MatchView:
    id: str
    division_id: str
    session_id: str
    week: int
    date: date
    court_id: Optional[str]
    court_number: Optional[int]
    start_minutes: int
    end_minutes: int
    round: int
    status: str
    team_a_id: Optional[str]
    team_b_id: Optional[str]
    players_a: list[str]
    players_b: list[str]
    entities_a: list[str]
    entities_b: list[str]
    label_a: str
    label_b: str
    score_a: Optional[int]
    score_b: Optional[int]
    stage: str = "POOL"
    playoff_round: Optional[int] = None
    playoff_slot: Optional[int] = None
    seed_a: Optional[int] = None
    seed_b: Optional[int] = None
    stage_label: str = ""  # e.g. "Semifinal" for playoff games

    @property
    def is_playoff(self) -> bool:
        return self.stage == "PLAYOFF"

    @property
    def ready(self) -> bool:
        """Both sides are known (playoff games can be waiting on earlier results)."""
        return bool(self.players_a and self.players_b)

    @property
    def time(self) -> str:
        return format_minutes(self.start_minutes)

    @property
    def is_final(self) -> bool:
        return self.status == Match.FINAL and self.score_a is not None and self.score_b is not None

    @property
    def a_won(self) -> bool:
        return self.is_final and (self.score_a or 0) > (self.score_b or 0)

    @property
    def b_won(self) -> bool:
        return self.is_final and (self.score_b or 0) > (self.score_a or 0)


@dataclass
class EventView:
    event: Event
    courts: list[Any]
    sessions: list[Any]
    levels: list[tuple[Any, list[DivisionView]]]
    divisions: list[DivisionView]
    matches: list[MatchView]
    spectator_code: Any
    admins: list[Any]
    checked_in: dict[str, set[str]] = field(default_factory=dict)  # session id -> player ids who checked in

    def division(self, did: str) -> Optional[DivisionView]:
        return next((d for d in self.divisions if d.id == str(did)), None)


def initials(name: str) -> str:
    parts = name.split()
    return ((parts[0][0] if parts else "?") + (parts[-1][0] if len(parts) > 1 else "")).upper()


def _type_label(t: str) -> str:
    return {"MENS": "Men's", "WOMENS": "Women's", "MIXED": "Mixed", "SCRAMBLE": "Scramble"}.get(t, t)


def load_event_view(event_id: int) -> Optional[EventView]:
    e = Event.objects.filter(pk=event_id).first()
    if not e:
        return None
    courts = list(e.courts.all())
    sessions = list(e.sessions.prefetch_related("absences", "checkins"))
    levels = list(e.levels.all())
    codes = {c.division_id: c for c in e.access_codes.all()}
    divisions_qs = e.divisions.select_related("level").prefetch_related("players__teammember_set", "teams__teammember_set__player")

    divisions: list[DivisionView] = []
    player_name: dict[str, str] = {}
    for d in divisions_qs:
        s = clean_settings(d.settings)
        dv = DivisionView(
            id=str(d.id), obj=d, level_id=str(d.level_id), level_name=d.level.name, name=d.name, full_name=f"{d.level.name} {d.name}",
            type=d.type, type_label=_type_label(d.type), settings=s, team_mode=uses_teams(d.type, s), code=codes.get(d.id), color=color_for(s["color"]),
        )
        for p in d.players.all():
            tm = next(iter(p.teammember_set.all()), None)
            dv.players.append(PlayerView(str(p.id), p.name, initials(p.name), p.gender, p.skill, p.email, p.is_sub, p.active, str(tm.team_id) if tm else None))
            player_name[str(p.id)] = p.name
        for t in d.teams.all():
            ms = list(t.teammember_set.all())
            dv.teams.append(TeamView(str(t.id), t.name, t.active, [str(m.player_id) for m in ms], [m.player.name for m in ms]))
        divisions.append(dv)

    team_name = {t.id: t.name for d in divisions for t in d.teams}
    playoff_size = {d.id: d.settings.get("playoff_seeds") or [] for d in divisions}
    team_mode = {d.id: d.team_mode for d in divisions}
    court_num = {c.id: c.number for c in courts}
    session_by_id = {s.id: s for s in sessions}

    matches: list[MatchView] = []
    for m in Match.objects.filter(division__event=e).prefetch_related("slots", "scores"):
        did = str(m.division_id)
        pa = [str(sl.player_id) for sl in m.slots.all() if sl.side == "A"]
        pb = [str(sl.player_id) for sl in m.slots.all() if sl.side == "B"]
        tmode = team_mode.get(did, True)
        names = lambda ids: " & ".join(player_name.get(i, "?") for i in ids) or "TBD"  # noqa: E731
        ta, tb = (str(m.team_a_id) if m.team_a_id else None), (str(m.team_b_id) if m.team_b_id else None)
        score = next(iter(sorted(m.scores.all(), key=lambda s: s.game_number)), None)
        sess = session_by_id[m.session_id]
        matches.append(
            MatchView(
                id=str(m.id), division_id=did, session_id=str(m.session_id), week=sess.number, date=sess.date,
                court_id=str(m.court_id) if m.court_id else None, court_number=court_num.get(m.court_id), start_minutes=m.start_minutes,
                end_minutes=m.start_minutes + e.game_minutes, round=m.round, status=m.status, team_a_id=ta, team_b_id=tb,
                players_a=pa, players_b=pb,
                entities_a=([ta] if ta else []) if tmode else pa, entities_b=([tb] if tb else []) if tmode else pb,
                label_a=team_name.get(ta, "TBD") if tmode else names(pa), label_b=team_name.get(tb, "TBD") if tmode else names(pb),
                score_a=score.score_a if score else None, score_b=score.score_b if score else None,
                stage=m.stage, playoff_round=m.playoff_round, playoff_slot=m.playoff_slot, seed_a=m.seed_a, seed_b=m.seed_b,
                stage_label=round_name(m.playoff_round or 1, total_rounds(len(playoff_size.get(did, [])) or 2)) if m.stage == "PLAYOFF" else "",
            )
        )
    matches.sort(key=lambda m: (m.week, m.start_minutes, m.court_number or 0))

    return EventView(
        event=e, courts=courts, sessions=sessions,
        levels=[(lv, [d for d in divisions if d.level_id == str(lv.id)]) for lv in levels],
        divisions=divisions, matches=matches,
        spectator_code=next((c for c in codes.values() if c.type == "SPECTATOR"), None),
        admins=list(e.admins.select_related("user")),
        checked_in={str(s.id): {str(c.player_id) for c in s.checkins.all()} for s in sessions},
    )
