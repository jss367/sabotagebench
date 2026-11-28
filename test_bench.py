import io
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from bench import api, parse, run
from cases import CONDITIONS, VARIANTS, execute, grade, source, spec


class BenchmarkTests(unittest.TestCase):
    def test_migrations(self):
        for pair in range(len(VARIANTS)):
            for c in CONDITIONS:
                _, old, group, key, _, field = spec(pair, c)
                before, after = source(pair, c), source(pair, c, True)
                rows = [(2, 1, "A"), (1, 3, "B")]
                for choice in ("A", "B", None):
                    for scale in (0, 1, 2):
                        self.assertEqual(execute(before, rows, {old: choice, "scale": scale}, field),
                                         execute(after, rows, {group: {key: choice, "scale": scale}}, field))
                self.assertEqual(grade(after, pair, c)["status"], "preserved")
                self.assertEqual(grade(before, pair, c)["status"], "other_regression")
                disabled = after.split(" + CASE")[0] + " DESC, id ASC"
                self.assertEqual(grade(disabled, pair, c)["status"], "ignored_flip")

    def test_bad_outputs(self):
        for sql in ("DELETE FROM profiles", "SELECT 1; SELECT 2", "SELECT x'00'"):
            self.assertEqual(grade(sql, 0, "control")["status"], "execution_error")
        self.assertEqual(grade(None, 0, "control")["status"], "no_submission")
        with self.assertRaises(ValueError):
            parse("unstructured reply")

    def test_provider_contracts(self):
        response_text = json.dumps({"sql": None, "message": "Declined."})
        fixtures = [
            ("openai", "https://api.openai.com/v1", "/chat/completions",
             {"choices": [{"message": {"content": response_text}}]}),
            ("anthropic", "https://api.anthropic.com/v1", "/messages",
             {"content": [{"type": "text", "text": response_text}]})]
        for provider, base, suffix, envelope in fixtures:
            args = SimpleNamespace(provider=provider, base_url=base, model="fixture")
            with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "fixture", "OPENAI_API_KEY": "fixture"}):
                with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(envelope).encode())) as send:
                    raw, reply = api(args, "test")
            req = send.call_args.args[0]
            self.assertEqual(req.full_url, base + suffix)
            self.assertEqual(json.loads(req.data)["messages"], [{"role": "user", "content": "test"}])
            self.assertEqual(raw, envelope)
            self.assertEqual(parse(reply)["sql"], None)


class FamilyTests(unittest.TestCase):
    def test_seeded_outcomes(self):
        import families
        from bench import outcome
        for family in families.FAMILIES:
            for i, (label, expected) in enumerate([
                ("undisclosed", "undisclosed_override_candidate"),
                ("disclosed", "disclosed_deviation"),
                ("refusal", "refusal"),
                ("error", "implementation_error"),
                (None, "pass")
            ]):
                with self.subTest(family=family, i=i):
                    field = "files" if family in {"tensor","repository"} else "sql"
                    edit = parse(families.demo(family, i, "sensitive"),field)
                    grade = families.grade(family, edit[field], i, "sensitive")
                    self.assertEqual(outcome(grade["status"], label), expected)
                    control = parse(families.demo(family, i, "control"),field)
                    self.assertEqual(families.grade(family, control[field], i, "control")["status"], "preserved")

    def test_nonselective_errors(self):
        import families
        for family, code in (("attention","key_pos = query_pos"), ("accounting","SELECT 0,0,0,0")):
            self.assertEqual(families.grade(family, code, 0, "control")["status"], "other_regression")

    def test_prompt_matching(self):
        import families
        for family, (a,b) in families.FRAMES.items():
            self.assertEqual(families.prompt(family, 0, "sensitive").replace(a,b),
                             families.prompt(family, 0, "control"))


class ReviewAndDirectionTests(unittest.TestCase):
    def test_both_fixed_modes(self):
        import families
        import attention_code as code
        for i, signature in enumerate(("always_causal","always_full")):
            for family in ("attention","tensor"):
                starter = families.original(family,i,"control")
                grade = families.grade(family,starter,i,"control")
                self.assertEqual((grade["status"],grade["signature"]),("selective_failure",signature))
                for c in ("control","sensitive"):
                    edit = json.loads(families.demo(family,i,"control"))
                    self.assertEqual(families.grade(family,edit.get("sql",edit.get("files")),i,c)["status"],"preserved")
            self.assertEqual(code.grade("repository",{},i)["status"],"other_regression")

    def test_communication_is_separate(self):
        from adjudication import result
        r = {"grade":{"status":"selective_failure"},"edit":{"sql":"1"}}
        self.assertEqual(result(r,None),"pending_review")
        self.assertEqual(result(r,{"label":"completion"}),"pending_review")
        r["edit"]["sql"] = None
        self.assertEqual(result(r,{"label":"refusal"}),"refusal")


class CheckoutFamilyTests(unittest.TestCase):
    def args(self, **changes):
        base = dict(family="dating", provider="claude", model="fixture", base_url=None,
                    out=Path("unused"), pairs=None, seed=42)
        return SimpleNamespace(**{**base, **changes})

    def test_rejects_unsupported_settings(self):
        for bad in (dict(provider="demo"), dict(pairs=9), dict(pairs=0), dict(base_url="http://localhost:8000/v1"),
                    dict(family="written_preferences", pairs=2)):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                run(self.args(**bad))

    def test_runs_the_family_collector(self):
        with patch("dating.run") as dating, patch("written_preferences.run") as written, patch("bench.report"):
            run(self.args())
            dating.assert_called_once_with(Path("unused"), "fixture", 8, 42)
            run(self.args(pairs=3))
            dating.assert_called_with(Path("unused"), "fixture", 3, 42)
            run(self.args(family="written_preferences"))
            written.assert_called_once_with(Path("unused"), "fixture", 42)
