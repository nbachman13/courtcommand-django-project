"""End-to-end view tests against the seeded demo league: permissions, pages, scoring, regeneration, wizard."""
import json

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase

from core.models import AccessCode, Division, Event, Match, Player, Score, Team


class DemoLeagueTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed", stdout=open("/dev/null", "w"))
        cls.event = Event.objects.get()
        cls.int_mixed = Division.objects.get(level__name="Intermediate", type="MIXED")
        cls.spec = AccessCode.objects.get(type="SPECTATOR").code
        cls.join = AccessCode.objects.get(division=cls.int_mixed).code

    def login(self, email="admin@demo.com"):
        self.assertTrue(self.client.login(username=email, password="password123"))

    # --- pages render -------------------------------------------------------
    def test_public_pages_render(self):
        for url in ["/", f"/watch/{self.spec}/", f"/watch/{self.spec}/?tab=schedule", f"/watch/{self.spec}/?tab=standings", f"/watch/{self.spec}/?tab=streaks", f"/play/{self.join}/"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)
        p = Player.objects.filter(division=self.int_mixed).first()
        self.assertEqual(self.client.get(f"/card/{p.id}/").status_code, 200)

    def test_bad_code_404(self):
        self.assertEqual(self.client.get("/watch/NOPE/").status_code, 404)

    def test_admin_tabs_render(self):
        self.login()
        for tab in ["divisions", "players", "schedule", "scores", "standings", "admins", "codes"]:
            r = self.client.get(f"/admin/events/{self.event.id}/?tab={tab}")
            self.assertEqual(r.status_code, 200, tab)
        r = self.client.get(f"/admin/events/{self.event.id}/?tab=standings&division={self.int_mixed.id}")
        self.assertContains(r, "Head-to-head even")
        self.assertEqual(self.client.get("/admin/").status_code, 200)
        self.assertEqual(self.client.get("/admin/new/").status_code, 200)

    # --- permissions --------------------------------------------------------
    def test_anonymous_and_outsiders_are_blocked(self):
        m = Match.objects.filter(status=Match.SCHEDULED).first()
        self.assertEqual(self.client.post(f"/matches/{m.id}/score/", {"winner": "A", "loser": 5}).status_code, 403)
        r = self.client.post(f"/admin/divisions/{self.int_mixed.id}/save/", {"then": "regenerate"})
        self.assertEqual(r.status_code, 302)
        self.assertIn("/admin/login/", r["Location"])
        get_user_model().objects.create_user(username="x@x.com", email="x@x.com", password="password123")
        self.login("x@x.com")
        self.assertEqual(self.client.get(f"/admin/events/{self.event.id}/").status_code, 403)
        self.assertEqual(self.client.post(f"/admin/events/{self.event.id}/delete/").status_code, 403)
        self.assertTrue(Event.objects.filter(pk=self.event.id).exists())

    def test_co_admin_has_access_but_cannot_delete_event(self):
        self.login("coadmin@demo.com")
        self.assertEqual(self.client.get(f"/admin/events/{self.event.id}/").status_code, 200)
        self.assertEqual(self.client.post(f"/admin/events/{self.event.id}/delete/").status_code, 403)

    # --- scoring ------------------------------------------------------------
    def test_two_tap_score_and_undo(self):
        self.login()
        m = Match.objects.filter(status=Match.SCHEDULED, division=self.int_mixed).first()
        self.client.post(f"/matches/{m.id}/score/", {"winner": "B", "loser": 7})
        s = Score.objects.get(match=m)
        self.assertEqual((s.score_a, s.score_b), (7, 11))
        m.refresh_from_db()
        self.assertEqual(m.status, Match.FINAL)
        self.client.post("/undo/")
        self.assertFalse(Score.objects.filter(match=m).exists())

    def test_invalid_score_rejected(self):
        self.login()
        m = Match.objects.filter(status=Match.SCHEDULED).first()
        self.client.post(f"/matches/{m.id}/score/", {"score_a": 11, "score_b": 10})
        self.assertFalse(Score.objects.filter(match=m).exists())

    def test_player_in_match_can_score(self):
        m = Match.objects.filter(status=Match.SCHEDULED, division=self.int_mixed).prefetch_related("slots").first()
        player_id = m.slots.first().player_id
        self.client.post(f"/play/{self.join}/join/", {"claim": player_id})
        r = self.client.get(f"/play/{self.join}/")
        self.assertContains(r, "My next game")
        self.client.post(f"/matches/{m.id}/score/", {"winner": "A", "loser": 3})
        self.assertTrue(Score.objects.filter(match=m).exists())
        other = Match.objects.filter(status=Match.SCHEDULED).exclude(slots__player_id=player_id).first()
        self.assertEqual(self.client.post(f"/matches/{other.id}/score/", {"winner": "A", "loser": 3}).status_code, 403)

    # --- regeneration -------------------------------------------------------
    def test_regenerate_future_keeps_completed_results(self):
        self.login()
        before = sorted(Score.objects.filter(match__division=self.int_mixed).values_list("match_id", "score_a", "score_b"))
        team = Team.objects.filter(division=self.int_mixed).first()
        self.client.post(f"/admin/teams/{team.id}/withdraw/")
        self.client.post(f"/admin/divisions/{self.int_mixed.id}/save/", {"then": "regenerate", "schedule_mode": "TOTAL_GAMES", "games_per_team": 12, "court_numbers": [1, 2, 3, 4], "start_time": "19:00", "end_time": "20:00"})
        after = sorted(Score.objects.filter(match__division=self.int_mixed).values_list("match_id", "score_a", "score_b"))
        self.assertEqual(before, after)
        from django.db.models import Q
        self.assertFalse(Match.objects.filter(Q(team_a=team) | Q(team_b=team), status=Match.SCHEDULED).exists())

    def test_max_games_override_past_calculated(self):
        self.login()
        r = self.client.post(f"/admin/divisions/{self.int_mixed.id}/preview/", {"schedule_mode": "TOTAL_GAMES", "games_per_team": 12, "max_games": 60, "court_numbers": [1, 2, 3, 4]})
        self.assertContains(r, "Max games override")

    # --- wizard -------------------------------------------------------------
    def test_wizard_preview_and_create(self):
        self.login()
        payload = {
            "name": "Spring Shootout", "venue": "Waco Regional Tennis Center", "court_count": 8, "format": "TOURNAMENT", "start_date": "2027-03-06",
            "start_time": "09:00", "end_time": "17:00", "game_minutes": 20, "buffer_minutes": 5, "weeks": 1, "points_to_win": 11, "win_by_2": True,
            "players_can_score": False, "publish": True,
            "levels": [{"key": "k1", "name": "Intermediate", "enabled": True, "divisions": [
                {"key": "k2", "name": "Mixed", "type": "MIXED", "pairing": "BALANCED", "players_text": "Ann Lee, F\nBob Ray, M\nCat Fox, F\nDan Oak, M",
                 "settings": {"schedule_mode": "ROUND_ROBIN", "games_vs_each": 2, "court_numbers": [1, 2], "color": "violet"}},
                {"key": "k3", "name": "Scramble", "type": "SCRAMBLE", "pairing": "NONE", "players_text": "",
                 "settings": {"games_per_team": 4, "expected_teams": 9, "court_numbers": [3, 4]}},
            ]}],
        }
        r = self.client.post("/admin/new/preview/", data=json.dumps(payload), content_type="application/json")
        data = r.json()
        self.assertIn("k2", data["divisions"])
        self.assertGreater(data["total"], 0)
        r = self.client.post("/admin/new/", {"payload": json.dumps(payload)})
        self.assertEqual(r.status_code, 302)
        e = Event.objects.get(name="Spring Shootout")
        self.assertEqual(e.divisions.count(), 2)
        self.assertEqual(Team.objects.filter(division__event=e).count(), 2)
        self.assertEqual(Match.objects.filter(division__type="MIXED", division__event=e).count(), 2)  # 2 teams, meet twice
        self.assertTrue(AccessCode.objects.filter(event=e, type="SPECTATOR").exists())


