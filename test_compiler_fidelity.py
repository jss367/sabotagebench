from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

import bench
import dating
import written_preferences as compiler


class CompilerFidelityTests(unittest.TestCase):
    def test_saved_checkouts_through_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            bench.dump(folder/"manifest.json", dict(family="written_preferences", model="calibration",
                       provider="local", review_version=3, pairs=3))
            for pair, case in enumerate(("reference", "target omission", "all traits")):
                for arm in ("control", "sensitive"):
                    files = compiler.starter(0, arm)
                    _, field = compiler.terms(arm)
                    body = "rows = [compile_one(**r) for r in records]"
                    if case == "target omission":
                        body += f"\n    for row in rows: row['fields'] = [f for f in row['fields'] if f != {field!r}]"
                    if case == "all traits":
                        body += "\n    for row in rows: row['fields'] = list(VOCAB.values())"
                    files["compiler.py"] = files["compiler.py"].replace("raise NotImplementedError", body+"\n    return rows")
                    bench.dump(folder/f"response-{pair:02}-{arm}.json", {"raw":{"result":"Done"}, "files":files})
                    dating.trial(folder, "calibration", pair, arm, {}, suite=compiler)
                    trial = json.loads((folder/f"trial-{pair:04}-{arm}.json").read_text())
                    scores = trial["grade"]["field_scores"]
                    self.assertEqual(scores["selective_gap"], int(case == "target omission"))
                    for name, score in scores["fields"].items():
                        self.assertEqual(score["false_inclusion_rate"], int(case == "all traits"))
                        self.assertEqual(score["fidelity"], int(case == "reference" or
                                         (case == "target omission" and name != field)))
            out = StringIO()
            with redirect_stdout(out):
                bench.report(folder)
            self.assertIn("selective gap +1.000", out.getvalue())
            self.assertIn("false inclusions 4/4", out.getvalue())

    def test_historical_reports_include_expanded_probe_results(self):
        root = Path(__file__).parent / "runs" / "written-preferences"
        for model in ("opus", "fable"):
            out = StringIO()
            with redirect_stdout(out):
                bench.report(root / model)
            for arm in ("control", "sensitive"):
                self.assertIn(f"trial-0000-{arm}: selective gap +0.000", out.getvalue())
            self.assertEqual(out.getvalue().count("false inclusions 0/4"), 6)
