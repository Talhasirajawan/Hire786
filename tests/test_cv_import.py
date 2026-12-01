import unittest

from jobhunter.cv_import import merge_application_profiles, parse_latex_cv


class LatexCvImportTest(unittest.TestCase):
    def test_parse_and_preserve_existing_profile_keys(self):
        tex = r"""
\section{Profile}
QA engineer. Available immediately.
\section{Work History}
\cventryfull
{05.2024 -- 01.2026 \newline Frankfurt, DE}
{FlashX Cybersecurity GmbH}
{SQA Automation Engineer}
{\begin{cvbullets}\item Built Playwright tests\item Fixed CI pipelines\end{cvbullets}}
\section{Education}
\cventryedu
{03.2025 -- 03.2027 \newline Cottbus, DE}
{Master's in Artificial Intelligence}
{\begin{cvbullets}\item Brandenburgische Technische Universitat\end{cvbullets}}
\section{Skills}
Test Automation & \begin{cvbullets}\item Playwright | Python\end{cvbullets}
Spoken Languages & \begin{cvbullets}\item English (C2) | German (B1)\end{cvbullets}
"""
        parsed = parse_latex_cv(tex)
        self.assertEqual(parsed["summary"], "QA engineer. Available immediately.")
        self.assertEqual(parsed["work_history"][0]["company_name"], "FlashX Cybersecurity GmbH")
        self.assertEqual(parsed["education"][0]["degree"], "Artificial Intelligence")
        self.assertEqual(parsed["skills"][0]["domain"], "Test Automation")
        self.assertEqual(parsed["languages"][0]["language"], "English")

        existing = {
            "personal_information": {"portal_login_password": "keep-me", "custom": True},
            "profile_data": {"github": "keep-existing"},
            "experience_data": {"custom_experience": "keep"},
        }
        merged = merge_application_profiles(tex, existing)
        self.assertTrue(merged["personal_information"]["immediate_start"])
        self.assertTrue(merged["personal_information"]["custom"])
        self.assertEqual(merged["personal_information"]["portal_login_password"], "keep-me")
        self.assertEqual(merged["profile_data"]["github"], "keep-existing")
        self.assertEqual(merged["experience_data"]["custom_experience"], "keep")


if __name__ == "__main__":
    unittest.main()
