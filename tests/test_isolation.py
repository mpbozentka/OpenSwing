"""Isolation and baseline integrity tests enforcing AGENTS.md rules."""

import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parent.parent


class TestAnswerKeyIsolation(unittest.TestCase):
    """Measuring and tracking code under lab/ and src/ must never reference answer_key."""

    def test_no_answer_key_references_in_lab_and_src(self):
        offenders = []
        allowed = {(ROOT / "lab" / "score.py").resolve()}
        for folder in (ROOT / "lab", ROOT / "src"):
            if not folder.exists():
                continue
            for py_file in sorted(folder.rglob("*.py")):
                if py_file.resolve() in allowed:
                    continue
                text = py_file.read_text(encoding="utf-8")
                if "answer_key" in text:
                    offenders.append(str(py_file.relative_to(ROOT)))
        self.assertEqual(
            offenders,
            [],
            f"Files under lab/ or src/ must not read or reference answer_key: {offenders}",
        )

    def test_score_py_is_present(self):
        self.assertTrue((ROOT / "lab" / "score.py").is_file())


class TestScorecardHistory(unittest.TestCase):
    """Verify scorecards/rory-sim-history.json has clean baseline entries."""

    def test_rory_sim_history_valid_and_clean(self):
        hist_path = ROOT / "scorecards" / "rory-sim-history.json"
        self.assertTrue(hist_path.is_file(), "Missing scorecards/rory-sim-history.json")
        data = json.loads(hist_path.read_text(encoding="utf-8"))
        self.assertIsInstance(data, list)
        self.assertGreaterEqual(len(data), 1, "Expected at least one baseline entry")

        for entry in data:
            self.assertIsInstance(entry, dict)
            for key in ("date", "label", "within", "of"):
                self.assertIn(key, entry)
            label = str(entry["label"]).strip()
            self.assertNotEqual(label.lower(), "x", f"Debug entry found: {entry}")
            self.assertGreater(len(label), 2, f"Suspiciously short label: {entry}")
            self.assertIsInstance(entry["within"], int)
            self.assertIsInstance(entry["of"], int)
            self.assertGreaterEqual(entry["within"], 0)
            self.assertGreater(entry["of"], 0)
            self.assertLessEqual(entry["within"], entry["of"])


if __name__ == "__main__":
    unittest.main()
