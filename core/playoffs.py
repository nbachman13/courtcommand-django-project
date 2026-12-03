"""Playoffs: turn the top of the standings into a single-elimination bracket and keep it in sync as scores come in."""
from __future__ import annotations

from typing import Optional

from django.db import transaction

from .bracket import BracketGame, champion, feeds_into, resolve, round_name, total_rounds
from .models import Division, Match, MatchPlayer, Session, Team
from .schedule_config import build_schedule_config, uses_teams
from .validation import clean_settings


class PlayoffError(Exception):
    pass


def _seeds(division: Division) -> list[str]:
    return clean_settings(division.settings)["playoff_seeds"]


def _set_side(match: Match, side: str, entity: Optional[str], team_mode: bool) -> None:
    """Puts a team (or singles player) on one side of a playoff game, or clears it (TBD)."""
    MatchPlayer.objects.filter(match=match, side=side).delete()
    if team_mode:
        team = Team.objects.filter(pk=entity).prefetch_related("teammember_set").first() if entity else None
        setattr(match, "team_a" if side == "A" else "team_b", team)
        if team:
            MatchPlayer.objects.bulk_create([MatchPlayer(match=match, player_id=tm.player_id, side=side) for tm in team.teammember_set.all()])
    elif entity:
        MatchPlayer.objects.create(match=match, player_id=int(entity), side=side)


def create_playoffs(division_id: int, n_teams: int, session_id: int, start_minutes: int) -> int:
    """Seeds the top `n_teams` from the round-robin standings and schedules every playoff round."""
    from .stats import division_standings  # local import: stats imports the view model
    from .viewmodel import load_event_view

    division = Division.objects.select_related("event").get(pk=division_id)
    if division.type == "SCRAMBLE":
        raise PlayoffError("Scramble divisions don't have fixed teams, so there's no bracket to seed.")
    if division.matches.filter(stage=Match.PLAYOFF).exclude(status=Match.SCHEDULED).exists():
        raise PlayoffError("Playoff games have already started. Clear those scores before rebuilding the bracket.")
    session = Session.objects.filter(pk=session_id, event=division.event).first()
    if not session:
        raise PlayoffError("Pick a day for the playoffs.")

    ev = load_event_view(division.event_id)
    div = ev.division(str(division.id)) if ev else None
    rows = division_standings(div, ev.matches) if div else []
    seeds = [r.id for r in rows][: max(2, n_teams)]
    if len(seeds) < 2:
        raise PlayoffError("You need at least 2 teams for playoffs.")

    s = clean_settings(division.settings)
    team_mode = uses_teams(division.type, s)
    config = build_schedule_config(division.event, division.type, s, division.event.courts.values_list("id", "number"))
    courts = list(config.courts) or [None]
    step = config.game_minutes + config.buffer_minutes
    games = [g for g in resolve(len(seeds), {}) if not g.is_bye]

    with transaction.atomic():
        division.matches.filter(stage=Match.PLAYOFF).delete()
        slot_index = 0
        for rnd in range(1, total_rounds(len(seeds)) + 1):
            round_games = [g for g in games if g.round == rnd]
            for i, g in enumerate(round_games):
                if i and i % len(courts) == 0:
                    slot_index += 1
                m = Match.objects.create(
                    division=division, session=session, court_id=int(courts[i % len(courts)]) if courts[0] else None,
                    start_minutes=start_minutes + slot_index * step, round=rnd, stage=Match.PLAYOFF,
                    playoff_round=g.round, playoff_slot=g.slot, seed_a=g.seed_a, seed_b=g.seed_b,
                )
                _set_side(m, "A", seeds[g.seed_a - 1] if g.seed_a else None, team_mode)
                _set_side(m, "B", seeds[g.seed_b - 1] if g.seed_b else None, team_mode)
                m.save()
            slot_index += 1
        s["playoff_seeds"] = seeds
        division.settings = s
        division.save(update_fields=["settings"])
    return len(games)


