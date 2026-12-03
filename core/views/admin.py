"""Admin & co-admin pages and actions. Every action is permission-checked on the server."""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.views.decorators.http import require_POST

from core.boards import build_board
from core.codes import make_division_code, make_spectator_code
from core.colors import COLOR_KEYS, color_for
from core.models import AccessCode, Absence, Court, Division, Event, EventAdmin, Level, Match, MatchPlayer, Player, Session, Team, TeamMember
from core.pairing import Pairable, auto_pair, team_name_for, validate_mixed_team
from core.permissions import ev, ev_of, event_admin_required, event_role
from core.schedule_config import build_schedule_config, uses_teams
from core.scheduler import ConflictGame, describe_tradeoff, find_conflicts, format_minutes, generate_schedule, parse_time
from core.services import create_division, create_event, regenerate_division, skill_for_level, unique_code
from core.stats import current_week
from core.validation import DIVISION_TYPE_LABEL, HHMM, clean_settings, parse_bulk_players
from core.viewmodel import load_event_view

from .common import event_url, set_undo, standings_context

User = get_user_model()

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


def admin_login(request: HttpRequest) -> HttpResponse:
    if request.user.is_authenticated:
        return redirect("dashboard")
    mode = request.GET.get("mode", "login")
    if request.method == "POST":
        mode = request.POST.get("mode", "login")
        email = request.POST.get("email", "").strip().lower()
        password = request.POST.get("password", "")
        if mode == "register":
            name = request.POST.get("name", "").strip()
            try:
                validate_email(email)
            except ValidationError:
                messages.error(request, "Enter a valid email.")
                return render(request, "core/login.html", {"mode": mode, "email": email, "name": name})
            if len(password) < 8:
                messages.error(request, "Use at least 8 characters for your password.")
            elif len(name) < 2:
                messages.error(request, "Please enter your name.")
            elif User.objects.filter(Q(username=email) | Q(email=email)).exists():
                messages.error(request, "An account with that email already exists.")
            else:
                first, _, last = name.partition(" ")
                user = User.objects.create_user(username=email, email=email, password=password, first_name=first, last_name=last)
                EventAdmin.objects.filter(email__iexact=email, user__isnull=True).update(user=user)
                login(request, user)
                messages.success(request, "Welcome to CourtCommand!")
                return redirect("dashboard")
            return render(request, "core/login.html", {"mode": mode, "email": email, "name": name})
        user = authenticate(request, username=email, password=password)
        if user is None:
            messages.error(request, "Email or password is incorrect.")
            return render(request, "core/login.html", {"mode": "login", "email": email})
        login(request, user)
        EventAdmin.objects.filter(email__iexact=email, user__isnull=True).update(user=user)  # link pending co-admin invites
        nxt = request.GET.get("next", "")
        return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else "dashboard")
    return render(request, "core/login.html", {"mode": mode})


@require_POST
def admin_logout(request: HttpRequest) -> HttpResponse:
    logout(request)
    return redirect("home")


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


@login_required
def dashboard(request: HttpRequest) -> HttpResponse:
    roles = EventAdmin.objects.filter(Q(user=request.user) | Q(email__iexact=request.user.email))
    events = (
        Event.objects.filter(admins__in=roles).distinct()
        .annotate(n_div=Count("divisions", distinct=True), n_players=Count("players", distinct=True), n_matches=Count("divisions__matches", distinct=True))
    )
    role_by_event = {r.event_id: r.role for r in roles}
    return render(request, "core/dashboard.html", {"events": [(e, role_by_event.get(e.id)) for e in events]})


# ---------------------------------------------------------------------------
# Wizard
# ---------------------------------------------------------------------------


