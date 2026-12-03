"""Pages anyone can reach: home, join/play (players), watch (spectators), stat card, scoring, undo."""
from __future__ import annotations

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.boards import build_board
from core.codes import normalize_code
from core.models import AccessCode, CheckIn, Court, Match, Player, Score, Session
from core.playoffs import bracket_view, next_game_started, sync_bracket
from core.permissions import can_score, event_role
from core.scheduler import parse_time
from core.services import skill_for_level
from core.stats import current_week, fun_stats, player_card
from core.validation import validate_score
from core.viewmodel import load_event_view

from .common import back, set_undo, standings_context


def home(request: HttpRequest) -> HttpResponse:
    return render(request, "core/home.html")


@require_POST
def resolve_code(request: HttpRequest) -> HttpResponse:
    code = normalize_code(request.POST.get("code", ""))
    row = AccessCode.objects.filter(code=code, active=True).first() if code and len(code) <= 20 else None
    if not row:
        messages.error(request, "That code isn't active. Double-check it with your organizer.")
        return redirect("home")
    if row.type == AccessCode.SPECTATOR:
        return redirect("watch", code=row.code)
    return redirect("play", code=row.code)


def _active_code(code: str, kind: str) -> AccessCode:
    row = AccessCode.objects.select_related("event", "division__level").filter(code=normalize_code(code), type=kind, active=True).first()
    if not row:
        raise Http404("Code not found")
    return row


def play(request: HttpRequest, code: str) -> HttpResponse:
    row = _active_code(code, AccessCode.DIVISION)
    if not row.event.published and not event_role(request.user, row.event_id):
        return render(request, "core/not_live.html")
    ev = load_event_view(row.event_id)
    div = ev.division(str(row.division_id)) if ev else None
    if not ev or not div:
        raise Http404
    mine = set(map(str, request.session.get("player_ids", [])))
    me = next((p for p in div.players if p.id in mine), None)
    ctx = {"ev": ev, "div": div, "code": row.code}
    if not me:
        ctx["roster"] = [p for p in div.players if p.active and not p.name.startswith("Player ")]
        return render(request, "core/play_join.html", ctx)

    my_matches = [m for m in ev.matches if me.id in m.players_a or me.id in m.players_b]
    nxt = next((m for m in my_matches if m.status == Match.IN_PROGRESS), None) or next((m for m in my_matches if m.status == Match.SCHEDULED), None)
    names = {p.id: p.name for p in div.players}
    rows = []
    for m in my_matches:
        on_a = me.id in m.players_a
        mine_s, theirs = (m.score_a, m.score_b) if on_a else (m.score_b, m.score_a)
        rows.append({
            "m": m,
            "opponent": m.label_b if on_a else m.label_a,
            "partner": " & ".join(names.get(p, "") for p in (m.players_a if on_a else m.players_b) if p != me.id),
            "my": mine_s, "their": theirs, "won": m.is_final and (mine_s or 0) > (theirs or 0),
        })
    weeks: dict[int, list] = {}
    for r in rows:
        weeks.setdefault(r["m"].week, []).append(r)
    my_entity = (me.team_id or "") if div.team_mode else me.id
    checkin_session = next((s for s in ev.sessions if nxt and str(s.id) == nxt.session_id), None)
    team = next((t for t in div.teams if t.id == me.team_id), None)
    ctx.update({
        "checkin_session": checkin_session,
        "checked_in": bool(checkin_session and me.id in ev.checked_in.get(str(checkin_session.id), set())),
        "partner_checked_in": [p for p in (team.member_ids if team else []) if p != me.id and checkin_session and p in ev.checked_in.get(str(checkin_session.id), set())],
        "me": me, "team": team, "next": nxt, "next_row": next((r for r in rows if nxt and r["m"].id == nxt.id), None),
        "weeks": sorted(weeks.items()), "card": player_card(me.id, ev.matches), "tab": request.GET.get("tab", "schedule"),
        "tab_items": [("schedule", "Games", "calendar", "?tab=schedule"), ("standings", "Standings", "trophy", "?tab=standings"), ("stats", "Me", "user", "?tab=stats")],
        **standings_context(request, ev, locked_division=div.id, highlight=[my_entity]),
    })
    return render(request, "core/play.html", ctx)


