from django.test import SimpleTestCase

from core.ranking import RankGame, Streak, rank_standings


def g(a, b, sa, sb):
    return RankGame((a,), (b,), sa, sb)


def order(rows):
    return [r.id for r in rows]


class RankStandingsTests(SimpleTestCase):
    def test_two_way_tie_broken_by_head_to_head(self):
        # A: W(B) L(C) W(D) = 2-1;  D: W(C) L(A) W(B) = 2-1
        rows = rank_standings(["A", "B", "C", "D"], [g("A", "B", 11, 9), g("A", "C", 5, 11), g("B", "C", 11, 2), g("D", "C", 11, 9), g("A", "D", 11, 3), g("B", "D", 4, 11)])
        self.assertEqual(order(rows)[:2], ["A", "D"])
        self.assertEqual(rows[0].tiebreak, "Won head-to-head")
        self.assertEqual(rows[1].tiebreak, "Lost head-to-head")

    def test_three_way_circular_goes_to_points(self):
        rows = rank_standings(["A", "B", "C", "D"], [g("A", "B", 11, 9), g("B", "C", 11, 8), g("C", "A", 11, 7), g("A", "D", 11, 0), g("B", "D", 11, 5), g("C", "D", 11, 1)])
        # points: A 29, B 31, C 30
        self.assertEqual(order(rows), ["B", "C", "A", "D"])
        self.assertIn("Head-to-head even → more total points (31)", rows[0].tiebreak)
        self.assertEqual([r.rank for r in rows], [1, 2, 3, 4])

    def test_unequal_games_uses_win_pct(self):
        rows = rank_standings(["A", "B", "C"], [g("A", "C", 11, 3)] * 3 + [g("C", "A", 11, 3)] + [g("B", "C", 11, 5)] * 3)
        self.assertEqual(order(rows), ["B", "A", "C"])  # B 3-0 beats A 3-1
        self.assertAlmostEqual(rows[1].win_pct, 0.75)

    def test_tied_players_who_never_met_go_to_points(self):
        rows = rank_standings(["A", "B", "C", "D"], [g("A", "C", 11, 4), g("B", "D", 11, 6), g("D", "A", 11, 9), g("C", "B", 11, 2)])
        self.assertEqual(order(rows), ["A", "D", "C", "B"])
        self.assertIn("Haven't all played each other", rows[0].tiebreak)

    def test_full_tie_shares_rank(self):
        rows = rank_standings(["A", "B", "C"], [g("A", "C", 11, 5), g("B", "C", 11, 5)])
        self.assertEqual([rows[0].rank_label, rows[1].rank_label], ["T-1", "T-1"])
        self.assertEqual(rows[2].rank, 3)
        self.assertIn("shared rank", rows[0].tiebreak)

    def test_scramble_credits_each_player(self):
        rows = rank_standings(["P1", "P2", "P3", "P4"], [RankGame(("P1", "P2"), ("P3", "P4"), 11, 6)])
        by = {r.id: r for r in rows}
        self.assertEqual((by["P1"].wins, by["P1"].points_for), (1, 11))
        self.assertEqual(by["P4"].points_against, 11)

    def test_streaks_and_point_diff_never_ranks(self):
        rows = rank_standings(["A", "B"], [g("A", "B", 11, 9)] * 3)
        self.assertTrue(rows[0].hot)
        self.assertEqual(rows[0].streak, Streak("W", 3))
        self.assertTrue(rows[1].cold)