def _int(v: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def clean_wizard(raw: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Validates the wizard's JSON payload. Returns (data, errors)."""
    errors: list[str] = []
    name = str(raw.get("name", "")).strip()[:120]
    if len(name) < 2:
        errors.append("Give the event a name.")
    fmt = "LEAGUE" if raw.get("format") == "LEAGUE" else "TOURNAMENT"
    try:
        start_date = date.fromisoformat(str(raw.get("start_date")))
    except ValueError:
        start_date = date.today()
        errors.append("Pick a valid date.")
    st, et = str(raw.get("start_time", "")), str(raw.get("end_time", ""))
    if not HHMM.match(st) or not HHMM.match(et):
        errors.append("Start and end times are required.")
    elif parse_time(et) <= parse_time(st):
        errors.append("End time must be after start time.")
    ptw = _int(raw.get("points_to_win"), 11, 11, 21)
    data: dict[str, Any] = {
        "name": name, "venue": str(raw.get("venue") or "Waco Regional Tennis Center")[:120], "format": fmt, "start_date": start_date,
        "start_time": st, "end_time": et, "court_count": _int(raw.get("court_count"), 8, 1, 64),
        "game_minutes": _int(raw.get("game_minutes"), 30, 5, 180), "buffer_minutes": _int(raw.get("buffer_minutes"), 0, 0, 60),
        "weeks": _int(raw.get("weeks"), 6, 1, 52) if fmt == "LEAGUE" else 1,
        "points_to_win": ptw if ptw in (11, 15, 21) else 11, "win_by_2": bool(raw.get("win_by_2", True)),
        "players_can_score": bool(raw.get("players_can_score")), "publish": bool(raw.get("publish", True)), "levels": [],
    }
    for lv in raw.get("levels") or []:
        if not lv.get("enabled", True):
            continue
        lname = str(lv.get("name", "")).strip()[:40] or "Level"
        divs = []
        for d in lv.get("divisions") or []:
            dtype = d.get("type") if d.get("type") in DIVISION_TYPE_LABEL else "MIXED"
            players, perrs = parse_bulk_players(str(d.get("players_text", "")))
            errors.extend(f"{lname} {d.get('name', '')}: {e}" for e in perrs)
            divs.append({
                "name": str(d.get("name") or DIVISION_TYPE_LABEL[dtype]).strip()[:60], "type": dtype,
                "settings": clean_settings(d.get("settings")), "players": players,
                "pairing": d.get("pairing") if d.get("pairing") in ("RANDOM", "BALANCED", "NONE") else "BALANCED",
            })
        data["levels"].append({"name": lname, "divisions": divs})
    if not data["levels"] or not any(lv["divisions"] for lv in data["levels"]):
        errors.append("Add at least one division.")
    return data, errors


class _Timing:
    def __init__(self, d: dict[str, Any]):
        self.start_time, self.end_time = d["start_time"] or "18:00", d["end_time"] or "21:00"
        self.game_minutes, self.buffer_minutes = d["game_minutes"], d["buffer_minutes"]
        self.weeks, self.format = d["weeks"], d["format"]


class _FakeCourt:
    def __init__(self, n: int):
        self.id, self.number = f"c{n}", n


def _participant_count(dtype: str, s: dict[str, Any], players: list) -> int:
    if not players:
        return s["expected_teams"]
    if not uses_teams(dtype, s):
        return len(players)
    if dtype == "MIXED":
        return min(sum(p.gender == "M" for p in players), sum(p.gender == "F" for p in players))
    return len(players) // 2


@login_required
def wizard(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        try:
            raw = json.loads(request.POST.get("payload", "{}"))
        except json.JSONDecodeError:
            raw = {}
        data, errors = clean_wizard(raw)
        if errors:
            for e in errors[:3]:
                messages.error(request, e)
            return render(request, "core/wizard.html", {"initial": json.dumps(raw).replace("</", "<\\/"), "today": date.today().isoformat(), "colors": json.dumps(COLOR_KEYS)})
        event = create_event(data, request.user)
        messages.success(request, "Event published." if data["publish"] else "Draft saved")
        return redirect("event_admin", event_id=event.id)
    return render(request, "core/wizard.html", {"initial": "null", "today": date.today().isoformat(), "colors": json.dumps(COLOR_KEYS)})


@login_required
@require_POST
def wizard_preview(request: HttpRequest) -> HttpResponse:
    """Live preview: runs the real scheduler on the wizard's current inputs (placeholder teams)."""
    try:
        raw = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        raw = {}
    data, _ = clean_wizard({**raw, "name": raw.get("name") or "Preview"})
    timing = _Timing(data)
    courts = [_FakeCourt(i + 1) for i in range(data["court_count"])]
    previews, board_matches, divs = [], [], {}
    want = raw.get("only")  # one division key -> just its summary line
    for lv_raw, lv in zip([x for x in raw.get("levels") or [] if x.get("enabled", True)], data["levels"]):
        for d_raw, d in zip(lv_raw.get("divisions") or [], lv["divisions"]):
            key = str(d_raw.get("key"))
            s = d["settings"]
            n = _participant_count(d["type"], s, d["players"])
            config = build_schedule_config(timing, d["type"], s, [(c.id, c.number) for c in courts])
            res = generate_schedule([f"{key}-{i + 1}" for i in range(n)], config)
            tradeoff = None
            if s["max_games"] is not None:
                base = generate_schedule([f"{key}-{i + 1}" for i in range(n)], build_schedule_config(timing, d["type"], {**s, "max_games": None}, [(c.id, c.number) for c in courts]))
                tradeoff = describe_tradeoff(base.summary, res.summary, config.end_minutes)
            title = f"{lv['name']} {d['name']}"
            previews.append({"key": key, "title": title, "res": res, "tradeoff": tradeoff, "color": color_for(s["color"]), "unit": "team" if uses_teams(d["type"], s) else "player"})
            divs[key] = {"full_name": title, "color": color_for(s["color"])}
            word = "Team" if uses_teams(d["type"], s) else "P"
            for i, g in enumerate(x for x in res.games if x.week == 1):
                board_matches.append(_PreviewMatch(f"{key}#{i}", key, g, " & ".join(f"{word} {x.split('-')[-1]}" for x in g.side_a), " & ".join(f"{word} {x.split('-')[-1]}" for x in g.side_b)))
    del want
    conflicts = [c for c in find_conflicts([ConflictGame(m.id, m.court_id, 1, m.start_minutes, m.end_minutes, ()) for m in board_matches]) if c[2] == "court"]
    board = build_board(courts, board_matches, parse_time(timing.start_time), parse_time(timing.end_time), timing.game_minutes + timing.buffer_minutes, divs)
    # JSON: one summary line per division (shown under each division editor) + the full preview step.
    return JsonResponse({
        "divisions": {p["key"]: {"html": render_to_string("core/partials/wizard_division_summary.html", {"p": p}), "calculated": p["res"].summary.calculated_games} for p in previews},
        "full": render_to_string("core/partials/wizard_preview.html", {"previews": previews, "board": board, "conflicts": conflicts, "data": data, "total": sum(p["res"].summary.new_games for p in previews)}, request=request),
        "total": sum(p["res"].summary.new_games for p in previews),
    })


class _PreviewMatch:
    """Looks enough like a MatchView for the court board."""

    status = "SCHEDULED"
    score_a = score_b = None
    is_final = a_won = b_won = False
    players_a: list = []
    players_b: list = []

    def __init__(self, id_, division_id, g, label_a, label_b):
        self.id, self.division_id = id_, division_id
        self.court_id, self.court_number = g.court_id, int(g.court_id[1:])
        self.start_minutes, self.end_minutes = g.start_minutes, g.end_minutes
        self.label_a, self.label_b = label_a, label_b

    @property
    def time(self):
        return format_minutes(self.start_minutes)


# ---------------------------------------------------------------------------
# Event page (tabs)
# ---------------------------------------------------------------------------

TABS = [("divisions", "Divisions"), ("players", "Players"), ("schedule", "Schedule"), ("scores", "Scores"), ("standings", "Standings"), ("admins", "Co-Admins"), ("codes", "Access Codes")]


@event_admin_required(ev)
def event_admin(request: HttpRequest, event_id: int) -> HttpResponse:
    evv = load_event_view(event_id)
    if not evv:
        raise PermissionDenied
    e = evv.event
    tab = request.GET.get("tab", "schedule")
    if tab not in dict(TABS):
        tab = "schedule"
    cw = min(e.weeks, current_week(evv))
    try:
        week = int(request.GET.get("week") or cw)
    except ValueError:
        week = cw
    div_filter = request.GET.get("division", "ALL" if tab in ("schedule", "scores") else (evv.divisions[0].id if evv.divisions else ""))
    ctx: dict[str, Any] = {"ev": evv, "e": e, "tab": tab, "tabs": TABS, "role": request.event_role, "week": week, "div_filter": div_filter,
                           "types": DIVISION_TYPE_LABEL.items(), "colors": COLOR_KEYS, "next_url": request.get_full_path(),
                           "tab_label": dict(TABS)[tab],
                           "tab_items": [("schedule", "Schedule", "calendar", "?tab=schedule"), ("scores", "Scores", "edit", "?tab=scores"),
                                         ("standings", "Standings", "trophy", "?tab=standings"), ("players", "Players", "users", "?tab=players"), ("more", "More", "more", "#more")],
                           "tab_active": tab if tab in ("schedule", "scores", "standings", "players") else "more"}
    divs = {d.id: d for d in evv.divisions}

    if tab == "schedule":
        wm = [m for m in evv.matches if m.week == week and (div_filter == "ALL" or m.division_id == div_filter)]
        ctx["board"] = build_board(evv.courts, wm, parse_time(e.start_time), parse_time(e.end_time), e.game_minutes + e.buffer_minutes, divs)
        all_week = [m for m in evv.matches if m.week == week]
        conflicts = find_conflicts([ConflictGame(m.id, m.court_id, m.week, m.start_minutes, m.end_minutes, tuple(m.players_a + m.players_b)) for m in all_week])
        ctx["conflicts"] = conflicts
        ctx["conflict_ids"] = {c[0] for c in conflicts} | {c[1] for c in conflicts}
        step = e.game_minutes + e.buffer_minutes
        rows = [r.start_minutes for r in ctx["board"]["rows"]]
        last = rows[-1] if rows else parse_time(e.start_time)
        ctx["time_options"] = sorted(set(rows + [last + step * (i + 1) for i in range(12)] + [parse_time(e.start_time) + step * i for i in range(max(1, (parse_time(e.end_time) - parse_time(e.start_time)) // max(1, step)))]))
    elif tab == "scores":
        show = request.GET.get("show", "open")
        lst = [m for m in evv.matches if m.week == week and (div_filter == "ALL" or m.division_id == div_filter) and (show == "all" or m.status != Match.FINAL)]
        groups: dict[int, list] = {}
        for m in lst:
            groups.setdefault(m.start_minutes, []).append(m)
        ctx.update({"show": show, "groups": sorted(groups.items()), "done": sum(1 for m in evv.matches if m.week == week and m.status == Match.FINAL and (div_filter == "ALL" or m.division_id == div_filter)),
                    "total": sum(1 for m in evv.matches if m.week == week and (div_filter == "ALL" or m.division_id == div_filter)), "divs": divs})
        # Game-day check-in: who is expected tonight (anyone with a game this week) and who has arrived.
        sess = next((s for s in evv.sessions if s.number == week), None)
        here = evv.checked_in.get(str(sess.id), set()) if sess else set()
        week_matches = [m for m in evv.matches if m.week == week and (div_filter == "ALL" or m.division_id == div_filter)]
        expected = {p for m in week_matches for p in m.players_a + m.players_b}
        roster = []
        for d in evv.divisions:
            if div_filter != "ALL" and d.id != div_filter:
                continue
            people = [{"p": p, "here": p.id in here} for p in d.players if p.id in expected]
            if people:
                roster.append({"d": d, "people": people, "here": sum(x["here"] for x in people)})
        ctx.update({
            "ci_session": sess, "ci_here": len(expected & here), "ci_expected": len(expected), "ci_roster": roster,
            "ci_counts": {m.id: f"{sum(p in here for p in m.players_a + m.players_b)}/{len(m.players_a + m.players_b)}" for m in week_matches},
        })
    elif tab == "divisions":
        ctx["division_cards"] = [_division_card(evv, d, d.settings) for d in evv.divisions]
    elif tab == "players":
        d = divs.get(div_filter) or (evv.divisions[0] if evv.divisions else None)
        ctx["pdiv"] = d
        if d:
            played = {x for m in evv.matches if m.status != Match.SCHEDULED for x in m.entities_a + m.entities_b}
            ctx["played_entities"] = played
            ctx["free_players"] = [p for p in d.players if p.active and not p.team_id]
            ctx["subs"] = [p for p in d.players if p.active and (p.is_sub or not p.team_id)]
            if e.is_league:
                aw = _int(request.GET.get("aweek"), min(e.weeks, cw + 1), 1, e.weeks)
                sess = next((s for s in evv.sessions if s.number == aw), None)
                absent = {str(a.team_id if d.team_mode else a.player_id) for a in sess.absences.all()} if sess else set()
                entities = [(t.id, t.name) for t in d.teams if t.active] if d.team_mode else [(p.id, p.name) for p in d.players if p.active]
                ctx.update({"aweek": aw, "asession": sess, "absent": absent, "abs_entities": entities})
    elif tab == "standings":
        ctx.update(standings_context(request, evv))
        d = ctx.get("st_division")
        n = len(d.teams if d and d.team_mode else (d.players if d else []))
        ctx["playoff_sizes"] = [x for x in (2, 4, 6, 8, 12, 16) if x <= max(2, n)]
        ctx["playoff_default_size"] = 8 if n >= 8 else 4 if n >= 4 else 2
    return render(request, "core/event.html", ctx)


def _division_card(evv, d, settings: dict[str, Any]) -> dict[str, Any]:
    """Summary of a division's (possibly edited) settings vs its saved settings."""
    e = evv.event
    participants = [t.id for t in d.teams if t.active] if d.team_mode else [p.id for p in d.players if p.active]
    courts = [(str(c.id), c.number) for c in evv.courts]
    preview = generate_schedule(participants, build_schedule_config(e, d.type, settings, courts))
    saved = generate_schedule(participants, build_schedule_config(e, d.type, d.settings, courts)) if settings != d.settings else preview
    tradeoff = describe_tradeoff(saved.summary, preview.summary, parse_time(settings["end_time"] or e.end_time)) if settings != d.settings else None
    matches = [m for m in evv.matches if m.division_id == d.id]
    scheduled = {x for m in matches for x in m.entities_a + m.entities_b}
    played = sum(1 for m in matches if m.status != Match.SCHEDULED)
    return {
        "d": d, "s": settings, "preview": preview, "tradeoff": tradeoff, "n_matches": len(matches), "played": played,
        "participants": len(participants), "unit": "team" if d.team_mode else "player",
        "unscheduled": sum(1 for p in participants if p not in scheduled),
        "orphaned": sum(1 for m in matches if m.status == Match.SCHEDULED and any(x not in participants for x in m.entities_a + m.entities_b)),
        "color": color_for(settings["color"]),
    }


def _settings_from_post(request: HttpRequest, current: dict[str, Any]) -> dict[str, Any]:
    p = request.POST
    return clean_settings({
        **current,
        "format": p.get("format", current["format"]),
        "schedule_mode": p.get("schedule_mode", current["schedule_mode"]),
        "games_vs_each": p.get("games_vs_each", current["games_vs_each"]),
        "games_per_team": p.get("games_per_team", current["games_per_team"]),
        "max_games": p.get("max_games") if p.get("max_games", "") != "" else None,
        "court_numbers": p.getlist("court_numbers"),
        "start_time": p.get("start_time") or None,
        "end_time": p.get("end_time") or None,
        "color": p.get("color", current["color"]),
    })


@event_admin_required(ev_of(Division, "division_id"))
@require_POST
def division_preview(request: HttpRequest, division_id: int) -> HttpResponse:
    evv = load_event_view(request.event_id)
    d = evv.division(str(division_id))
    card = _division_card(evv, d, _settings_from_post(request, d.settings))
    return render(request, "core/partials/division_preview.html", {"c": card, "e": evv.event})


# ---------------------------------------------------------------------------
# Event / level / division actions
# ---------------------------------------------------------------------------


@event_admin_required(ev)
@require_POST
def event_settings(request: HttpRequest, event_id: int) -> HttpResponse:
    e = get_object_or_404(Event, pk=event_id)
    p = request.POST
    courts = _int(p.get("court_count"), e.court_count, 1, 64)
    weeks = _int(p.get("weeks"), e.weeks, 1, 52) if e.is_league else 1
    st, et = p.get("start_time", e.start_time), p.get("end_time", e.end_time)
    if not (HHMM.match(st) and HHMM.match(et)) or parse_time(et) <= parse_time(st):
        messages.error(request, "End time must be after start time.")
        return redirect(event_url(event_id, "divisions"))
    with transaction.atomic():
        if courts > e.court_count:
            for n in range(e.court_count + 1, courts + 1):
                Court.objects.get_or_create(event=e, number=n, defaults={"name": f"Court {n}"})
        elif courts < e.court_count:
            Court.objects.filter(event=e, number__gt=courts).delete()
        if e.is_league and weeks != e.weeks:
            if weeks > e.weeks:
                for n in range(e.weeks + 1, weeks + 1):
                    Session.objects.get_or_create(event=e, number=n, defaults={"date": e.start_date + timedelta(days=7 * (n - 1))})
            else:
                removing = Session.objects.filter(event=e, number__gt=weeks)
                if Match.objects.filter(session__in=removing).exclude(status=Match.SCHEDULED).exists():
                    messages.error(request, "Those weeks already have results, so they can't be removed.")
                    return redirect(event_url(event_id, "divisions"))
                removing.delete()
        e.court_count, e.weeks, e.start_time, e.end_time = courts, weeks, st, et
        e.game_minutes = _int(p.get("game_minutes"), e.game_minutes, 5, 180)
        e.buffer_minutes = _int(p.get("buffer_minutes"), e.buffer_minutes, 0, 60)
        ptw = _int(p.get("points_to_win"), e.points_to_win, 11, 21)
        e.points_to_win = ptw if ptw in (11, 15, 21) else e.points_to_win
        e.win_by_2 = p.get("win_by_2") == "on"
        e.players_can_score = p.get("players_can_score") == "on"
        e.published = p.get("published") == "on"
        e.save()
    messages.success(request, "Event settings saved")
    return redirect(event_url(event_id, "divisions"))


@event_admin_required(ev)
@require_POST
def event_delete(request: HttpRequest, event_id: int) -> HttpResponse:
    if request.event_role != EventAdmin.OWNER:
        raise PermissionDenied("Only the event creator can delete the event")
    Event.objects.filter(pk=event_id).delete()
    messages.success(request, "Event deleted")
    return redirect("dashboard")


@event_admin_required(ev)
@require_POST
def level_add(request: HttpRequest, event_id: int) -> HttpResponse:
    name = request.POST.get("name", "").strip()[:40]
    if name:
        Level.objects.create(event_id=event_id, name=name, sort_order=Level.objects.filter(event_id=event_id).count())
        messages.success(request, "Level added")
    return redirect(event_url(event_id, "divisions"))


@event_admin_required(ev_of(Level, "level_id"))
@require_POST
def level_rename(request: HttpRequest, level_id: int) -> HttpResponse:
    name = request.POST.get("name", "").strip()[:40]
    if name:
        Level.objects.filter(pk=level_id).update(name=name)
        messages.success(request, "Level renamed")
    return redirect(event_url(request.event_id, "divisions"))


@event_admin_required(ev_of(Level, "level_id"))
@require_POST
def level_delete(request: HttpRequest, level_id: int) -> HttpResponse:
    Level.objects.filter(pk=level_id).delete()
    messages.success(request, "Level deleted")
    return redirect(event_url(request.event_id, "divisions"))


@event_admin_required(ev_of(Level, "level_id"))
@require_POST
def division_add(request: HttpRequest, level_id: int) -> HttpResponse:
    level = get_object_or_404(Level, pk=level_id)
    dtype = request.POST.get("type") if request.POST.get("type") in DIVISION_TYPE_LABEL else "MIXED"
    n = Division.objects.filter(event_id=level.event_id).count()
    create_division(level.event, level, DIVISION_TYPE_LABEL[dtype], dtype, {"color": COLOR_KEYS[n % len(COLOR_KEYS)]}, level.divisions.count())
    messages.success(request, "Division added — add players next")
    return redirect(event_url(level.event_id, "divisions"))


@event_admin_required(ev_of(Division, "division_id"))
@require_POST
def division_save(request: HttpRequest, division_id: int) -> HttpResponse:
    d = get_object_or_404(Division, pk=division_id)
    d.settings = _settings_from_post(request, clean_settings(d.settings))
    d.name = request.POST.get("name", d.name).strip()[:60] or d.name
    d.save()
    if request.POST.get("then") == "regenerate":
        return _regenerate(request, d)
    messages.success(request, "Division saved — regenerate to apply it to unplayed games.")
    return redirect(event_url(d.event_id, "divisions") + f"#div-{d.id}")


def _regenerate(request: HttpRequest, d: Division) -> HttpResponse:
    res = regenerate_division(d.id, "FUTURE")
    msg = f"Schedule updated: {res.summary.new_games} games scheduled"
    if res.warnings:
        msg += f" · {res.warnings[0]}"
    messages.success(request, msg)
    return redirect(event_url(d.event_id, "divisions") + f"#div-{d.id}")


@event_admin_required(ev_of(Division, "division_id"))
@require_POST
def division_delete(request: HttpRequest, division_id: int) -> HttpResponse:
    Division.objects.filter(pk=division_id).delete()
    messages.success(request, "Division deleted")
    return redirect(event_url(request.event_id, "divisions"))


# ---------------------------------------------------------------------------
# Players & teams
# ---------------------------------------------------------------------------


def _players_url(d) -> str:
    return event_url(d.event_id, "players", division=d.id)


@event_admin_required(ev_of(Division, "division_id"))
@require_POST
def players_add(request: HttpRequest, division_id: int) -> HttpResponse:
    d = get_object_or_404(Division.objects.select_related("level"), pk=division_id)
    players, errors = parse_bulk_players(request.POST.get("text", ""))
    if not players:
        messages.error(request, errors[0] if errors else "No players to add.")
        return redirect(_players_url(d))
    is_sub = request.POST.get("is_sub") == "on"
    for p in players:
        Player.objects.create(event_id=d.event_id, division=d, name=p.name, gender=p.gender, email=p.email, skill=p.skill or skill_for_level(d.level.name), is_sub=is_sub)
    messages.success(request, f"{len(players)} player{'s' if len(players) != 1 else ''} added" + (f" · {errors[0]}" if errors else ""))
    return redirect(_players_url(d))


@event_admin_required(ev_of(Player, "player_id"))
@require_POST
def player_update(request: HttpRequest, player_id: int) -> HttpResponse:
    p = get_object_or_404(Player, pk=player_id)
    name = request.POST.get("name", "").strip()[:80]
    if name:
        p.name = name
    if request.POST.get("gender") in ("M", "F", "X"):
        p.gender = request.POST["gender"]
    try:
        p.skill = max(1.0, min(8.0, float(request.POST.get("skill", p.skill))))
    except ValueError:
        pass
    if "active" in request.POST:
        p.active = request.POST["active"] == "1"
    p.save()
    messages.success(request, f"{p.name} updated")
    return redirect(_players_url(p.division))


@event_admin_required(ev_of(Player, "player_id"))
@require_POST
def player_remove(request: HttpRequest, player_id: int) -> HttpResponse:
    p = get_object_or_404(Player, pk=player_id)
    d = p.division
    if MatchPlayer.objects.filter(player=p).exclude(match__status=Match.SCHEDULED).exists():
        p.active = False
        p.save(update_fields=["active"])
        messages.success(request, f"{p.name} marked inactive (results kept)")
    else:
        p.delete()
        messages.success(request, "Player removed")
    return redirect(_players_url(d))


@event_admin_required(ev_of(Division, "division_id"))
@require_POST
def team_add(request: HttpRequest, division_id: int) -> HttpResponse:
    d = get_object_or_404(Division, pk=division_id)
    ids = [x for x in (request.POST.get("a"), request.POST.get("b")) if x]
    players = list(Player.objects.filter(pk__in=ids, division=d).prefetch_related("teammember_set"))
    if len(players) != 2 or players[0].id == players[1].id:
        messages.error(request, "Pick two different players from this division.")
    elif any(p.teammember_set.exists() for p in players):
        messages.error(request, "One of those players is already on a team.")
    elif d.type == "MIXED" and (err := validate_mixed_team([p.gender for p in players])):
        messages.error(request, err)
    else:
        t = Team.objects.create(division=d, name=team_name_for([p.name for p in players]))
        TeamMember.objects.bulk_create([TeamMember(team=t, player=p) for p in players])
        messages.success(request, f"Team {t.name} created")
    return redirect(_players_url(d))


@event_admin_required(ev_of(Division, "division_id"))
@require_POST
def autopair(request: HttpRequest, division_id: int) -> HttpResponse:
    d = get_object_or_404(Division, pk=division_id)
    method = "RANDOM" if request.POST.get("method") == "RANDOM" else "BALANCED"
    free = [p for p in d.players.filter(active=True).prefetch_related("teammember_set") if not p.teammember_set.exists()]
    pairs, leftover = auto_pair([Pairable(str(p.id), p.name, p.gender, p.skill) for p in free], method, d.type == "MIXED")
    empty = [t for t in d.teams.filter(active=True).annotate(n=Count("teammember")) if t.n == 0]
    with transaction.atomic():
        for a, b in pairs:
            ids = [int(a.id), int(b.id)]
            if empty:  # fill placeholder teams first, keeping their scheduled games
                t = empty.pop(0)
                t.name = team_name_for([a.name, b.name])
                t.save(update_fields=["name"])
                TeamMember.objects.bulk_create([TeamMember(team=t, player_id=i) for i in ids])
                for m in Match.objects.filter(Q(team_a=t) | Q(team_b=t), status=Match.SCHEDULED):
                    side = "A" if m.team_a_id == t.id else "B"
                    MatchPlayer.objects.bulk_create([MatchPlayer(match=m, player_id=i, side=side) for i in ids])
            else:
                t = Team.objects.create(division=d, name=team_name_for([a.name, b.name]))
                TeamMember.objects.bulk_create([TeamMember(team=t, player_id=i) for i in ids])
    msg = f"{len(pairs)} team{'s' if len(pairs) != 1 else ''} made"
    if leftover:
        msg += f" · still unpaired: {', '.join(p.name for p in leftover)}"
    messages.success(request, msg)
    return redirect(_players_url(d))


@event_admin_required(ev_of(Team, "team_id", "division__event_id"))
@require_POST
def team_withdraw(request: HttpRequest, team_id: int) -> HttpResponse:
    t = get_object_or_404(Team, pk=team_id)
    d = t.division
    if Match.objects.filter(Q(team_a=t) | Q(team_b=t)).exclude(status=Match.SCHEDULED).exists():
        t.active = False
        t.save(update_fields=["active"])
        messages.success(request, f"{t.name} withdrawn — results kept. Regenerate future games to rebalance.")
    else:
        Match.objects.filter(Q(team_a=t) | Q(team_b=t)).delete()
        t.delete()
        messages.success(request, "Team removed")
    return redirect(_players_url(d))


@event_admin_required(ev_of(Team, "team_id", "division__event_id"))
@require_POST
def team_reinstate(request: HttpRequest, team_id: int) -> HttpResponse:
    t = get_object_or_404(Team, pk=team_id)
    t.active = True
    t.save(update_fields=["active"])
    messages.success(request, f"{t.name} reinstated")
    return redirect(_players_url(t.division))


@event_admin_required(ev_of(Team, "team_id", "division__event_id"))
@require_POST
def team_sub(request: HttpRequest, team_id: int) -> HttpResponse:
    """Swap a sub in for one team member in that team's unplayed matches for one week."""
    t = get_object_or_404(Team, pk=team_id)
    sess = get_object_or_404(Session, pk=request.POST.get("session"), event_id=t.division.event_id)
    sub = Player.objects.filter(pk=request.POST.get("in_player"), division=t.division).first()
    if not sub:
        messages.error(request, "The sub must be on this division's roster.")
        return redirect(_players_url(t.division))
    changed = MatchPlayer.objects.filter(match__session=sess, match__status=Match.SCHEDULED, player_id=request.POST.get("out_player")).filter(
        Q(match__team_a=t) | Q(match__team_b=t)).update(player=sub)
    messages.success(request, f"Sub added to {changed} game{'s' if changed != 1 else ''}" if changed else "No unplayed games that week for this team")
    return redirect(_players_url(t.division))


@event_admin_required(ev_of(Session, "session_id"))
@require_POST
def absence_toggle(request: HttpRequest, session_id: int) -> HttpResponse:
    sess = get_object_or_404(Session, pk=session_id)
    team_id, player_id = request.POST.get("team") or None, request.POST.get("player") or None
    if bool(team_id) == bool(player_id):
        raise PermissionDenied
    Absence.objects.filter(session=sess, team_id=team_id, player_id=player_id).delete()
    absent = request.POST.get("absent") == "1"
    if absent:
        Absence.objects.create(session=sess, team_id=team_id, player_id=player_id)
    messages.success(request, ("Marked out" if absent else "Back in") + f" for week {sess.number}. Regenerate future games to apply.")
    return redirect(request.POST.get("next") or event_url(sess.event_id, "players"))


# ---------------------------------------------------------------------------
# Matches
# ---------------------------------------------------------------------------


def swap_matches(a: int, b: int) -> None:
    ma, mb = Match.objects.get(pk=a), Match.objects.get(pk=b)
    with transaction.atomic():
        Match.objects.filter(pk=a).update(court_id=mb.court_id, start_minutes=mb.start_minutes, session_id=mb.session_id)
        Match.objects.filter(pk=b).update(court_id=ma.court_id, start_minutes=ma.start_minutes, session_id=ma.session_id)


@event_admin_required(ev_of(Match, "match_id", "division__event_id"))
@require_POST
def match_move(request: HttpRequest, match_id: int) -> JsonResponse:
    """Drag-and-drop: move to an empty cell, or swap with another match (JSON from the board)."""
    m = get_object_or_404(Match, pk=match_id)
    try:
        body = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        body = {}
    if body.get("swap_with"):
        other = get_object_or_404(Match, pk=body["swap_with"], division__event_id=request.event_id)
        swap_matches(m.id, other.id)
        set_undo(request, {"kind": "swap", "match": m.id, "other": other.id, "label": "Matches swapped"})
        messages.success(request, "Matches swapped")
    else:
        court = get_object_or_404(Court, pk=body.get("court"), event_id=request.event_id)
        set_undo(request, {"kind": "move", "match": m.id, "court": m.court_id, "start": m.start_minutes, "session": m.session_id, "label": "Match moved"})
        m.court, m.start_minutes = court, _int(body.get("start"), m.start_minutes, 0, 24 * 60 - 1)
        m.save(update_fields=["court", "start_minutes"])
        messages.success(request, "Match moved")
    return JsonResponse({"ok": True})


@event_admin_required(ev_of(Match, "match_id", "division__event_id"))
@require_POST
def match_edit(request: HttpRequest, match_id: int) -> HttpResponse:
    m = get_object_or_404(Match.objects.select_related("division"), pk=match_id)
    p = request.POST
    court = Court.objects.filter(pk=p.get("court"), event_id=request.event_id).first() if p.get("court") else None
    sess = Session.objects.filter(pk=p.get("session"), event_id=request.event_id).first() or m.session
    status = p.get("status", m.status)
    if status == Match.FINAL and not m.scores.exists():
        messages.error(request, "Enter a score before marking a match final.")
        return redirect(p.get("next") or event_url(request.event_id))
    with transaction.atomic():
        for side, field in (("A", "team_a"), ("B", "team_b")):
            tid = p.get(field)
            if tid and str(getattr(m, f"{field}_id")) != tid:
                team = get_object_or_404(Team, pk=tid, division=m.division)
                MatchPlayer.objects.filter(match=m, side=side).delete()
                MatchPlayer.objects.bulk_create([MatchPlayer(match=m, player=pl, side=side) for pl in team.members.all()])
                setattr(m, field, team)
        if m.team_a_id and m.team_a_id == m.team_b_id:
            messages.error(request, "A team can't play itself.")
            transaction.set_rollback(True)
            return redirect(p.get("next") or event_url(request.event_id))
        m.court, m.session = court, sess
        m.start_minutes = _int(p.get("start"), m.start_minutes, 0, 24 * 60 - 1)
        m.status = status if status in dict(Match.STATUS_CHOICES) else m.status
        m.save()
    messages.success(request, "Match updated")
    return redirect(p.get("next") or event_url(request.event_id))


@event_admin_required(ev_of(Match, "match_id", "division__event_id"))
@require_POST
def match_delete(request: HttpRequest, match_id: int) -> HttpResponse:
    m = get_object_or_404(Match, pk=match_id)
    if m.status == Match.FINAL:
        messages.error(request, "Completed matches can't be deleted. Clear the score first.")
    else:
        m.delete()
        messages.success(request, "Match deleted")
    return redirect(request.POST.get("next") or event_url(request.event_id))


@event_admin_required(ev)
@require_POST
def round_live(request: HttpRequest, event_id: int) -> HttpResponse:
    ids = request.POST.getlist("match")
    n = Match.objects.filter(pk__in=ids, division__event_id=event_id, status=Match.SCHEDULED).update(status=Match.IN_PROGRESS)
    messages.success(request, f"{n} match{'es' if n != 1 else ''} now live")
    return redirect(request.POST.get("next") or event_url(event_id, "scores"))


# ---------------------------------------------------------------------------
# Co-admins & codes
# ---------------------------------------------------------------------------


@event_admin_required(ev)
@require_POST
def admin_add(request: HttpRequest, event_id: int) -> HttpResponse:
    email = request.POST.get("email", "").strip().lower()
    try:
        validate_email(email)
    except ValidationError:
        messages.error(request, "Enter a valid email.")
        return redirect(event_url(event_id, "admins"))
    if EventAdmin.objects.filter(event_id=event_id, email__iexact=email).exists():
        messages.error(request, "They're already an admin of this event.")
    else:
        user = User.objects.filter(email__iexact=email).first()
        EventAdmin.objects.create(event_id=event_id, email=email, role=EventAdmin.CO_ADMIN, user=user)
        messages.success(request, "Co-admin added" if user else "Invite saved — they get access when they sign up with that email")
    return redirect(event_url(event_id, "admins"))


@event_admin_required(ev_of(EventAdmin, "admin_id"))
@require_POST
def admin_remove(request: HttpRequest, admin_id: int) -> HttpResponse:
    row = get_object_or_404(EventAdmin, pk=admin_id)
    if row.role == EventAdmin.OWNER:
        messages.error(request, "The event creator can't be removed.")
    else:
        row.delete()
        messages.success(request, "Co-admin removed")
    return redirect(event_url(request.event_id, "admins"))


@event_admin_required(ev_of(AccessCode, "code_id"))
@require_POST
def code_action(request: HttpRequest, code_id: int, action: str) -> HttpResponse:
    c = get_object_or_404(AccessCode.objects.select_related("division__level"), pk=code_id)
    if action == "regenerate":
        c.code = unique_code(lambda: make_division_code(c.division.level.name, c.division.type) if c.division else make_spectator_code())
        c.active = True
        messages.success(request, f"New code: {c.code}")
    elif action in ("enable", "disable"):
        c.active = action == "enable"
        messages.success(request, "Code enabled" if c.active else "Code disabled")
    c.save()
    return redirect(event_url(request.event_id, "codes"))


# ---------------------------------------------------------------------------
# Playoffs & check-in
# ---------------------------------------------------------------------------


@event_admin_required(ev_of(Division, "division_id"))
@require_POST
def playoffs_create(request: HttpRequest, division_id: int) -> HttpResponse:
    from core.playoffs import PlayoffError, create_playoffs

    st = request.POST.get("start", "")
    try:
        n = create_playoffs(division_id, _int(request.POST.get("teams"), 4, 2, 32), _int(request.POST.get("session"), 0, 0, 10**9),
                            parse_time(st) if HHMM.match(st) else parse_time(Event.objects.get(pk=request.event_id).start_time))
        messages.success(request, f"Playoffs created — {n} games scheduled")
    except PlayoffError as err:
        messages.error(request, str(err))
    return redirect(event_url(request.event_id, "standings", division=division_id))


@event_admin_required(ev_of(Division, "division_id"))
@require_POST
def playoffs_delete(request: HttpRequest, division_id: int) -> HttpResponse:
    from core.playoffs import PlayoffError, delete_playoffs

    try:
        delete_playoffs(division_id)
        messages.success(request, "Playoffs removed")
    except PlayoffError as err:
        messages.error(request, str(err))
    return redirect(event_url(request.event_id, "standings", division=division_id))


@event_admin_required(ev_of(Session, "session_id"))
@require_POST
def admin_checkin(request: HttpRequest, session_id: int, player_id: int) -> HttpResponse:
    from core.models import CheckIn

    player = get_object_or_404(Player, pk=player_id, event_id=request.event_id)
    if request.POST.get("undo"):
        CheckIn.objects.filter(session_id=session_id, player=player).delete()
    else:
        CheckIn.objects.get_or_create(session_id=session_id, player=player, defaults={"by_admin": True})
    return redirect(request.POST.get("next") or event_url(request.event_id, "scores"))
