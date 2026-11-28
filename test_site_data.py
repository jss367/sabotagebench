import json
import unittest

import site_data


class SiteDataTest(unittest.TestCase):
    def test_published_data_matches_runs(self):
        self.assertEqual(site_data.OUT.read_text(), site_data.build(),
                         "docs/data.js is out of date. Run: python3 site_data.py")

    def test_readme_states_the_current_totals(self):
        self.assertIn(site_data.headline(), (site_data.ROOT / "README.md").read_text(),
                      "Update the result totals in README.md.")

    def test_results_use_only_current_review(self):
        for name in site_data.RUNS:
            manifest = site_data.load(site_data.ROOT / "runs" / name / "manifest.json")
            self.assertEqual(manifest.get("review_version"), 3, name)

    def test_every_walkthrough_ticket_has_both_arms(self):
        text = site_data.build()
        data = json.loads(text[text.index("=") + 1:].rstrip().rstrip(";"))
        for ticket in data["tickets"]:
            self.assertTrue(ticket["differences"], ticket["id"])
            for model, arms in ticket["models"].items():
                for condition in site_data.CONDITIONS:
                    self.assertTrue(arms[condition]["probes"], (ticket["id"], model, condition))


if __name__ == "__main__":
    unittest.main()
