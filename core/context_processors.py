from django.conf import settings


def pwa(request):
    return {"pwa_enabled": getattr(settings, "PWA_ENABLED", False)}


def undo(request):
    """Shows an 'Undo' button in the toast right after an undoable action (scores, moves, swaps)."""
    if not hasattr(request, "session"):
        return {}
    fresh = request.session.pop("undo_fresh", False)
    return {"undo_action": request.session.get("undo") if fresh else None}
