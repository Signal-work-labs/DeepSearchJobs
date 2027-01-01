import threading
import unittest
from http.server import ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen
from datetime import datetime, timezone
from unittest.mock import patch
import app

class FeedTests(unittest.TestCase):
    def test_rejects_unsafe_application_links(self):
        for url in ('javascript:alert(1)', 'http://example.com/jobs',
                    'https://user@example.com/jobs', 'https://example.com/\n',
                    'https://bad.example\\@example.com'):
            self.assertEqual(app.safe_link(url), '')
    def test_escapes_feed_and_query(self):
        result = app.row({'applicationLink':'https://example.com/jobs',
                          'locationRestrictions':['India'], 'title':'<script>alert(1)</script>'})
        self.assertIn('&lt;script&gt;', result)
        self.assertNotIn('<script>', result)
        self.assertIn('noopener noreferrer', result)
        self.assertIn('&quot; autofocus', app.shell('" autofocus', ''))
    def test_ignores_expired_listing(self):
        now = datetime.now(timezone.utc).timestamp()
        self.assertEqual(app.row({'expiryDate': now - 120, 'locationRestrictions':['India'],
                                  'applicationLink':'https://example.com/jobs'}), '')
    def test_requires_explicit_india_eligibility(self):
        listing = {"applicationLink": "https://example.com/jobs", "title": "Eligible listing"}
        for tags in (None, [], ["Worldwide"], ["India", "Worldwide"], ["Asia"], ["Indonesia"], "India"):
            self.assertEqual(app.row({**listing, "locationRestrictions": tags}), "")
        for tags in (["India"], ["Argentina", "India"], [" in "], ["IND"]):
            self.assertIn("India eligible", app.row({**listing, "locationRestrictions": tags}))

    def test_sign_out_only_in_google_mode(self):
        with patch.object(app, 'SIGN_OUT', False):
            self.assertNotIn('/oauth2/sign_out', app.shell('', ''))
        with patch.object(app, 'SIGN_OUT', True):
            self.assertIn('/oauth2/sign_out', app.shell('', ''))


