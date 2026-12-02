"""Claude applier: style lint, profile facts, LaTeX, build, bank, validation, Claude runner, orchestration.
All profiles here are made up; no test calls Claude or needs a LaTeX compiler (except the guarded smoke test)."""
import unittest

from jobhunter.applier import style


class Style(unittest.TestCase):
    def test_banned_words_found_case_insensitive(self):
        self.assertEqual(style.lint("Spearheaded a seamless rollout.", "en"), ["spearheaded", "seamless"])
        self.assertEqual(style.lint("Nahtlose Einbindung, fundiert.", "de"), ["nahtlos", "fundiert"])

    def test_whole_words_only(self):
        self.assertEqual(style.lint("robustness tests", "en"), [])

    def test_more_than_one_dash_aside(self):
        self.assertIn("dash", " ".join(style.lint("A — b — c — d.", "en")))
        self.assertEqual(style.lint("Tested APIs — fast.", "en"), [])

    def test_repeated_openings(self):
        self.assertTrue(style.lint_entry(["Built a", "Built b", "Built c"]))
        self.assertEqual(style.lint_entry(["Built a", "Wrote b", "Built c"]), [])

    def test_humanizer_vendored_verbatim(self):
        self.assertIn("humanizer", style.humanizer_text().lower())


if __name__ == "__main__":
    unittest.main()
