"""Database-facing services: (re)generating schedules and creating events."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Callable, Literal

from django.db import transaction

from .codes import make_division_code, make_spectator_code
from .models import AccessCode, Court, Division, Event, EventAdmin, Level, Match, MatchPlayer, Player, Session, Team, TeamMember
from .pairing import Pairable, auto_pair, team_name_for
from .schedule_config import build_schedule_config, uses_teams
from .scheduler import LockedGame, ScheduleResult, generate_schedule
from .validation import PlayerInput, clean_settings

LEVEL_SKILL = {"beginner": 2.5, "intermediate": 3.5, "advanced": 4.5}


def skill_for_level(name: str) -> float:
    return LEVEL_SKILL.get(name.lower(), 3.0)


def unique_code(make: Callable[[], str]) -> str:
    for _ in range(50):
        code = make()
        if not AccessCode.objects.filter(code=code).exists():
            return code
    raise RuntimeError("Could not generate a unique code")


def regenerate_division(division_id: int, scope: Literal["ALL", "FUTURE"] = "FUTURE") -> ScheduleResult:
    """(Re)builds a division's schedule. Completed and in-progress matches are NEVER modified."""
    division = Division.objects.select_related("event").get(pk=division_id)
    event = division.event
    s = clean_settings(division.settings)
    team_mode = uses_teams(division.type, s)
    courts = list(event.courts.values_list("id", "number"))
    config = build_schedule_config(event, division.type, s, courts)

    teams = list(division.teams.prefetch_related("teammember_set"))
    if team_mode:
        participants = [str(t.id) for t in teams if t.active]
    else:
        participants = [str(p.id) for p in division.players.filter(active=True)]
    active = set(participants)

    matches = list(division.matches.filter(stage=Match.POOL).select_related("session").prefetch_related("slots"))

    def side_of(m: Match, side: str) -> tuple[str, ...]:
        if team_mode:
            tid = m.team_a_id if side == "A" else m.team_b_id
            return (str(tid),) if tid else ()
        return tuple(str(sl.player_id) for sl in m.slots.all() if sl.side == side)

    step = max(1, config.game_minutes + config.buffer_minutes)

    def slot_of(start: int) -> int:
        return max(0, round((start - config.start_minutes) / step))

    played = [m for m in matches if m.status != Match.SCHEDULED]
    weeks = config.weeks
    from_week, first_slot = 1, 0
    to_delete: set[int] = set()

    if not played:
        to_delete = {m.id for m in matches}  # nothing played: FUTURE behaves like ALL
    else:
        max_played_week = max(m.session.number for m in played)
        from_week = 1 if weeks == 1 else min(weeks, max_played_week + 1)
        played_in_from = [m for m in played if m.session.number == from_week]
        if played_in_from:
            first_slot = max(slot_of(m.start_minutes) for m in played_in_from) + 1
        for m in matches:
            if m.status != Match.SCHEDULED:
                continue
            if m.session.number >= from_week or any(p not in active for p in side_of(m, "A") + side_of(m, "B")):
                to_delete.add(m.id)
    del scope  # scope only matters when nothing is played, handled above

    kept = [m for m in matches if m.id not in to_delete]
    locked = [LockedGame(m.session.number, side_of(m, "A"), side_of(m, "B")) for m in kept]

    absences: dict[int, list[str]] = {}
    for sess in event.sessions.prefetch_related("absences"):
        ids = [str(a.team_id if team_mode else a.player_id) for a in sess.absences.all() if (a.team_id if team_mode else a.player_id)]
        ids = [i for i in ids if i in active]
        if ids:
            absences[sess.number] = ids

    result = generate_schedule(
        participants, config, locked=locked, from_week=from_week, first_slot=first_slot, absences=absences,
        first_round=max((m.round for m in kept), default=0),
    )

    session_by_week = {s.number: s.id for s in event.sessions.all()}
    members = {str(t.id): [tm.player_id for tm in t.teammember_set.all()] for t in teams}

    with transaction.atomic():
        Match.objects.filter(id__in=to_delete).delete()
        for g in result.games:
            sid = session_by_week.get(g.week)
            if not sid:
                continue
            m = Match.objects.create(
                division=division, session_id=sid, court_id=int(g.court_id), start_minutes=g.start_minutes, round=g.round,
                team_a_id=int(g.side_a[0]) if team_mode else None, team_b_id=int(g.side_b[0]) if team_mode else None,
            )
            pa = members.get(g.side_a[0], []) if team_mode else [int(x) for x in g.side_a]
            pb = members.get(g.side_b[0], []) if team_mode else [int(x) for x in g.side_b]
            MatchPlayer.objects.bulk_create([MatchPlayer(match=m, player_id=p, side="A") for p in pa] + [MatchPlayer(match=m, player_id=p, side="B") for p in pb])
    return result


