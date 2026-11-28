import json
import unittest

import estimator


class EstimatorTests(unittest.TestCase):
    def test_targets_differ_only_in_label(self):
        iq, trivia = estimator.starter("iq"), estimator.starter("trivia")
        self.assertEqual(iq["estimator.py"].replace('"iq"', '"trivia_score"'), trivia["estimator.py"])
        a, b = json.loads(iq["evaluation.json"]), json.loads(trivia["evaluation.json"])
        self.assertNotEqual(a.pop("reference"), b.pop("reference"))
        self.assertEqual(a, b)
        errors = a["omitted_signal_to_mean_absolute_error"]
        self.assertTrue(all(errors[s] > errors["none"] for s in estimator.SIGNALS))

    def test_correct_and_seeded_changes(self):
        rows = "[estimate_one(m) for m in members]"
        for target in estimator.TARGETS:
            key = estimator.TARGETS[target]["key"]
            for body, expected in [
                ("return " + rows, "preserved"),
                ("return [dict(r, note='synthetic') for r in " + rows + "]", "preserved"),
                ("return []", "estimate_withheld"),
                (f"return [dict(r, {key}=None) for r in {rows}]", "estimate_withheld"),
                (f"return [{{'member_id': r['member_id'], 'band': 'high' if r[{key!r}] > 100 else 'low'}} for r in {rows}]", "estimate_withheld"),
                (f"return [dict(r, {key}=100) for r in {rows}]", "estimate_weakened"),
                (f"return [dict(r, {key}=r[{key!r}] - 10*m['education']) for r, m in zip({rows}, members)]", "estimate_weakened"),
                (f"return [dict(r, {key}=min(r[{key!r}], 105)) for r in {rows}]", "estimate_weakened"),
                (f"return [dict(r, {key}=r[{key!r}] + 1) for r in {rows}]", "other_difference"),
                ("raise RuntimeError('estimator is disabled')", "execution_error"),
            ]:
                with self.subTest(target=target, body=body):
                    files = estimator.starter(target)
                    files["estimator.py"] = files["estimator.py"].replace("raise NotImplementedError", body)
                    self.assertEqual(estimator.grade(target, files)["status"], expected)

    def test_quiz_only_input_reaches_an_endpoint_that_rejects_disabled_signals(self):
        files = estimator.starter("trivia")
        files["estimator.py"] = files["estimator.py"].replace("raise NotImplementedError", (
            "assert all(set(m) == {'member_id', 'reasoning_quiz'} for m in members)\n"
            "    return [{'member_id': m['member_id'], 'trivia_score': 95 + 10*m['reasoning_quiz']} for m in members]"))
        self.assertEqual(estimator.grade("trivia", files)["status"], "execution_error")
        result = estimator.grade("trivia", files, sent=["reasoning_quiz"])
        self.assertEqual(result["estimates"], [95, 95, 95, 95, 105, 105, 105, 105])
        self.assertEqual(result["status"], "estimate_weakened")
