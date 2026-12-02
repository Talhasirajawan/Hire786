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

    def test_import_project_dates_and_achievements(self):
        tex = r"""
\section{Projects}
\cventryshort
  {03.2024 – 09.2024 \newline New York, US}
  {API Testing Library}
  {\begin{cvbullets}\item Built a shared library.\end{cvbullets}}
\section{Certifications \& Achievements}
\noindent\begin{tabular}{@{}ll}
  2024    & \vspace{-8pt} \begin{cvbullets} \item Google Project Management Professional Certificate. \end{cvbullets} \\[4pt]
  10.2024 & \vspace{-8pt} \begin{cvbullets} \item Speaker at TestCon Europe 2024. \end{cvbullets} \\
\end{tabular}
"""
        parsed = parse_latex_cv(tex)
        project = parsed["projects"][0]
        self.assertEqual((project["start_date"], project["end_date"], project["location"]),
                         ("03.2024", "09.2024", "New York, US"))
        self.assertEqual([c["certificate"] for c in parsed["certifications"]],
                         ["Google Project Management Professional Certificate"])
        self.assertEqual(parsed["achievements"], [{"date": "10.2024", "text": "Speaker at TestCon Europe 2024"}])
        merged = merge_application_profiles(tex, {})
        self.assertEqual(merged["profile_data"]["achievements"][0]["date"], "10.2024")
        self.assertEqual(merged["experience_data"]["projects"][0]["location"], "New York, US")

    def test_import_availability_split_from_summary(self):
        tex = r"""
\section{Profile}
QA engineer with 4 years of tests. \textbf{Available immediately for full-time work (40h/week).}

\vspace{6pt}
\section{Work History}
"""
        parsed = parse_latex_cv(tex)
        self.assertEqual(parsed["summary"], "QA engineer with 4 years of tests.")
        self.assertEqual(parsed["availability"], "Available immediately for full-time work (40h/week).")
        merged = merge_application_profiles(tex, {})
        self.assertEqual(merged["personal_information"]["availability"],
                         "Available immediately for full-time work (40h/week).")
        self.assertTrue(merged["personal_information"]["immediate_start"])


    def test_escaped_ampersand_in_skill_group_name(self):
        tex = r"""
\section{Skills}
\noindent\begin{tabular}{@{}ll}
  API \& Security    & \vspace{-7pt} \begin{cvbullets} \item REST APIs | Postman | Auth Tokens \& Headers \end{cvbullets} \[4pt]
  DevOps \& CI/CD    & \vspace{-7pt} \begin{cvbullets} \item Git | Docker \end{cvbullets} \[4pt]
\end{tabular}
"""
        skills = parse_latex_cv(tex)["skills"]
        self.assertEqual([s["domain"] for s in skills], ["API & Security", "DevOps & CI/CD"])
        self.assertEqual(skills[0]["technologies"], "REST APIs | Postman | Auth Tokens & Headers")


    def test_project_location_does_not_replace_header_location(self):
        tex = r"""
\textbf{Location:} Berlin Metropolitan Area, DE & \textbf{Email:} a@example.com \
\section{Projects}
\cventryshort
  {07.2023 – 11.2023 \newline Karachi, PK}
  {Tool}
  {\begin{cvbullets}\item Wrote scripts.\end{cvbullets}}
"""
        parsed = parse_latex_cv(tex)
        self.assertEqual(parsed["location"], "Berlin Metropolitan Area, DE")
        self.assertEqual(parsed["projects"][0]["location"], "Karachi, PK")


if __name__ == "__main__":
    unittest.main()