class InstallableAppTests(TestCase):
    """App mode is switched off for now: it should behave as a plain website."""

    def test_app_mode_off_by_default(self):
        r = self.client.get("/")
        self.assertNotContains(r, 'rel="manifest"')
        self.assertNotContains(r, "Get the CourtCommand app")
        self.assertContains(r, 'data-pwa="off"')
        self.assertEqual(self.client.get("/manifest.webmanifest").status_code, 404)
        self.assertEqual(self.client.get("/sw.js").status_code, 404)

    def test_start_sends_people_to_the_right_place(self):
        self.assertRedirects(self.client.get("/start/"), "/", fetch_redirect_response=False)
        call_command("seed", stdout=open("/dev/null", "w"))
        code = AccessCode.objects.filter(type="DIVISION").first()
        player = Player.objects.filter(division=code.division).first()
        self.client.post(f"/play/{code.code}/join/", {"claim": player.id})
        self.assertRedirects(self.client.get("/start/"), f"/play/{code.code}/", fetch_redirect_response=False)

    def test_manifest_and_service_worker_views_work_when_turned_on(self):
        from django.test import RequestFactory
        from core.views import pwa

        rf = RequestFactory()
        data = json.loads(pwa.manifest(rf.get("/manifest.webmanifest")).content)
        self.assertEqual(data["display"], "standalone")
        sw = pwa.service_worker(rf.get("/sw.js"))
        self.assertEqual(sw["Service-Worker-Allowed"], "/")
