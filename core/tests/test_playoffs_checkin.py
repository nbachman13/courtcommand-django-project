"""Playoffs (brackets) and game-day check-in, end to end against the seeded demo league."""
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db.models import Q
from django.test import TestCase

from core.models import AccessCode, CheckIn, Division, Event, Match, Player, Score, Session
from core.stats import division_standings
from core.viewmodel import load_event_view


class PlayoffTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed", stdout=open("/dev/null", "w"))
        cls.event = Event.objects.get()
        cls.div = Division.objects.get(level__name="Intermediate", type="MIXED")
        cls.last_session = Session.objects.filter(event=cls.event).order_by("-number").first()

    def setUp(self):
        self.client.login(username="admin@demo.com", password="password123")

    def create(self, teams=4, div=None):
        div = div or self.div
        return self.client.post(f"/admin/divisions/{div.id}/playoffs/create/", {"teams": teams, "session": self.last_session.id, "start": "19:00"})

    def standings_ids(self):
        ev = load_event_view(self.event.id)
        return [r.id for r in division_standings(ev.division(str(self.div.id)), ev.matches)]

    def playoff(self, rnd, slot):
        return Match.objects.get(division=self.div, stage=Match.PLAYOFF, playoff_round=rnd, playoff_slot=slot)

    def score(self, m, a, b):
        return self.client.post(f"/matches/{m.id}/score/", {"score_a": a, "score_b": b})

    def test_top_four_seeded_from_standings(self):
        top = self.standings_ids()[:4]
        self.create(4)
        self.assertEqual(Match.objects.filter(division=self.div, stage=Match.PLAYOFF).count(), 3)
        semi1, semi2, final = self.playoff(1, 0), self.playoff(1, 1), self.playoff(2, 0)
        self.assertEqual([str(semi1.team_a_id), str(semi1.team_b_id)], [top[0], top[3]])  # 1 v 4
        self.assertEqual([str(semi2.team_a_id), str(semi2.team_b_id)], [top[1], top[2]])  # 2 v 3
        self.assertIsNone(final.team_a_id)
        self.assertEqual(final.session_id, self.last_session.id)

    def test_winner_advances_and_standings_ignore_playoffs(self):
        self.create(4)
        before = self.standings_ids()
        semi1 = self.playoff(1, 0)
        self.score(semi1, 4, 11)  # the 4 seed upsets the 1 seed
        final = self.playoff(2, 0)
        self.assertEqual(final.team_a_id, semi1.team_b_id)
        self.assertEqual(final.slots.filter(side="A").count(), 2)
        self.assertEqual(self.standings_ids(), before)  # playoff games don't change regular-season standings

    def test_result_locked_once_next_game_started(self):
        self.create(4)
        semi1, semi2 = self.playoff(1, 0), self.playoff(1, 1)
        self.score(semi1, 11, 5)
        self.score(semi2, 11, 7)
        final = self.playoff(2, 0)
        self.score(final, 11, 9)
        self.score(semi1, 5, 11)  # would change who reached the final
        s = Score.objects.get(match=semi1)
        self.assertEqual((s.score_a, s.score_b), (11, 5))
        r = self.client.post(f"/admin/divisions/{self.div.id}/playoffs/delete/")
        self.assertTrue(Match.objects.filter(division=self.div, stage=Match.PLAYOFF).exists())

    def test_byes_for_six_teams(self):
        self.create(6)
        r1 = Match.objects.filter(division=self.div, stage=Match.PLAYOFF, playoff_round=1)
        self.assertEqual(r1.count(), 2)  # 3v6 and 4v5; seeds 1 and 2 have byes
        semis = Match.objects.filter(division=self.div, stage=Match.PLAYOFF, playoff_round=2).order_by("playoff_slot")
        self.assertEqual([m.seed_a for m in semis], [1, 2])

    def test_waiting_game_cannot_be_scored(self):
        self.create(4)
        final = self.playoff(2, 0)
        self.score(final, 11, 3)
        self.assertFalse(Score.objects.filter(match=final).exists())

    def test_scramble_has_no_bracket(self):
        scramble = Division.objects.get(type="SCRAMBLE")
        self.create(4, scramble)
        self.assertFalse(Match.objects.filter(division=scramble, stage=Match.PLAYOFF).exists())

    def test_regenerate_leaves_playoffs_alone(self):
        self.create(4)
        ids = set(Match.objects.filter(division=self.div, stage=Match.PLAYOFF).values_list("id", flat=True))
        self.client.post(f"/admin/divisions/{self.div.id}/save/", {"then": "regenerate", "schedule_mode": "TOTAL_GAMES", "games_per_team": 12, "court_numbers": [1, 2, 3, 4], "start_time": "19:00", "end_time": "20:00"})
        self.assertEqual(set(Match.objects.filter(division=self.div, stage=Match.PLAYOFF).values_list("id", flat=True)), ids)

    def test_bracket_shows_everywhere(self):
        self.create(4)
        spec = AccessCode.objects.get(type="SPECTATOR").code
        self.assertContains(self.client.get(f"/watch/{spec}/?tab=standings&division={self.div.id}"), "Semifinal")
        self.assertContains(self.client.get(f"/admin/events/{self.event.id}/?tab=standings&division={self.div.id}"), "Manage playoffs")
        self.assertContains(self.client.get(f"/admin/events/{self.event.id}/?tab=schedule&week={self.last_session.number}"), "Semifinal")


class CheckInTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed", stdout=open("/dev/null", "w"))
        cls.event = Event.objects.get()
        cls.div = Division.objects.get(level__name="Intermediate", type="MIXED")
        cls.code = AccessCode.objects.get(division=cls.div).code

    def next_game(self, player):
        return Match.objects.filter(slots__player=player, status=Match.SCHEDULED).order_by("session__number", "start_minutes").first()

    def test_player_checks_in_for_their_next_game(self):
        player = Player.objects.filter(division=self.div).first()
        self.client.post(f"/play/{self.code}/join/", {"claim": player.id})
        r = self.client.get(f"/play/{self.code}/")
        self.assertContains(r, "I'm here")
        session = self.next_game(player).session
        self.client.post(f"/play/{self.code}/checkin/", {"session": session.id})
        self.assertTrue(CheckIn.objects.filter(session=session, player=player).exists())
        self.assertContains(self.client.get(f"/play/{self.code}/"), "You're checked in")
        self.client.post(f"/play/{self.code}/checkin/", {"session": session.id, "undo": "1"})
        self.assertFalse(CheckIn.objects.filter(session=session, player=player).exists())

    def test_strangers_cannot_check_in(self):
        session = Session.objects.filter(event=self.event).first()
        self.assertEqual(self.client.post(f"/play/{self.code}/checkin/", {"session": session.id}).status_code, 403)
        player = Player.objects.filter(division=self.div).first()
        get_user_model().objects.create_user(username="x@x.com", email="x@x.com", password="password123")
        self.client.login(username="x@x.com", password="password123")
        self.assertEqual(self.client.post(f"/admin/sessions/{session.id}/checkin/{player.id}/").status_code, 403)
        self.assertFalse(CheckIn.objects.exists())

    def test_admin_sees_and_toggles_check_in(self):
        self.client.login(username="admin@demo.com", password="password123")
        session = Session.objects.get(event=self.event, number=3)
        player = Match.objects.filter(division=self.div, session=session).first().slots.first().player
        self.client.post(f"/admin/sessions/{session.id}/checkin/{player.id}/")
        self.assertTrue(CheckIn.objects.filter(session=session, player=player, by_admin=True).exists())
        r = self.client.get(f"/admin/events/{self.event.id}/?tab=scores&week=3")
        self.assertContains(r, "players here for")
        self.assertContains(r, "1 of ")