@require_POST
def join(request: HttpRequest, code: str) -> HttpResponse:
    row = _active_code(code, AccessCode.DIVISION)
    division = row.division
    claim = request.POST.get("claim")
    if claim:
        player = Player.objects.filter(pk=claim, division=division).first()
        if not player:
            messages.error(request, "That player isn't in this division.")
            return redirect("play", code=row.code)
    else:
        name = request.POST.get("name", "").strip()[:80]
        gender = request.POST.get("gender", "X")
        gender = gender if gender in ("M", "F", "X") else "X"
        if not name:
            messages.error(request, "Please enter your name.")
            return redirect("play", code=row.code)
        if division.type == "MIXED" and gender == "X":
            messages.error(request, "Mixed divisions need gender so teams can be 1 man + 1 woman.")
            return redirect("play", code=row.code)
        email = request.POST.get("email", "").strip()[:120]
        player = Player.objects.create(event=row.event, division=division, name=name, gender=gender, email=email,
                                       phone=request.POST.get("phone", "").strip()[:30], skill=skill_for_level(division.level.name))
    others = Player.objects.filter(pk__in=request.session.get("player_ids", [])).exclude(division=division).values_list("id", flat=True)
    request.session["player_ids"] = [*others, player.id]
    messages.success(request, "You're in.")
    return redirect("play", code=row.code)


@require_POST
def checkin(request: HttpRequest, code: str) -> HttpResponse:
    """A player taps "I'm here" (or undoes it) for the day of their next game."""
    row = _active_code(code, AccessCode.DIVISION)
    mine = set(map(int, request.session.get("player_ids", [])))
    player = Player.objects.filter(division_id=row.division_id, pk__in=mine).first()
    session = Session.objects.filter(pk=request.POST.get("session"), event_id=row.event_id).first()
    if not player or not session:
        raise PermissionDenied
    if request.POST.get("undo"):
        CheckIn.objects.filter(session=session, player=player).delete()
        messages.success(request, "Check-in undone")
    else:
        CheckIn.objects.get_or_create(session=session, player=player)
        messages.success(request, "You're checked in. Have a great game!")
    return redirect("play", code=row.code)


@require_POST
def leave(request: HttpRequest, code: str) -> HttpResponse:
    row = _active_code(code, AccessCode.DIVISION)
    request.session["player_ids"] = list(Player.objects.filter(pk__in=request.session.get("player_ids", [])).exclude(division_id=row.division_id).values_list("id", flat=True))
    return redirect("play", code=row.code)


def watch(request: HttpRequest, code: str) -> HttpResponse:
    row = _active_code(code, AccessCode.SPECTATOR)
    if not row.event.published:
        return render(request, "core/not_live.html")
    ev = load_event_view(row.event_id)
    if not ev:
        raise Http404
    request.session["last_watch"] = row.code
    e = ev.event
    cw = min(e.weeks, current_week(ev))
    tonight = [m for m in ev.matches if m.week == cw]
    live = [m for m in tonight if m.status == Match.IN_PROGRESS]
    upcoming_times = sorted(m.start_minutes for m in tonight if m.status == Match.SCHEDULED)
    up_next = [m for m in tonight if m.status == Match.SCHEDULED and upcoming_times and m.start_minutes == upcoming_times[0]]
    try:
        week = int(request.GET.get("bweek") or cw)
    except ValueError:
        week = cw
    divs = {d.id: d for d in ev.divisions}
    week_matches = [m for m in ev.matches if m.week == week]
    ctx = {
        "ev": ev, "code": row.code, "tab": request.GET.get("tab", "live"),
        "tab_items": [("live", "Live", "radio", "?tab=live"), ("schedule", "Schedule", "calendar", "?tab=schedule"), ("standings", "Standings", "trophy", "?tab=standings"), ("streaks", "Streaks", "flame", "?tab=streaks")], "cw": cw, "session": next((s for s in ev.sessions if s.number == cw), None),
        "live": live, "up_next": up_next, "up_next_time": upcoming_times[0] if upcoming_times else None, "divs": divs,
        "bweek": week, "board": build_board(ev.courts, week_matches, parse_time(e.start_time), parse_time(e.end_time), e.game_minutes + e.buffer_minutes, divs),
        "all_stats": fun_stats(ev),
        **standings_context(request, ev),
    }
    return render(request, "core/watch.html", ctx)


def card(request: HttpRequest, player_id: int) -> HttpResponse:
    p = get_object_or_404(Player.objects.select_related("event", "division__level"), pk=player_id)
    if not p.event.published:
        raise Http404
    ev = load_event_view(p.event_id)
    return render(request, "core/card.html", {"p": p, "card": player_card(str(p.id), ev.matches if ev else []), "ev": ev})


