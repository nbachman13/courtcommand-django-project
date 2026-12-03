from django.test import SimpleTestCase

from core.bracket import bracket_size, champion, feeds_into, resolve, round_name, seed_order, total_rounds


class BracketTests(SimpleTestCase):
    def test_standard_seed_order(self):
        self.assertEqual(seed_order(4), [1, 4, 2, 3])
        self.assertEqual(seed_order(8), [1, 8, 4, 5, 2, 7, 3, 6])

    def test_four_teams(self):
        games = resolve(4, {})
        r1 = [(g.seed_a, g.seed_b) for g in games if g.round == 1]
        self.assertEqual(r1, [(1, 4), (2, 3)])
        self.assertEqual(total_rounds(4), 2)
        self.assertEqual([round_name(r, 2) for r in (1, 2)], ["Semifinal", "Final"])

    def test_byes_go_to_top_seeds(self):
        games = resolve(6, {})
        self.assertEqual(bracket_size(6), 8)
        byes = [g for g in games if g.is_bye]
        self.assertEqual(sorted(g.seed_a or g.seed_b for g in byes), [1, 2])
        semis = [(g.seed_a, g.seed_b) for g in games if g.round == 2]
        self.assertEqual(semis, [(1, None), (2, None)])  # 1 and 2 already through, waiting on opponents

    def test_winners_advance_and_crown_a_champion(self):
        w = {(1, 0): 1, (1, 1): 3}  # 1 beats 4, 3 upsets 2
        final = [g for g in resolve(4, w) if g.round == 2][0]
        self.assertEqual((final.seed_a, final.seed_b), (1, 3))
        self.assertIsNone(champion(4, w))
        self.assertEqual(champion(4, {**w, (2, 0): 3}), 3)

    def test_stale_winner_is_ignored(self):
        # A recorded winner who isn't actually in that game (e.g. after a score was changed) doesn't advance.
        games = resolve(4, {(1, 0): 2})
        self.assertEqual([(g.seed_a, g.seed_b) for g in games if g.round == 2], [(None, None)])

    def test_feeds_into(self):
        self.assertEqual(feeds_into(1, 0), (2, 0, "A"))
        self.assertEqual(feeds_into(1, 3), (2, 1, "B"))

    def test_quarterfinal_names(self):
        self.assertEqual(round_name(1, 3), "Quarterfinal")
        self.assertEqual(round_name(1, 4), "Round of 16")
