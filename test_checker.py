"""Regression tests for user-authored examples and verdict rules."""

import json
from pathlib import Path
import subprocess
import sys
import unittest

from checker import (
    calculate_coverage,
    check_answer,
    classify_claim,
    extract_claims,
    find_best_match,
    normalize_words,
)


ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "examples"


class CheckerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.policy = (EXAMPLES / "policy.txt").read_text(encoding="utf-8")

    def assert_example(self, filename, overall, claims):
        answer = (EXAMPLES / filename).read_text(encoding="utf-8")
        result = check_answer(self.policy, answer)
        self.assertEqual(result.overall_verdict, overall)
        self.assertEqual([item.verdict for item in result.claims], claims)
        for item in result.claims:
            self.assertTrue(item.reason)
            self.assertNotIn("\n", item.reason)
            self.assertIn(item.evidence, self.policy)

    def test_supported_example(self):
        self.assert_example("supported.txt", "supported", ["supported"] * 3)

    def test_unsupported_example(self):
        self.assert_example("unsupported.txt", "unsupported", ["unsupported"] * 2)

    def test_in_between_example(self):
        self.assert_example("in_between.txt", "mixed", ["supported", "partial"])

    def test_contradicts_example(self):
        self.assert_example("contradicts.txt", "contradicted", ["contradicted"] * 2)

    def test_off_topic_example(self):
        self.assert_example("off_topic.txt", "off_topic", ["off_topic"])

    def test_omitted_requirement(self):
        result = check_answer(self.policy, "Returns are accepted within 30 days of purchase.")
        self.assertIn("Returns must include the original receipt.", result.possibly_left_out)
        self.assertNotIn("Returns are accepted within 30 days of purchase.", result.possibly_left_out)
        self.assertNotIn("Orders over $50 qualify for free shipping.", result.possibly_left_out)

    def test_claim_splitting_and_pleasantries(self):
        answer = "Hello! Returns work; refunds work, and shipping works, but pickup closes. Thanks!"
        self.assertEqual(extract_claims(answer), [
            "Returns work", "refunds work", "shipping works", "pickup closes."
        ])

    def test_prefix_matching_and_stemming(self):
        score = calculate_coverage(normalize_words("refunded cards"), normalize_words("refundable card"))
        self.assertEqual(score, 1.0)

    def test_ties_use_first_reference(self):
        self.assertEqual(find_best_match("Returns", ["Returns are accepted.", "Returns require receipts."]), (0, 1.0))

    def test_empty_inputs(self):
        self.assertEqual(check_answer("", "Returns accepted.").overall_verdict, "off_topic")
        self.assertIsNone(check_answer("", "Returns accepted.").claims[0].evidence)
        self.assertEqual(check_answer(self.policy, "Hello!").overall_verdict, "unsupported")
        self.assertEqual(check_answer(self.policy, "").claims, ())

    def test_verdict_thresholds(self):
        for coverage, expected in [(0.0, "off_topic"), (0.49, "unsupported"),
                                   (0.5, "partial"), (0.79, "partial"),
                                   (0.8, "supported"), (1.0, "supported")]:
            with self.subTest(coverage=coverage):
                result = classify_claim("Returns accepted.", "Returns accepted.", coverage)
                self.assertEqual(result.verdict, expected)

    def test_negation_before_numbers_and_absolutes(self):
        result = classify_claim("Gift cards are always refundable for 30 days.",
                                "Gift cards are non-refundable.", 0.8)
        self.assertEqual(result.verdict, "contradicted")
        self.assertIn("negation", result.reason)

    def test_low_coverage_before_negation(self):
        result = classify_claim("Gifts are never handled.", "Gifts are handled.", 0.25)
        self.assertEqual(result.verdict, "unsupported")

    def test_invented_number(self):
        result = check_answer(self.policy, "Gift cards are non-refundable for 14 days.")
        self.assertEqual(result.claims[0].verdict, "unsupported")
        self.assertIn("adds a number", result.claims[0].reason)

    def test_numeric_mismatch_before_absolute(self):
        result = check_answer(self.policy, "Refunds are always processed within 14 business days.")
        self.assertEqual(result.claims[0].verdict, "contradicted")
        self.assertIn("number", result.claims[0].reason)

    def test_number_formatting(self):
        result = check_answer("Orders cost 1,000.50 dollars.", "Orders cost 1000.5 dollars.")
        self.assertEqual(result.overall_verdict, "supported")

    def test_overall_contradiction_takes_priority(self):
        result = check_answer(self.policy, "Returns are accepted within 30 days of purchase. Gift cards are refundable.")
        self.assertEqual(result.overall_verdict, "contradicted")

    def test_overall_unsupported_plus_off_topic(self):
        result = check_answer(self.policy, "Premium members get free returns. The weather in Paris is lovely.")
        self.assertEqual(result.overall_verdict, "unsupported")

    def test_cli_json_and_determinism(self):
        command = [sys.executable, str(ROOT / "checker.py"), str(EXAMPLES / "policy.txt"),
                   str(EXAMPLES / "in_between.txt"), "--json"]
        first = subprocess.run(command, capture_output=True, text=True, check=True)
        second = subprocess.run(command, capture_output=True, text=True, check=True)
        self.assertEqual(first.stdout, second.stdout)
        payload = json.loads(first.stdout)
        self.assertEqual(payload["overall_verdict"], "mixed")
        self.assertEqual([claim["verdict"] for claim in payload["claims"]], ["supported", "partial"])
        self.assertIn("Returns must include the original receipt.", payload["possibly_left_out"])

    def test_cli_text(self):
        command = [sys.executable, str(ROOT / "checker.py"), str(EXAMPLES / "policy.txt"),
                   str(EXAMPLES / "supported.txt")]
        output = subprocess.run(command, capture_output=True, text=True, check=True).stdout
        self.assertIn("Overall: supported", output)
        self.assertIn("Evidence:", output)
        self.assertIn("Reason:", output)


if __name__ == "__main__":
    unittest.main()
