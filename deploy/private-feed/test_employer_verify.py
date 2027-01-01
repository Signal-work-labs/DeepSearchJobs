from datetime import datetime, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from threading import Thread
import unittest
from unittest.mock import patch
import app
import employer_verify as ev

NOW=datetime(2027,1,1,tzinfo=timezone.utc)

def item(**updates):
    return {"title":"Fictional AI Engineer","jobUrl":"https://jobs.ashbyhq.com/fixture/123",
            "location":"Bengaluru, India","address":{"postalAddress":{"addressCountry":"India"}},
            "isListed":True,"isRemote":True,"workplaceType":"Remote","employmentType":"FullTime",
            "publishedAt":"2026-12-30T23:00:00-05:00",**updates}

class VerificationTests(unittest.TestCase):
    def test_strict_india_full_time_remote_and_date(self):
        good=ev.normalize("fixture",item(),NOW)
        self.assertEqual(good["published"],"31 Dec 2026 UTC")
        self.assertIsNone(ev.normalize("fixture",item(publishedAt="2027-01-02T00:00:00Z"),NOW)["published"])
        for bad in (item(isListed=False),item(isListed=None),item(isRemote=False),item(workplaceType="Hybrid"),
                    item(employmentType="PartTime"),item(location="USA"),item(location="Worldwide (India)"),
                    item(address={"postalAddress":{"addressCountry":"USA"}}),item(address={}),
                    item(jobUrl="https://jobs.ashbyhq.com/foreign/123"),
                    item(jobUrl="https://jobs.ashbyhq.com@localhost/fixture/123")):
            self.assertIsNone(ev.normalize("fixture",bad,NOW))

    def test_no_arbitrary_config_or_request(self):
        for config in ("https://evil.example","../bad","a,a","a,b,c,d",""):
            self.assertEqual(ev.approved_boards(config),())
        with patch("employer_verify.fetch",side_effect=AssertionError("unexpected fetch")):
            with self.assertRaises(ValueError):
                ev.check("other",("fixture",))

    def test_check_only_current_strict_rows_and_throttle(self):
        calls=[]
        def get(slug):
            calls.append(slug)
            return {"jobs":[item(),item(),item(isListed=False),item(address={}),item(location="USA")]}
        with patch.object(ev,"checked_at",0.0):
            observed, result, truncated = ev.check("fixture",("fixture",),get=get,now=lambda:NOW)
            self.assertEqual(observed,NOW)
            self.assertEqual(len(result),1)
            self.assertFalse(truncated)
            with self.assertRaises(ValueError):
                ev.check("fixture",("fixture",),get=get)
            self.assertEqual(calls,["fixture"])

    def test_actual_route_opt_in_and_private_headers(self):
        server=ThreadingHTTPServer(("127.0.0.1",0),app.Handler)
        t=Thread(target=server.serve_forever,daemon=True);t.start()
        def get(path,host="127.0.0.1:8307",post=False,site="same-origin"):
            conn=HTTPConnection(*server.server_address,timeout=3)
            try:
                conn.request("POST" if post else "GET",path,body="board=fixture" if post else None,headers={"Host":host,"Sec-Fetch-Site":site,"Content-Type":"application/x-www-form-urlencoded"})
                res=conn.getresponse()
                return res.status,res.getheader("Cache-Control"),res.read().decode()
            finally:
                conn.close()
        try:
            with patch.dict("os.environ",{"JOBS_APPROVED_ASHBY_BOARDS":"fixture"}), patch("employer_verify.check",return_value=(NOW,[ev.normalize("fixture",item(),NOW)],False)) as check:
                self.assertEqual(get("/jobs?view=discover")[0],200)
                check.assert_not_called()
                self.assertEqual(get("/jobs?view=discover&board=fixture","unsafe.example")[0],403)
                check.assert_not_called()
                self.assertEqual(get("/jobs?view=discover&board=fixture")[0],200)
                check.assert_not_called()
                self.assertEqual(get("/jobs/employer-check",post=True,site="cross-site")[0],403)
                check.assert_not_called()
                status,cache,html=get("/jobs/employer-check",post=True)
                self.assertEqual((status,cache),(200,"no-store"))
                self.assertIn("Official listing",html)
                self.assertIn("India · Remote · Full-time",html)
                self.assertIn("Salary and experience not verified",html)
                check.assert_called_once_with("fixture",("fixture",))
        finally:
            server.shutdown();server.server_close();t.join()

    def test_dns_blocks_private_and_mixed_answers(self):
        import socket
        for address in ["127.0.0.1","169.254.169.254","::1","10.0.0.7"]:
            with patch("employer_verify.socket.getaddrinfo",return_value=[(socket.AF_INET,1,6,"",(address,443)),(socket.AF_INET,1,6,"",("8.8.8.8",443))]):
                with self.assertRaises(ValueError):
                    ev.public_addresses(ev.monotonic()+1)
