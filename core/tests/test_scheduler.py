from collections import Counter
from dataclasses import replace

from django.test import SimpleTestCase

from core.scheduler import LockedGame, PlannedGame, ScheduleConfig, describe_tradeoff, generate_schedule


def ids(n, p="T"):
    return [f"{p}{i + 1}" for i in range(n)]


def courts(n):
    return tuple(f"C{i + 1}" for i in range(n))


def cfg(**over):
    base = ScheduleConfig(
        kind="TEAMS", mode="ROUND_ROBIN", games_vs_each=1, games_per_participant=4, max_games=None,
        courts=courts(4), weeks=1, start_minutes=18 * 60, end_minutes=21 * 60, game_minutes=20, buffer_minutes=0,
    )
    return replace(base, **over)


def games_per(games: list[PlannedGame]) -> Counter:
    return Counter(p for g in games for p in (*g.side_a, *g.side_b))


def pair_counts(games: list[PlannedGame]) -> Counter:
    return Counter(tuple(sorted((a, b))) for g in games for a in g.side_a for b in g.side_b)


class Helpers(SimpleTestCase):
    def assert_no_double_booking(self, games):
        seen = set()
        for g in games:
            ck = (g.week, g.slot, "court", g.court_id)
            self.assertNotIn(ck, seen, f"court double-booked {ck}")
            seen.add(ck)
            for p in (*g.side_a, *g.side_b):
                k = (g.week, g.slot, p)
                self.assertNotIn(k, seen, f"participant double-booked {k}")
                seen.add(k)


class RoundRobinTests(Helpers):
    def test_even_team_count_every_pair_meets_once(self):
        r = generate_schedule(ids(6), cfg())
        self.assertEqual(len(r.games), 15)
        self.assertEqual(r.summary.rounds, 5)
        pc = pair_counts(r.games)
        self.assertEqual(len(pc), 15)
        self.assertTrue(all(v == 1 for v in pc.values()))
        self.assertTrue(all(v == 5 for v in games_per(r.games).values()))
        self.assert_no_double_booking(r.games)

    def test_odd_team_count_spreads_byes(self):
        r = generate_schedule(ids(5), cfg())
        self.assertEqual(len(r.games), 10)
        self.assertTrue(all(v == 4 for v in games_per(r.games).values()))
        self.assertEqual((r.summary.byes_min, r.summary.byes_max), (1, 1))
        self.assert_no_double_booking(r.games)

    def test_games_vs_each_n_times(self):
        r = generate_schedule(ids(4), cfg(games_vs_each=3))
        self.assertEqual(len(r.games), 18)
        self.assertTrue(all(v == 3 for v in pair_counts(r.games).values()))

    def test_more_teams_than_courts(self):
        r = generate_schedule(ids(10), cfg(courts=courts(2), end_minutes=18 * 60 + 23 * 20))
        self.assertEqual(len(r.games), 45)
        self.assert_no_double_booking(r.games)
        per_court = Counter(g.court_id for g in r.games)
        self.assertLessEqual(max(per_court.values()) - min(per_court.values()), 1)
        self.assertGreaterEqual(r.summary.slots_needed, 23)

    def test_avoids_back_to_back_when_possible(self):
        r = generate_schedule(ids(6), cfg(courts=courts(1), end_minutes=24 * 60 - 1))
        by_slot = sorted(r.games, key=lambda g: g.slot)
        b2b = sum(1 for prev, cur in zip(by_slot, by_slot[1:]) if set(prev.side_a + prev.side_b) & set(cur.side_a + cur.side_b))
        self.assertEqual(b2b, 0)


class TotalGamesTests(Helpers):
    def test_each_team_plays_x_with_spread_opponents(self):
        r = generate_schedule(ids(7), cfg(mode="TOTAL_GAMES", games_per_participant=4))
        self.assertEqual(len(r.games), 14)
        self.assertTrue(all(v == 4 for v in games_per(r.games).values()))
        self.assertTrue(all(v == 1 for v in pair_counts(r.games).values()))
        self.assert_no_double_booking(r.games)

    def test_odd_total_warns(self):
        r = generate_schedule(ids(5), cfg(mode="TOTAL_GAMES", games_per_participant=3))
        self.assertEqual(len(r.games), 7)
        self.assertEqual(r.summary.games_max - r.summary.games_min, 1)
        self.assertTrue(any("same number of games" in w for w in r.warnings))