def _winners(matches: list[Match]) -> dict[tuple[int, int], int]:
    out: dict[tuple[int, int], int] = {}
    for m in matches:
        sc = next(iter(m.scores.all()), None)
        if m.status == Match.FINAL and sc and m.seed_a and m.seed_b and sc.score_a != sc.score_b:
            out[(m.playoff_round, m.playoff_slot)] = m.seed_a if sc.score_a > sc.score_b else m.seed_b
    return out


def sync_bracket(division_id: int) -> None:
    """Moves winners into their next game. Games already played are never changed."""
    division = Division.objects.get(pk=division_id)
    seeds = _seeds(division)
    if not seeds:
        return
    team_mode = uses_teams(division.type, clean_settings(division.settings))
    matches = list(division.matches.filter(stage=Match.PLAYOFF).prefetch_related("scores"))
    want = {(g.round, g.slot): g for g in resolve(len(seeds), _winners(matches))}
    with transaction.atomic():
        for m in matches:
            if m.status == Match.FINAL:
                continue
            g = want.get((m.playoff_round, m.playoff_slot))
            if not g or (g.seed_a, g.seed_b) == (m.seed_a, m.seed_b):
                continue
            m.seed_a, m.seed_b = g.seed_a, g.seed_b
            _set_side(m, "A", seeds[g.seed_a - 1] if g.seed_a else None, team_mode)
            _set_side(m, "B", seeds[g.seed_b - 1] if g.seed_b else None, team_mode)
            m.save()


def next_game_started(match: Match) -> bool:
    """True if the game this match's winner feeds into has already started (so the result is locked)."""
    if match.stage != Match.PLAYOFF:
        return False
    rnd, slot, _ = feeds_into(match.playoff_round, match.playoff_slot)
    return Match.objects.filter(division_id=match.division_id, stage=Match.PLAYOFF, playoff_round=rnd, playoff_slot=slot).exclude(status=Match.SCHEDULED).exists()


def delete_playoffs(division_id: int) -> None:
    division = Division.objects.get(pk=division_id)
    if division.matches.filter(stage=Match.PLAYOFF).exclude(status=Match.SCHEDULED).exists():
        raise PlayoffError("Playoff games have already started, so the bracket can't be removed. Clear those scores first.")
    with transaction.atomic():
        division.matches.filter(stage=Match.PLAYOFF).delete()
        s = clean_settings(division.settings)
        s["playoff_seeds"] = []
        division.settings = s
        division.save(update_fields=["settings"])


def bracket_view(ev, div) -> Optional[dict]:
    """Everything the bracket template needs: rounds of games with names, seeds, scores and the champion."""
    seeds = div.settings.get("playoff_seeds") or []
    if not seeds:
        return None
    names = {t.id: t.name for t in div.teams} if div.team_mode else {p.id: p.name for p in div.players}
    played = {(m.playoff_round, m.playoff_slot): m for m in ev.matches if m.division_id == div.id and m.stage == "PLAYOFF"}
    winners = {k: (m.seed_a if (m.score_a or 0) > (m.score_b or 0) else m.seed_b) for k, m in played.items() if m.is_final and m.seed_a and m.seed_b}
    rounds_n = total_rounds(len(seeds))
    games: list[BracketGame] = resolve(len(seeds), winners)
    rounds = []
    for rnd in range(1, rounds_n + 1):
        items = []
        for g in [x for x in games if x.round == rnd]:
            m = played.get((g.round, g.slot))
            w = winners.get((g.round, g.slot))
            items.append({
                "match": m, "bye": g.is_bye,
                "a": {"seed": g.seed_a, "name": names.get(seeds[g.seed_a - 1], "?") if g.seed_a else "TBD", "score": m.score_a if m else None, "won": w is not None and w == g.seed_a},
                "b": {"seed": g.seed_b, "name": names.get(seeds[g.seed_b - 1], "?") if g.seed_b else "TBD", "score": m.score_b if m else None, "won": w is not None and w == g.seed_b},
            })
        rounds.append({"name": round_name(rnd, rounds_n), "games": items})
    champ = champion(len(seeds), winners)
    return {"rounds": rounds, "champion": names.get(seeds[champ - 1]) if champ else None, "teams": len(seeds)}
