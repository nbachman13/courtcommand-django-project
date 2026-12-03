"""Server-side permission checks. Every admin action goes through event_admin_required."""
from __future__ import annotations

from functools import wraps
from typing import Callable, Optional

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404

from .models import EventAdmin, Match


def event_role(user, event_id: int) -> Optional[str]:
    """OWNER / CO_ADMIN (identical rights) or None."""
    if not user.is_authenticated:
        return None
    row = EventAdmin.objects.filter(Q(user=user) | Q(email__iexact=user.email), event_id=event_id).first()
    return row.role if row else None


def event_admin_required(resolve_event_id: Callable[..., int]):
    """Decorator: `resolve_event_id(**view_kwargs)` maps URL kwargs to the event the action touches."""

    def deco(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            event_id = resolve_event_id(**kwargs)
            role = event_role(request.user, event_id)
            if not role:
                raise PermissionDenied("You are not an admin of this event")
            request.event_role = role
            request.event_id = event_id
            return view(request, *args, **kwargs)

        return wrapper

    return deco


def can_score(request, match: Match) -> Optional[str]:
    """Returns who is scoring ('admin email' or 'player:<id>') or None if not allowed."""
    event = match.division.event
    if event_role(request.user, event.id):
        return request.user.email
    mine = {int(p) for p in request.session.get("player_ids", [])}
    if event.players_can_score:
        in_match = {sl.player_id for sl in match.slots.all()}
        hit = mine & in_match
        if hit:
            return f"player:{next(iter(hit))}"
    return None


# Resolvers: URL kwargs -> event id
def ev(event_id: int, **_) -> int:
    return event_id


def ev_of(model, key: str, path: str = "event_id"):
    def resolve(**kwargs) -> int:
        obj = get_object_or_404(model.objects.select_related(), pk=kwargs[key])
        val = obj
        for part in path.split("__"):
            val = getattr(val, part)
        return val

    return resolve