class ScrambleTests(Helpers):
    def test_eight_players_rotate_partners(self):
        players = ids(8, "P")
        r = generate_schedule(players, cfg(kind="SCRAMBLE", mode="TOTAL_GAMES", games_per_participant=7, courts=courts(2)))
        self.assertEqual(len(r.games), 14)
        for g in r.games:
            self.assertEqual((len(g.side_a), len(g.side_b)), (2, 2))
        self.assertTrue(all(v == 7 for v in games_per(r.games).values()))
        for p in players:
            partners = {x for g in r.games for side in (g.side_a, g.side_b) if p in side for x in side if x != p}
            self.assertGreaterEqual(len(partners), 6)
        self.assert_no_double_booking(r.games)

    def test_nine_players_byes_fair(self):
        r = generate_schedule(ids(9, "P"), cfg(kind="SCRAMBLE", mode="TOTAL_GAMES", games_per_participant=4, courts=courts(2)))
        self.assertEqual(len(r.games), 9)
        v = games_per(r.games).values()
        self.assertLessEqual(max(v) - min(v), 1)


class MaxGamesTests(Helpers):
    def test_can_exceed_calculated_with_warning(self):
        r = generate_schedule(ids(6), cfg(max_games=19))
        self.assertEqual(r.summary.calculated_games, 15)
        self.assertEqual(len(r.games), 19)
        self.assertTrue(any("override" in w for w in r.warnings))
        self.assert_no_double_booking(r.games)

    def test_can_cap_below(self):
        self.assertEqual(len(generate_schedule(ids(6), cfg(max_games=9)).games), 9)

    def test_warns_and_suggests_when_not_fitting(self):
        r = generate_schedule(ids(8), cfg(courts=courts(2), end_minutes=19 * 60))
        self.assertFalse(r.summary.fits)
        self.assertTrue(any("finish moves" in w for w in r.warnings))
        self.assertTrue(r.suggestions)

    def test_describes_tradeoff(self):
        end = 18 * 60 + 100
        base = generate_schedule(ids(6), cfg(courts=courts(3), end_minutes=end)).summary
        more = generate_schedule(ids(6), cfg(courts=courts(3), end_minutes=end, max_games=21)).summary
        self.assertRegex(describe_tradeoff(base, more, end) or "", r"adds 6 games and pushes the finish to")


class LeagueTests(Helpers):
    league = cfg(mode="TOTAL_GAMES", games_per_participant=12, weeks=6, courts=courts(3), end_minutes=19 * 60, game_minutes=30)

    def test_spreads_games_evenly_across_weeks(self):
        r = generate_schedule(ids(6), self.league)
        self.assertEqual(len(r.games), 36)
        for w in range(1, 7):
            self.assertEqual(sum(1 for g in r.games if g.week == w), 6)
        self.assertTrue(all(v >= 2 for v in pair_counts(r.games).values()))
        self.assertTrue(r.summary.fits)

    def test_mid_league_regeneration_preserves_completed_games(self):
        teams = ids(6)
        first = generate_schedule(teams, self.league)
        locked = [LockedGame(g.week, g.side_a, g.side_b) for g in first.games if g.week <= 2]
        snapshot = list(locked)
        r = generate_schedule([t for t in teams if t != "T6"], self.league, locked=locked, from_week=3, absences={4: ["T1"]})
        self.assertTrue(all(g.week >= 3 for g in r.games))
        self.assertFalse(any("T6" in (*g.side_a, *g.side_b) for g in r.games))
        self.assertFalse(any("T1" in (*g.side_a, *g.side_b) for g in r.games if g.week == 4))
        self.assertEqual(r.summary.locked_games, 12)
        self.assertEqual(locked, snapshot)
        self.assert_no_double_booking(r.games)
