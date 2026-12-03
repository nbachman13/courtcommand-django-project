"""Progressive Web App plumbing: manifest, service worker, offline page and the app's start screen."""
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static

from core.models import AccessCode, Player


def manifest(request: HttpRequest) -> JsonResponse:
    data = {
        "name": "CourtCommand",
        "short_name": "CourtCommand",
        "description": "Pickleball schedules, live scores and standings.",
        "start_url": "/start/",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#ffffff",
        "theme_color": "#ffffff",
        "icons": [
            {"src": static("core/icons/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("core/icons/icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {"src": static("core/icons/icon-maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    return JsonResponse(data, content_type="application/manifest+json")


def service_worker(request: HttpRequest) -> HttpResponse:
    resp = render(request, "core/sw.js", content_type="application/javascript")
    resp["Service-Worker-Allowed"] = "/"
    resp["Cache-Control"] = "no-cache"
    return resp


def offline(request: HttpRequest) -> HttpResponse:
    return render(request, "core/offline.html")


def start(request: HttpRequest) -> HttpResponse:
    """Where the installed app opens: your next game if you're a player, your events if you're an admin."""
    ids = request.session.get("player_ids", [])
    if ids:
        player = Player.objects.filter(pk__in=ids).order_by("-pk").select_related("division__code").first()
        code = getattr(player.division, "code", None) if player else None
        if code and code.active:
            return redirect("play", code=code.code)
    if request.user.is_authenticated:
        return redirect("dashboard")
    last_watch = request.session.get("last_watch")
    if last_watch and AccessCode.objects.filter(code=last_watch, active=True).exists():
        return redirect("watch", code=last_watch)
    return redirect("home")
