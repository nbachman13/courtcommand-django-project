from django.conf import settings
from django.urls import path

from .views import admin as a
from .views import public as p
from .views import pwa

urlpatterns = [
    path("", p.home, name="home"),
    path("offline/", pwa.offline, name="offline"),
    path("start/", pwa.start, name="start"),
    path("code/", p.resolve_code, name="resolve_code"),
    path("play/<str:code>/", p.play, name="play"),
    path("play/<str:code>/join/", p.join, name="join"),
    path("play/<str:code>/leave/", p.leave, name="leave"),
    path("play/<str:code>/checkin/", p.checkin, name="checkin"),
    path("watch/<str:code>/", p.watch, name="watch"),
    path("card/<int:player_id>/", p.card, name="card"),
    path("matches/<int:match_id>/score/", p.score, name="score"),
    path("matches/<int:match_id>/score/clear/", p.clear_score, name="clear_score"),
    path("undo/", p.undo, name="undo"),
    # admin
    path("admin/login/", a.admin_login, name="admin_login"),
    path("admin/logout/", a.admin_logout, name="admin_logout"),
    path("admin/", a.dashboard, name="dashboard"),
    path("admin/new/", a.wizard, name="wizard"),
    path("admin/new/preview/", a.wizard_preview, name="wizard_preview"),
    path("admin/events/<int:event_id>/", a.event_admin, name="event_admin"),
    path("admin/events/<int:event_id>/settings/", a.event_settings, name="event_settings"),
    path("admin/events/<int:event_id>/delete/", a.event_delete, name="event_delete"),
    path("admin/events/<int:event_id>/levels/add/", a.level_add, name="level_add"),
    path("admin/events/<int:event_id>/admins/add/", a.admin_add, name="admin_add"),
    path("admin/events/<int:event_id>/round-live/", a.round_live, name="round_live"),
    path("admin/levels/<int:level_id>/rename/", a.level_rename, name="level_rename"),
    path("admin/levels/<int:level_id>/delete/", a.level_delete, name="level_delete"),
    path("admin/levels/<int:level_id>/divisions/add/", a.division_add, name="division_add"),
    path("admin/divisions/<int:division_id>/save/", a.division_save, name="division_save"),
    path("admin/divisions/<int:division_id>/preview/", a.division_preview, name="division_preview"),
    path("admin/divisions/<int:division_id>/delete/", a.division_delete, name="division_delete"),
    path("admin/divisions/<int:division_id>/playoffs/create/", a.playoffs_create, name="playoffs_create"),
    path("admin/divisions/<int:division_id>/playoffs/delete/", a.playoffs_delete, name="playoffs_delete"),
    path("admin/sessions/<int:session_id>/checkin/<int:player_id>/", a.admin_checkin, name="admin_checkin"),
    path("admin/divisions/<int:division_id>/players/add/", a.players_add, name="players_add"),
    path("admin/divisions/<int:division_id>/teams/add/", a.team_add, name="team_add"),
    path("admin/divisions/<int:division_id>/autopair/", a.autopair, name="autopair"),
    path("admin/players/<int:player_id>/update/", a.player_update, name="player_update"),
    path("admin/players/<int:player_id>/remove/", a.player_remove, name="player_remove"),
    path("admin/teams/<int:team_id>/withdraw/", a.team_withdraw, name="team_withdraw"),
    path("admin/teams/<int:team_id>/reinstate/", a.team_reinstate, name="team_reinstate"),
    path("admin/teams/<int:team_id>/sub/", a.team_sub, name="team_sub"),
    path("admin/sessions/<int:session_id>/absence/", a.absence_toggle, name="absence_toggle"),
    path("admin/matches/<int:match_id>/move/", a.match_move, name="match_move"),
    path("admin/matches/<int:match_id>/edit/", a.match_edit, name="match_edit"),
    path("admin/matches/<int:match_id>/delete/", a.match_delete, name="match_delete"),
    path("admin/event-admins/<int:admin_id>/remove/", a.admin_remove, name="admin_remove"),
    path("admin/codes/<int:code_id>/<str:action>/", a.code_action, name="code_action"),
]

# Installable-app files are only served when PWA_ENABLED is on (see settings.py).
if getattr(settings, "PWA_ENABLED", False):
    urlpatterns += [
        path("manifest.webmanifest", pwa.manifest, name="manifest"),
        path("sw.js", pwa.service_worker, name="service_worker"),
    ]
