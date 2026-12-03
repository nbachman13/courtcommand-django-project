"""Shared bits for views: standings panel context, undo storage, redirects."""
from __future__ import annotations

from typing import Any, Optional

from django.http import HttpRequest
from django.shortcuts import redirect
from django.urls import reverse

from core.playoffs import bracket_view
from core.ranking import RANKING_RULES
from core.stats import current_week, division_standings, fun_stats
from core.viewmodel import EventView


def standings_context(request: HttpRequest, ev: EventView, locked_division: Optional[str] = None, highlight: Optional[list[str]] = None) -> dict[str, Any]:
    """Reads ?division=&view=season|week&week= from the URL."""
    div_id = locked_division or request.GET.get("division") or (ev.divisions[0].id if ev.divisions else None)
    div = ev.division(div_id) if div_id else None
    league = ev.event.is_league
    view = request.GET.get("view", "season") if league else "season"
    # "This Week" defaults to the latest week that has results (not tonight's week with no scores yet).
    scored = [m.week for m in ev.matches if m.is_final]
    default_week = max(scored) if scored else current_week(ev)
    try:
        week = int(request.GET.get("week") or default_week)
    except ValueError:
        week = default_week
    rows = division_standings(div, ev.matches, week if view == "week" else None) if div else []
    return {
        "st_division": div,
        "st_rows": rows,
        "st_any_played": any(r.played for r in rows),
        "st_view": view,
        "st_week": week,
        "st_league": league,
        "st_locked": bool(locked_division),
        "st_highlight": highlight or [],
        "st_stats": fun_stats(ev, div.id if div else None, week if view == "week" else None),
        "ranking_rules": RANKING_RULES,
        "st_bracket": bracket_view(ev, div) if div else None,
    }


def set_undo(request: HttpRequest, action: dict[str, Any]) -> None:
    request.session["undo"] = action
    request.session["undo_fresh"] = True


def back(request: HttpRequest, fallback: str) -> Any:
    """Redirect to the page the form came from (same-site only)."""
    nxt = request.POST.get("next") or request.GET.get("next")
    if nxt and nxt.startswith("/") and not nxt.startswith("//"):
        return redirect(nxt)
    return redirect(fallback)


def event_url(event_id: int, tab: str = "schedule", **params: Any) -> str:
    q = "&".join(f"{k}={v}" for k, v in params.items() if v is not None)
    return f"{reverse('event_admin', args=[event_id])}?tab={tab}" + (f"&{q}" if q else "")