@require_POST
def score(request: HttpRequest, match_id: int) -> HttpResponse:
    """2-tap scoring: the form posts winner=A|B and loser=<points>, or explicit score_a/score_b."""
    match = get_object_or_404(Match.objects.select_related("division__event").prefetch_related("slots"), pk=match_id)
    who = can_score(request, match)
    if not who:
        raise PermissionDenied("You can't enter scores for this match")
    e = match.division.event
    try:
        if request.POST.get("winner") in ("A", "B"):
            loser = int(request.POST["loser"])
            a, b = (e.points_to_win, loser) if request.POST["winner"] == "A" else (loser, e.points_to_win)
        else:
            a, b = int(request.POST["score_a"]), int(request.POST["score_b"])
    except (KeyError, ValueError):
        messages.error(request, "Enter both scores as numbers.")
        return back(request, "/")
    err = validate_score(a, b, e.points_to_win, e.win_by_2)
    if err:
        messages.error(request, err)
        return back(request, "/")
    prev = match.scores.filter(game_number=1).first()
    if match.stage == Match.PLAYOFF:
        if not (match.team_a_id or match.slots.filter(side="A").exists()) or not (match.team_b_id or match.slots.filter(side="B").exists()):
            messages.error(request, "Both sides of this playoff game aren't decided yet.")
            return back(request, "/")
        if prev and (prev.score_a > prev.score_b) != (a > b) and next_game_started(match):
            messages.error(request, "That would change who advanced, but their next playoff game has already started. Clear that game first.")
            return back(request, "/")
    with transaction.atomic():
        Score.objects.update_or_create(match=match, game_number=1, defaults={"score_a": a, "score_b": b, "entered_by": who})
        match.status = Match.FINAL
        match.save(update_fields=["status"])
    if match.stage == Match.PLAYOFF:
        sync_bracket(match.division_id)
    set_undo(request, {"kind": "score", "match": match.id, "prev": [prev.score_a, prev.score_b] if prev else None, "label": f"Saved {a}-{b}"})
    messages.success(request, f"Saved {a}-{b}" + (" · winner moves on" if match.stage == Match.PLAYOFF else ""))
    return back(request, "/")


@require_POST
def clear_score(request: HttpRequest, match_id: int) -> HttpResponse:
    match = get_object_or_404(Match.objects.select_related("division__event").prefetch_related("slots"), pk=match_id)
    if not can_score(request, match):
        raise PermissionDenied
    if next_game_started(match):
        messages.error(request, "The winner's next playoff game has already started. Clear that game first.")
        return back(request, "/")
    match.scores.all().delete()
    match.status = Match.SCHEDULED
    match.save(update_fields=["status"])
    if match.stage == Match.PLAYOFF:
        sync_bracket(match.division_id)
    messages.success(request, "Score cleared")
    return back(request, "/")


@require_POST
def undo(request: HttpRequest) -> HttpResponse:
    """Reverses the last undoable action (re-checking permissions)."""
    action = request.session.pop("undo", None)
    if not action:
        messages.info(request, "Nothing to undo.")
        return back(request, "/")
    kind = action.get("kind")
    if kind == "score":
        match = get_object_or_404(Match.objects.select_related("division__event").prefetch_related("slots"), pk=action["match"])
        if not can_score(request, match):
            raise PermissionDenied
        if next_game_started(match):
            messages.error(request, "Can't undo: the winner's next playoff game has already started.")
            return back(request, "/")
        if action.get("prev"):
            Score.objects.update_or_create(match=match, game_number=1, defaults={"score_a": action["prev"][0], "score_b": action["prev"][1]})
        else:
            match.scores.all().delete()
            match.status = Match.SCHEDULED
            match.save(update_fields=["status"])
        if match.stage == Match.PLAYOFF:
            sync_bracket(match.division_id)
    elif kind in ("move", "swap"):
        match = get_object_or_404(Match.objects.select_related("division"), pk=action["match"])
        if not event_role(request.user, match.division.event_id):
            raise PermissionDenied
        if kind == "move":
            court = Court.objects.filter(pk=action.get("court"), event_id=match.division.event_id).first() if action.get("court") else None
            Match.objects.filter(pk=match.pk).update(court=court, start_minutes=action["start"], session_id=action["session"])
        else:
            from .admin import swap_matches

            swap_matches(int(action["match"]), int(action["other"]))
    messages.success(request, "Undone")
    return back(request, "/")
