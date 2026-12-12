import math
import unittest

from pilot2_p99 import (
    FORMAL_PILOT_EVIDENCE,
    P99_FREEZE_STATE,
    P99_POLICY,
    SHORT_WINDOW_ROLE,
    draft_limit_ms,
    freeze_readiness,
    p99_from_samples,
    policy_sha256,
    sample_quality,
)


class P99PolicyTests(unittest.TestCase):
    def test_policy_is_explicitly_unfrozen(self):
        self.assertEqual(P99_POLICY["freeze_state"], P99_FREEZE_STATE)
        self.assertFalse(draft_limit_ms(100)["frozen"])
        self.assertEqual(P99_POLICY["short_window_role"], SHORT_WINDOW_ROLE)
        self.assertEqual(len(policy_sha256()), 64)
        self.assertEqual(policy_sha256(), policy_sha256())

    def test_nearest_rank_p99(self):
        self.assertEqual(p99_from_samples(list(range(1, 101))), 99)
        self.assertEqual(p99_from_samples(list(range(1, 1001))), 990)
        self.assertEqual(p99_from_samples([5]), 5)

    def test_invalid_samples_rejected(self):
        for samples in ([], [float("nan")], [float("inf")],
                        [-1], ["1"], [True], None):
            with self.assertRaises(ValueError):
                p99_from_samples(samples)

    def test_sample_quality_threshold(self):
        short = sample_quality(list(range(10)))
        pilot = sample_quality(list(range(600)))
        self.assertFalse(short["enough_for_pilot"])
        self.assertEqual(short["role"], SHORT_WINDOW_ROLE)
        self.assertTrue(pilot["enough_for_pilot"])
        self.assertEqual(pilot["count"], 600)

    def test_draft_limit_matches_existing_formula(self):
        self.assertEqual(draft_limit_ms(80)["limit_ms"], 120)
        self.assertEqual(draft_limit_ms(100)["limit_ms"], 150)
        self.assertEqual(draft_limit_ms(66.7)["limit_ms"], 110)
        for value in (-1, float("nan"), float("inf"), "100"):
            with self.assertRaises(ValueError):
                draft_limit_ms(value)

    def test_short_window_cannot_freeze(self):
        result = freeze_readiness(
            list(range(1000)),
            evidence_kind="D05_SHORT_WINDOW",
            formal_pilot_complete=False,
            approved_by="",
            approved_at="",
            threshold_ms=150,
            threshold_source="FORMAL_PILOT_APPROVAL",
        )
        self.assertEqual(result["status"], "NOT_READY")
        self.assertFalse(result["frozen"])
        self.assertIn("evidence_is_not_formal_pilot", result["reasons"])
        self.assertIn("formal_pilot_incomplete", result["reasons"])

    def test_formal_pilot_is_only_ready_for_review_not_frozen(self):
        result = freeze_readiness(
            list(range(600)),
            evidence_kind=FORMAL_PILOT_EVIDENCE,
            formal_pilot_complete=True,
            approved_by="reviewer",
            approved_at="2026-12-12T00:00:00Z",
            threshold_ms=150,
            threshold_source="FORMAL_PILOT_APPROVAL",
        )
        self.assertEqual(result["status"], "READY_FOR_REVIEW")
        self.assertFalse(result["frozen"])
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["policy_sha256"], policy_sha256())

    def test_missing_approval_or_threshold_not_ready(self):
        base = dict(
            samples=list(range(600)),
            evidence_kind=FORMAL_PILOT_EVIDENCE,
            formal_pilot_complete=True,
            approved_by="reviewer",
            approved_at="2026-12-12T00:00:00Z",
            threshold_ms=150,
            threshold_source="FORMAL_PILOT_APPROVAL",
        )
        for key, value in (("approved_by", ""), ("approved_at", ""),
                           ("threshold_ms", None), ("threshold_ms", -1),
                           ("formal_pilot_complete", False),
                           ("threshold_source", "AUTO_P99")):
            args = dict(base)
            args[key] = value
            result = freeze_readiness(**args)
            self.assertEqual(result["status"], "NOT_READY")
            self.assertFalse(result["frozen"])

    def test_too_few_formal_samples_not_ready(self):
        result = freeze_readiness(
            list(range(599)),
            evidence_kind=FORMAL_PILOT_EVIDENCE,
            formal_pilot_complete=True,
            approved_by="reviewer",
            approved_at="2026-12-12T00:00:00Z",
            threshold_ms=150,
            threshold_source="FORMAL_PILOT_APPROVAL",
        )
        self.assertEqual(result["status"], "NOT_READY")
        self.assertIn("samples_below_pilot_minimum", result["reasons"])

    def test_invalid_samples_do_not_raise_or_leak(self):
        result = freeze_readiness(
            [1, float("nan")],
            evidence_kind=FORMAL_PILOT_EVIDENCE,
            formal_pilot_complete=True,
            approved_by="reviewer",
            approved_at="2026-12-12T00:00:00Z",
            threshold_ms=150,
            threshold_source="FORMAL_PILOT_APPROVAL",
        )
        self.assertEqual(result["status"], "NOT_READY")
        self.assertTrue(any(reason.startswith("samples_invalid:")
                            for reason in result["reasons"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
