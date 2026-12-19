import unittest
import employer_boards as b


class EmployerTests(unittest.TestCase):
    def test_official_endpoints(self):
        fixtures = [
            {"jobs":[{"title":"G","absolute_url":"https://boards.greenhouse.io/org/jobs/1","location":{"name":"Bengaluru, India"}}]},
            [{"text":"L","hostedUrl":"https://jobs.lever.co/org/id","categories":{"location":"Remote (India)"}}],
            {"jobs":[{"title":"A","jobUrl":"https://jobs.ashbyhq.com/org/id","address":{"postalAddress":{"addressCountry":"India"}}}]},
        ]
        expected = iter(b.ENDPOINTS.values())
        def get(url,budget):
            self.assertEqual(url,next(expected).format("org"))
            self.assertTrue(0 < budget <= 3)
            return fixtures.pop(0)
        actual = b.discover([(p,"org") for p in b.ENDPOINTS],fetch=get)
        self.assertEqual([j["title"] for j in actual],["G","L","A"])
        self.assertTrue(all(j["locationRestrictions"] == ["India"] and not j["seniority"] for j in actual))

    def test_denies_ambiguous_location_and_off_board(self):
        for loc in ("Bengaluru","Worldwide (India)","Outside (India)","Indianapolis",""):
            self.assertIsNone(b.normalize("ashby","org",{"title":"A","jobUrl":"https://jobs.ashbyhq.com/org/id","location":loc}))
        self.assertIsNone(b.normalize("ashby","org",{"title":"A","jobUrl":"https://jobs.ashbyhq.com/other/id","location":"India"}))

    def test_no_arbitrary_fetch_and_failure_isolated(self):
        calls=[]
        def get(url,*_):
            calls.append(url)
            raise TimeoutError()
        self.assertEqual(b.discover([("lever","https://bad"),("ashby","../bad"),("lever","ok"),("ashby","ignored")],fetch=get),[])
        self.assertEqual(calls,[b.ENDPOINTS["lever"].format("ok")])
        self.assertIsNone(b.NoRedirect().redirect_request(None,None,302,"",{},"https://elsewhere.example"))

    def test_dedup_preserves_first_link(self):
        a={"applicationLink":"https://boards.greenhouse.io/org/jobs/1?src=feed"}
        c={"applicationLink":"https://job-boards.greenhouse.io/org/jobs/1"}
        self.assertEqual(b.merge_jobs([a],[c]),[a])
        self.assertIsNone(b.canonical_job_url("https://jobs.lever.co@example.com/org/id"))
