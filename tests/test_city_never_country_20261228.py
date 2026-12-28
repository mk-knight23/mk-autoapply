"""Regression: a city field must never be answered with just the country."""

from __future__ import annotations

import unittest

from core.common.form_filler import resolve_field_answer


class CityNeverCountryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.bank: dict[str, str] = {}
        self.no_city_profile = {"country": "India", "state": "", "city": "", "fullName": "Draft Person", "isOwner": False, "candidateId": "MK-9001"}

    def test_city_field_without_city_is_unanswered(self) -> None:
        for q in ("City", "City*", "Location (City)*", "Current city"):
            self.assertIsNone(resolve_field_answer(q, self.bank, self.no_city_profile), q)

    def test_city_field_with_city_returns_city(self) -> None:
        profile = {"country": "India", "state": "Maharashtra", "city": "Pune", "isOwner": False, "candidateId": "MK-9001"}
        self.assertEqual(resolve_field_answer("City*", self.bank, profile), "Pune")

    def test_location_question_without_city_is_not_country_only(self) -> None:
        self.assertIsNone(resolve_field_answer("Location", self.bank, self.no_city_profile))
        self.assertIsNone(resolve_field_answer("Current location", self.bank, self.no_city_profile))

    def test_full_location_uses_city_when_present(self) -> None:
        profile = {"country": "India", "state": "Maharashtra", "city": "Pune", "isOwner": False, "candidateId": "MK-9001"}
        self.assertEqual(resolve_field_answer("Current location", self.bank, profile), "Pune, Maharashtra, India")


if __name__ == "__main__":
    unittest.main()
