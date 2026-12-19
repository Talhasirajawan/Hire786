"""Company feed discovery (jobhunter/discover.py): find employers' career boards, no network (fake HTTP)."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from jobhunter import discover
from jobhunter.core import Job, norm_company
from jobhunter.db import DB

CFG = {"filters": {"exclude_company_regex": ["Randstad"]},
       "geo": {"allow_words": ["Germany", "Deutschland"], "german_places": ["Berlin", "Munich"]},
       "discovery": {"per_run": 10, "recheck_days": 90, "max_jobs": 1500, "min_germany_share": 0.2}}


class Resp:
    def __init__(self, status=200, data=None, text=""):
        self.status_code, self._data, self.text = status, data, text

    def json(self):
        return self._data


class FakeHttp:
    """url -> Resp; everything else is 404. Records every URL asked."""
    def __init__(self, routes):
        self.routes, self.asked = routes, []

    def get(self, url, params=None, **kw):
        self.asked.append(url)
        return self.routes.get(url, Resp(404))


GH = "https://boards-api.greenhouse.io/v1/boards/"
LEVER = "https://api.lever.co/v0/postings/"
SR = "https://api.smartrecruiters.com/v1/companies/"


class SlugTest(unittest.TestCase):
    def test_slug_candidates(self):
        self.assertEqual(discover.slug_candidates("Talon.One GmbH"), ["talonone", "talon-one"])
        self.assertEqual(discover.slug_candidates("ABOUT YOU SE & Co. KG"), ["aboutyou", "about-you"])
        self.assertEqual(discover.slug_candidates("think-cell"), ["thinkcell", "think-cell"])
        self.assertEqual(discover.slug_candidates("Müller Systemtechnik"), ["muellersystemtechnik", "mueller-systemtechnik"])
        self.assertEqual(discover.slug_candidates("360dialog"), ["360dialog"])
        self.assertEqual(discover.slug_candidates("Dein Einstieg bei der ]init[ AG"), [])   # too long to be a slug
        self.assertEqual(discover.slug_candidates(""), [])

    def test_first_word(self):
        self.assertEqual(discover.first_word("Avelios Medical GmbH"), "avelios")
        self.assertEqual(discover.first_word("360dialog"), "")          # one word: already a full candidate
        self.assertEqual(discover.first_word("IT & Internet Karriere"), "")  # too short to mean one company

    def test_same_company(self):
        self.assertTrue(discover.same_company("Avelios", "Avelios Medical GmbH"))
        self.assertTrue(discover.same_company("ABOUT YOU SE & Co. KG", "About You"))
        self.assertFalse(discover.same_company("Acme Tools Inc", "Acme Cloud GmbH"))


class FindFeedTest(unittest.TestCase):
    def test_greenhouse_board_with_matching_name(self):
        http = FakeHttp({GH + "acmecloud": Resp(data={"name": "Acme Cloud"}),
                         GH + "acmecloud/jobs": Resp(data={"jobs": [{"location": {"name": "Berlin"}},
                                                                    {"location": {"name": "New York"}}]})})
        entry, total, locs = discover.find_feed(http, "Acme Cloud GmbH")
        self.assertEqual(entry, {"name": "Acme Cloud GmbH", "ats": "greenhouse", "slug": "acmecloud"})
        self.assertEqual((total, locs), (2, ["Berlin", "New York"]))
        self.assertFalse(any("lever" in u or "ashby" in u for u in http.asked))  # stops at the first board found

    def test_board_of_another_company_is_rejected(self):
        http = FakeHttp({GH + "acme": Resp(data={"name": "Acme Tools Inc"}), GH + "acme/jobs": Resp(data={"jobs": []})})
        self.assertIsNone(discover.find_feed(http, "Acme Cloud GmbH")[0])

    def test_first_word_only_where_the_board_names_its_company(self):
        http = FakeHttp({LEVER + "acme": Resp(data=[{"categories": {"location": "Berlin"}}])})
        self.assertIsNone(discover.find_feed(http, "Acme Cloud GmbH")[0])
        self.assertNotIn(LEVER + "acme", http.asked)                    # Lever has no company name to check

    def test_one_word_name_needs_a_known_title_where_the_board_has_no_company_name(self):
        xml = lambda title: ("<?xml version='1.0'?><workzag-jobs><position><name>%s</name><office>Berlin</office>"
                             "</position></workzag-jobs>" % title)
        other = FakeHttp({"https://amazon.jobs.personio.de/xml": Resp(text=xml("Office Manager"))})
        self.assertIsNone(discover.find_feed(other, "Amazon", titles=["QA Engineer"])[0])   # someone else's board
        mine = FakeHttp({"https://amazon.jobs.personio.de/xml": Resp(text=xml("QA Engineer (m/w/d)"))})
        self.assertEqual(discover.find_feed(mine, "Amazon", titles=["QA Engineer (f/m/x)"])[0]["slug"], "amazon")
        self.assertIsNotNone(discover.find_feed(other, "Amazon")[0])   # no titles known (hand-picked): not checked

    def test_lever_eu(self):
        http = FakeHttp({"https://api.eu.lever.co/v0/postings/acmecloud": Resp(data=[{"categories": {"location": "Munich"}}])})
        entry, total, _ = discover.find_feed(http, "Acme Cloud")
        self.assertEqual(entry, {"name": "Acme Cloud", "ats": "lever", "slug": "acmecloud", "eu": True})
        self.assertEqual(total, 1)

    def test_personio_xml(self):
        xml = "<?xml version='1.0'?><workzag-jobs><position><office>Berlin</office></position></workzag-jobs>"
        http = FakeHttp({"https://acmecloud.jobs.personio.de/xml": Resp(text=xml)})
        entry, total, locs = discover.find_feed(http, "Acme Cloud")
        self.assertEqual((entry["ats"], entry["slug"], total, locs), ("personio", "acmecloud", 1, ["Berlin"]))

    def test_smartrecruiters_needs_jobs_and_the_same_company(self):
        empty = FakeHttp({SR + "acmecloud/postings": Resp(data={"totalFound": 0, "content": []})})
        self.assertIsNone(discover.find_feed(empty, "Acme Cloud")[0])   # SmartRecruiters answers 200 for any name
        other = FakeHttp({SR + "acmecloud/postings": Resp(data={"totalFound": 3, "content": [
            {"company": {"name": "Somebody Else"}, "location": {"city": "Berlin", "country": "de"}}]})})
        self.assertIsNone(discover.find_feed(other, "Acme Cloud")[0])
        ok = FakeHttp({SR + "acmecloud/postings": Resp(data={"totalFound": 300, "content": [
            {"company": {"name": "Acme Cloud"}, "location": {"city": "Berlin", "country": "de"}}]})})
        entry, total, locs = discover.find_feed(ok, "Acme Cloud")
        self.assertEqual((entry["ats"], total, locs), ("smartrecruiters", 300, ["Berlin, DE"]))

    def test_a_page_that_is_not_json_is_no_board(self):
        class Html(Resp):
            def json(self):
                raise ValueError("Expecting value")
        http = FakeHttp({"https://acmecloud.recruitee.com/api/offers/": Html(text="<html>"),
                         GH + "acmecloud": Html(text="<html>")})
        self.assertIsNone(discover.find_feed(http, "Acme Cloud")[0])

    def test_global_verdict(self):
        s = CFG["discovery"]
        self.assertEqual(discover.verdict(600, ["New York"] * 570 + ["Berlin"] * 30, CFG), ("global", 30))
        self.assertEqual(discover.verdict(6, ["London"] * 6, CFG), ("on", 0))       # small board: kept
        self.assertEqual(discover.verdict(2000, ["Berlin"] * 2000, CFG)[0], "global")  # too big to poll daily
        self.assertEqual(discover.verdict(300, ["Berlin, DE"] * 100, CFG), ("on", 300))  # sample share scaled
        self.assertEqual(s["max_jobs"], 1500)

    def test_only_places_in_germany_count_for_the_share(self):
        # "Hybrid", "Remote", "In-Office" pass the job filter (benefit of the doubt) but say nothing about Germany
        self.assertEqual(discover.verdict(500, ["Hybrid"] * 300 + ["Remote"] * 150 + ["Berlin"] * 50, CFG),
                         ("global", 50))


class DiscoverRunTest(unittest.TestCase):
    def setUp(self):
        self.db = DB(":memory:")
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for i, (company, good) in enumerate([("Plain Co", None), ("Star GmbH", "yes"), ("Randstad Technik", None),
                                             ("Listed AG", None), ("Feed Co", None)]):
            j = Job(source="jooble" if company != "Feed Co" else "greenhouse:feedco", title="QA Engineer",
                    company=company, url=f"https://x/{i}")
            self.db.upsert(j, f"https://x/{i}", f"k{i}", now)
            if good:
                self.db.con.execute("UPDATE jobs SET ai_qa='yes', ai_german='none' WHERE company=?", (company,))
        self.db.commit()
        self.cfg = {**CFG, "sources": {"ats_greenhouse": {"companies_file": tempfile.mkdtemp()}}}
        self.titles = {}
        with open(os.path.join(self.cfg["sources"]["ats_greenhouse"]["companies_file"], "greenhouse.yaml"), "w") as f:
            f.write("companies:\n- {name: Listed, ats: greenhouse, slug: listed}\n")

    def run_discover(self, found):
        asked = []

        def find(http, name, titles=None):
            asked.append(name)
            self.titles[name] = titles
            return found.get(name, (None, 0, []))
        with mock.patch("jobhunter.discover.find_feed", side_effect=find):
            out = discover.discover(self.db, self.cfg, http=object(), log=lambda *a: None)
        return asked, out

    def test_checks_promising_employers_first_and_skips_known_ones(self):
        star = ({"name": "Star GmbH", "ats": "ashby", "slug": "star"}, 5, ["Berlin"] * 5)
        asked, out = self.run_discover({"Star GmbH": star})
        # AI-rated good employer first; agency (exclusion rule), listed company and company-feed jobs left out
        self.assertEqual(asked, ["Star GmbH", "Plain Co"])
        self.assertEqual((out["checked"], out["found"]), (2, 1))
        self.assertEqual(self.db.feed_entries(), [{"name": "Star GmbH", "ats": "ashby", "slug": "star"}])
        self.assertEqual(self.titles["Star GmbH"], ["QA Engineer"])      # its job titles, to check the board
        self.assertEqual(self.run_discover({})[0], [])                 # looked up once, not again

    def test_global_boards_are_remembered_but_not_polled(self):
        big = ({"name": "Plain Co", "ats": "smartrecruiters", "slug": "plain"}, 5000, ["Paris"] * 100)
        _, out = self.run_discover({"Plain Co": big})
        self.assertEqual(out["global"], 1)
        self.assertEqual(self.db.feed_entries(), [])

    def test_employers_without_a_board_are_looked_up_again_later(self):
        self.run_discover({})
        old = (datetime.now(timezone.utc) - timedelta(days=91)).isoformat(timespec="seconds")
        self.db.con.execute("UPDATE company_feeds SET checked_at=? WHERE company_key=?", (old, norm_company("Plain Co")))
        self.assertEqual(self.run_discover({})[0], ["Plain Co"])

    def test_one_failing_lookup_does_not_stop_the_run(self):
        def find(http, name, titles=None):
            if name == "Star GmbH":
                raise RuntimeError("boom")
            return None, 0, []
        with mock.patch("jobhunter.discover.find_feed", side_effect=find):
            out = discover.discover(self.db, self.cfg, http=object(), log=lambda *a: None)
        self.assertEqual(out["checked"], 1)                            # Plain Co still looked up
        keys = [r[0] for r in self.db.con.execute("SELECT company_key FROM company_feeds")]
        self.assertEqual(keys, [norm_company("Plain Co")])             # Star GmbH not saved: tried again next run

    def test_per_run_limit(self):
        self.cfg["discovery"] = {**CFG["discovery"], "per_run": 1}
        asked, out = self.run_discover({})
        self.assertEqual((asked, out["left"]), (["Star GmbH"], 1))

    def test_cloud_feeds_reach_the_local_database(self):
        d = tempfile.mkdtemp()
        cloud = DB(os.path.join(d, "cloud.db"))
        cloud.save_feed("star", "Star GmbH", {"ats": "ashby", "slug": "star"}, "on", 5, 5, "2026-12-20T00:00:00+00:00")
        cloud.commit()
        cloud.con.close()
        self.db.merge_from(os.path.join(d, "cloud.db"))
        self.assertEqual(self.db.feed_entries(), [{"name": "Star GmbH", "ats": "ashby", "slug": "star"}])


if __name__ == "__main__":
    unittest.main()
