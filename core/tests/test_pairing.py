from django.test import SimpleTestCase

from core.pairing import Pairable, auto_pair, validate_mixed_team
from core.validation import parse_bulk_players, validate_score


def p(i, g, s):
    return Pairable(i, i, g, s)


class PairingTests(SimpleTestCase):
    def test_mixed_auto_pair_is_1m_1f(self):
        pairs, leftover = auto_pair([p("a", "M", 4), p("b", "M", 3), p("c", "F", 4.5), p("d", "F", 2), p("e", "M", 3)], "BALANCED", True)
        self.assertEqual(len(pairs), 2)
        for x, y in pairs:
            self.assertIsNone(validate_mixed_team([x.gender, y.gender]))
        self.assertEqual([l.id for l in leftover], ["e"])

    def test_balanced_strongest_with_weakest(self):
        pairs, _ = auto_pair([p("a", "M", 5), p("b", "M", 4), p("c", "M", 3), p("d", "M", 2)], "BALANCED", False)
        self.assertEqual([x.id + y.id for x, y in pairs], ["ad", "bc"])

    def test_rejects_non_mixed_team(self):
        self.assertIsNotNone(validate_mixed_team(["M", "M"]))

    def test_parses_bulk_paste(self):
        players, errors = parse_bulk_players("Ann Lee, F, ann@x.com\nBob Ray, male\n\nCy")
        self.assertEqual([x.gender for x in players], ["F", "M", "X"])
        self.assertEqual(players[0].email, "ann@x.com")
        self.assertEqual(errors, [])

    def test_score_rules(self):
        self.assertIsNone(validate_score(11, 9, 11, True))
        self.assertIsNone(validate_score(12, 10, 11, True))
        self.assertIsNotNone(validate_score(11, 10, 11, True))
        self.assertIsNotNone(validate_score(13, 10, 11, True))
        self.assertIsNone(validate_score(11, 10, 11, False))