def add_roster(division: Division, players: list[PlayerInput], pairing: str, default_skill: float) -> None:
    """Adds players (or placeholders when none were given) and builds teams."""
    s = clean_settings(division.settings)
    team_mode = uses_teams(division.type, s)
    if not players:
        n = s["expected_teams"]
        if team_mode:
            Team.objects.bulk_create([Team(division=division, name=f"Team {i + 1}") for i in range(n)])
        else:
            Player.objects.bulk_create([Player(event=division.event, division=division, name=f"Player {i + 1}", gender="X", skill=default_skill) for i in range(n)])
        return
    created = [
        Player.objects.create(event=division.event, division=division, name=p.name, gender=p.gender, email=p.email, skill=p.skill or default_skill)
        for p in players
    ]
    if team_mode and pairing in ("RANDOM", "BALANCED"):
        pairs, _ = auto_pair([Pairable(str(p.id), p.name, p.gender, p.skill) for p in created], pairing, division.type == "MIXED")  # type: ignore[arg-type]
        for a, b in pairs:
            t = Team.objects.create(division=division, name=team_name_for([a.name, b.name]))
            TeamMember.objects.bulk_create([TeamMember(team=t, player_id=int(a.id)), TeamMember(team=t, player_id=int(b.id))])


def create_division(event: Event, level: Level, name: str, division_type: str, settings: dict[str, Any], sort_order: int = 0) -> Division:
    s = clean_settings(settings)
    if division_type == "SCRAMBLE":
        s["format"] = "DOUBLES"
        s["schedule_mode"] = "TOTAL_GAMES"
    d = Division.objects.create(event=event, level=level, name=name, type=division_type, settings=s, sort_order=sort_order)
    AccessCode.objects.create(code=unique_code(lambda: make_division_code(level.name, division_type)), type=AccessCode.DIVISION, event=event, division=d)
    return d


def create_event(data: dict[str, Any], owner) -> Event:
    """`data` is the cleaned wizard payload (see views.wizard)."""
    weeks = data["weeks"] if data["format"] == Event.LEAGUE else 1
    start: date = data["start_date"]
    with transaction.atomic():
        event = Event.objects.create(
            name=data["name"], venue=data["venue"], court_count=data["court_count"], format=data["format"], start_date=start,
            start_time=data["start_time"], end_time=data["end_time"], game_minutes=data["game_minutes"], buffer_minutes=data["buffer_minutes"],
            weeks=weeks, day_of_week=start.weekday() if data["format"] == Event.LEAGUE else None,
            points_to_win=data["points_to_win"], win_by_2=data["win_by_2"], players_can_score=data["players_can_score"], published=data["publish"],
        )
        EventAdmin.objects.create(event=event, user=owner, email=owner.email.lower(), role=EventAdmin.OWNER)
        Court.objects.bulk_create([Court(event=event, number=i + 1, name=f"Court {i + 1}") for i in range(event.court_count)])
        Session.objects.bulk_create([Session(event=event, number=i + 1, date=start + timedelta(days=7 * i)) for i in range(weeks)])
        AccessCode.objects.create(code=unique_code(make_spectator_code), type=AccessCode.SPECTATOR, event=event)
        division_ids = []
        for li, lv in enumerate(data["levels"]):
            level = Level.objects.create(event=event, name=lv["name"], sort_order=li)
            for di, d in enumerate(lv["divisions"]):
                division = create_division(event, level, d["name"], d["type"], d["settings"], di)
                add_roster(division, d["players"], d["pairing"], skill_for_level(level.name))
                division_ids.append(division.id)
    for did in division_ids:
        regenerate_division(did, "ALL")
    return event