class ExperienceTests(unittest.TestCase):
    def test_provider_filter_and_scope(self):
        params = parse_qs(urlsplit(app.search_url("AI Engineer", 2, "mid-senior")).query)
        self.assertEqual(params, {
            "country": ["IN"], "exclude_worldwide": ["true"], "q": ["AI Engineer"], "page": ["2"],
            "ai_training": ["hide"], "seniority": ["Mid-level,Senior"],
        })
        for level in ("", "invalid"):
            self.assertNotIn("seniority", parse_qs(urlsplit(app.search_url("AI", 1, level)).query))

    def test_only_displays_declared_levels(self):
        listing = {"applicationLink": "https://example.com/jobs", "title": "Senior Engineer", "locationRestrictions": ["India"]}
        self.assertIn("Experience not listed", app.row(listing))
        listing["seniority"] = ["Mid-level", "Senior", "<bogus>"]
        rendered = app.row(listing)
        self.assertIn("Mid-level / Senior", rendered)
        self.assertNotIn("bogus", rendered)

    def test_request_renders_selection_and_filter_persists_on_next_page(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.object(app, "search", return_value={"jobs": [], "totalCount": 25}) as search:
                base = f"http://127.0.0.1:{server.server_port}"
                def get(path):
                    with urlopen(Request(base + path, headers={"Host":"127.0.0.1:8307"}), timeout=3) as response:
                        return response.read().decode()
                html = get("/jobs?q=AI&experience=mid")
                search.assert_called_once_with("AI", 1, "mid")
                self.assertIn('value="mid" selected', html)
                self.assertIn('page=2&amp;experience=mid', html)
                self.assertIn("No matching listings", html)
                get("/jobs?q=AI&experience=unsafe")
                self.assertEqual(search.call_args.args, ("AI", 1, ""))
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


class TailorLinkTest(unittest.TestCase):
    def test_each_india_listing_links_the_matcher_to_that_job_only(self):
        import app
        from unittest.mock import patch
        job = {"guid":"https://himalayas.app/companies/fixture/jobs/backend-role","locationRestrictions":["India"],
               "applicationLink":"https://example.test/apply","title":"Backend","companyName":"Fixture"}
        with patch.object(app,"MATCHER_LINK",True):
            self.assertIn('href="/match?listing=%2Fcompanies%2Ffixture%2Fjobs%2Fbackend-role">Tailor résumé for this job',app.row(job))
            self.assertIn('href="/match/interview?listing=%2Fcompanies%2Ffixture%2Fjobs%2Fbackend-role&amp;back=%2Fjobs%3Fq%3DBackend%26page%3D2">Prepare for interview', app.row(job, back="/jobs?q=Backend&page=2"))
            self.assertNotIn("/match",app.row({**job,"guid":"https://example.test/companies/fixture/jobs/backend-role"}))
            html = app.shell("AI","","mid")
            self.assertNotIn("/match/start",html)
            self.assertNotIn("<script",html)
        with patch.object(app,"MATCHER_LINK",False):
            self.assertNotIn("/match",app.row(job)+app.shell("Engineer","",""))


class BrowseTests(unittest.TestCase):
    def job(self, **kwargs):
        return {
            "applicationLink": "https://employer.example/jobs/1?source=himalayas",
            "locationRestrictions": ["India"],
            "companyName": "Example",
            "title": "AI Engineer",
            **kwargs,
        }

    def test_title_groups_and_city_only_from_listing(self):
        self.assertEqual(app.role_group("Machine learning engineer"), "ai")
        self.assertEqual(app.role_group("Backend engineer"), "engineering")
        self.assertEqual(app.role_group("Product designer"), "product")
        self.assertEqual(app.role_group("Account executive"), "sales")
        self.assertEqual(app.role_group("Strategy lead"), "other")
        html = app.row(self.job(title="Designer - Mumbai", headquarters="Delhi"))
        self.assertIn("City not specified", html)
        self.assertNotIn("Listed city: Mumbai", html)
        self.assertNotIn("Delhi", html)
        self.assertIn("Listed city: Bengaluru", app.row(self.job(city=" Bengaluru ")))
        for value in ("India", "Remote", "<none>", "Bangalore / Delhi", "\n"):
            self.assertEqual(app.city_label(self.job(city=value)), "")

    def test_dates_and_source_are_explicit_not_employer_confirmed(self):
        now = 1800000000
        known = app.row(self.job(pubDate=now-86400, expiryDate=now+86400), now)
        self.assertIn("Himalayas feed", known)
        self.assertIn("Feed closing date ", known)
        self.assertIn("Source updated ", known)
        self.assertNotIn("Posted ", known)
        self.assertIn('href="https://employer.example/jobs/1?source=himalayas"', known)
        unknown = app.row(self.job(), now)
        self.assertIn("Feed closing date not listed", unknown)
        self.assertIn("Source update date not listed", unknown)
        conflict = app.row(self.job(pubDate=now+86400, expiryDate=now+60), now)
        self.assertIn("Feed dates disagree", conflict)
        self.assertNotIn("Source updated ", conflict)
        self.assertNotIn("Posted ", conflict)
        self.assertEqual(app.row(self.job(expiryDate=now-1), now), "")

    def test_http_feed_update_dates_and_disagreements(self):
        now = datetime.now(timezone.utc).timestamp()
        jobs = [self.job(title="Current listing", pubDate=now-86400, expiryDate=now+86400),
                self.job(title="Unknown listing"), self.job(title="Conflicting listing", pubDate=now+86400, expiryDate=now+60)]
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.object(app, "search", return_value={"jobs":jobs,"totalCount":3}):
                with urlopen(Request(f"http://127.0.0.1:{server.server_port}/jobs", headers={"Host":"127.0.0.1:8307"}), timeout=3) as response:
                    html = response.read().decode()
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                    self.assertEqual(html.count("Source updated "), 1)
                    self.assertEqual(html.count("Source update date not listed"), 1)
                    self.assertEqual(html.count("Feed dates disagree"), 1)
                    self.assertNotIn("Posted ", html)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_filtered_empty_keeps_pagination_and_does_not_infer_city(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            data = {"jobs":[self.job(title="Backend engineer", city="Bengaluru"),
                            self.job(title="AI Researcher", headquarters="Bengaluru"),
                            self.job(title="Product Designer", city="Mumbai", locationRestrictions=["US"])],
                    "totalCount":41}
            with patch.object(app, "search", return_value=data) as search:
                def get(path):
                    base = f"http://127.0.0.1:{server.server_port}"
                    with urlopen(Request(base + path, headers={"Host":"127.0.0.1:8307"}), timeout=3) as response:
                        return response.read().decode()
                html = get("/jobs?q=&experience=mid&role=ai&city=bengaluru&page=2")
                search.assert_called_once_with("", 2, "mid")
                self.assertIn("Filter this page", html)
                self.assertIn("0 shown here", html)
                self.assertIn("Clear page filters", html)
                self.assertIn("check the next page", html)
                self.assertIn("page=3&amp;experience=mid&amp;role=ai&amp;city=bengaluru", html)
                self.assertNotIn("Mumbai", html)
                self.assertNotIn("AI Researcher", html)
                self.assertNotIn("Backend engineer", html)
                html = get("/jobs?q=&experience=mid&role=ai&city=_unknown&page=2")
                self.assertIn("1 shown here", html)
                self.assertIn("AI Researcher", html)
                self.assertNotIn("Backend engineer", html)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
