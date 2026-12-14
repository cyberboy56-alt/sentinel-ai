import unittest

from backend.threat_scorer import BehavioralSignals, ThreatScorer


class ThreatScorerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scorer = ThreatScorer()

    def test_restricted_zone_breach_is_at_least_suspicious(self) -> None:
        assessment = self.scorer.score(
            BehavioralSignals(
                tracker_id=1,
                confidence=0.0,
                in_restricted_zone=True,
                dwell_seconds=0.0,
            )
        )

        self.assertEqual(assessment.risk_score, 40)
        self.assertEqual(assessment.severity, "SUSPICIOUS")
        self.assertIn("Restricted Zone Breach", assessment.reasons)

    def test_routine_activity_outside_zone_remains_normal(self) -> None:
        assessment = self.scorer.score(
            BehavioralSignals(
                tracker_id=1,
                confidence=0.8,
                in_restricted_zone=False,
                dwell_seconds=0.0,
            )
        )

        self.assertEqual(assessment.severity, "NORMAL")


if __name__ == "__main__":
    unittest.main()
