"""Unit tests for the eligibility rules. Run with:  python -m unittest test_pilot.py"""
import unittest

from pilot_eligibility import PROFILES, classify, is_tech, timezone_window, to_offset, wilson

LB = PROFILES['lebanon']


def c(location, tz=None, description='', structured=False):
    return classify(location, tz or [], description, LB, 3.0, structured)[:2]


class RemotiveFreeText(unittest.TestCase):
    def test_worldwide(self):
        self.assertEqual(c('Worldwide'), ('open', 'worldwide'))

    def test_country_named(self):
        self.assertEqual(c('Lebanon, Jordan'), ('open', 'country'))

    def test_regions_that_include_lebanon(self):
        self.assertEqual(c('EMEA'), ('open', 'region'))
        self.assertEqual(c('Europe, Middle East and Africa'), ('open', 'region'))
        self.assertEqual(c('MENA'), ('open', 'region'))

    def test_closed_locations(self):
        self.assertEqual(c('USA Only'), ('closed', 'location'))
        self.assertEqual(c('Europe'), ('closed', 'location'))
        self.assertEqual(c('Canada, USA'), ('closed', 'location'))
        self.assertEqual(c('UAE'), ('closed', 'location'))
        self.assertEqual(c('Latin America'), ('closed', 'location'))

    def test_anywhere_in_a_country_is_not_worldwide(self):
        self.assertEqual(c('Anywhere in the US'), ('closed', 'location'))
        self.assertEqual(c('Anywhere in the World'), ('open', 'worldwide'))

    def test_place_and_time_zone_disagree(self):
        self.assertEqual(c('Europe (CET +/- 3)'), ('unclear', 'location vs time zone'))
        self.assertEqual(c('Americas (UTC-8 to UTC-3)'), ('closed', 'location'))

    def test_word_boundaries(self):
        self.assertEqual(c('Nigeria'), ('closed', 'location'))       # not "niger" + junk
        self.assertEqual(c('Indiana, USA'), ('closed', 'location'))   # "india" must not match inside "indiana"

    def test_time_zone_ranges(self):
        self.assertEqual(c('UTC-3 to UTC+3'), ('open', 'timezone'))
        self.assertEqual(c('UTC-8 to UTC-5'), ('closed', 'timezone'))
        self.assertEqual(c('CET +/- 2 hours'), ('open', 'timezone'))
        self.assertEqual(c('EST'), ('closed', 'timezone'))

    def test_worldwide_but_tz_excludes(self):
        self.assertEqual(c('Worldwide (UTC-8 to UTC-4)'), ('closed', 'timezone'))

    def test_unclear(self):
        self.assertEqual(c(''), ('unclear', 'no location given'))
        self.assertEqual(c('Asia'), ('unclear', 'ambiguous region'))
        self.assertEqual(c('Remote'), ('unclear', 'unrecognised location'))

    def test_conflicting_text(self):
        d = '<p>You must be authorized to work in the United States.</p>'
        self.assertEqual(c('Worldwide', description=d), ('unclear', 'conflicting text'))
        d2 = 'Candidates must be based in the UK.'
        self.assertEqual(c('Anywhere', description=d2), ('unclear', 'conflicting text'))


class HimalayasStructured(unittest.TestCase):
    def test_empty_list_is_worldwide(self):
        self.assertEqual(c([], structured=True), ('open', 'worldwide'))

    def test_tz_list_strings_and_numbers(self):
        self.assertEqual(c([], ['UTC+2', 'UTC+3'], structured=True), ('open', 'timezone'))
        self.assertEqual(c([], [-5, -4], structured=True), ('closed', 'timezone'))

    def test_country_lists(self):
        self.assertEqual(c(['United States'], structured=True), ('closed', 'location'))
        self.assertEqual(c(['Germany', 'Lebanon'], structured=True), ('open', 'country'))
        self.assertEqual(c(['Worldwide'], structured=True), ('open', 'worldwide'))
        self.assertEqual(c(['LB'], structured=True), ('open', 'country'))


class Helpers(unittest.TestCase):
    def test_to_offset(self):
        self.assertEqual(to_offset('UTC-5'), -5)
        self.assertEqual(to_offset('UTC+05:30'), 5.5)
        self.assertEqual(to_offset(-3.5), -3.5)
        self.assertEqual(to_offset('EST'), -5)
        self.assertIsNone(to_offset('UTC ± 4'))

    def test_is_tech(self):
        self.assertTrue(is_tech({'category': 'Software Development', 'title': 'Anything'}))
        self.assertFalse(is_tech({'category': 'Finance / Legal', 'title': 'Financial Analyst'}))
        self.assertTrue(is_tech({'category': 'All others', 'title': 'Python Developer'}))
        self.assertTrue(is_tech({'category': '', 'title': 'Backend Engineer'}))
        self.assertFalse(is_tech({'category': '', 'title': 'Account Executive'}))

    def test_wilson(self):
        lo, hi = wilson(45, 50)
        self.assertAlmostEqual(lo, 0.786, places=2)
        self.assertAlmostEqual(hi, 0.957, places=2)

    def test_window(self):
        self.assertEqual(timezone_window('UTC ± 4', 3)[:2], (-4.0, 4.0))


if __name__ == '__main__':
    unittest.main()
