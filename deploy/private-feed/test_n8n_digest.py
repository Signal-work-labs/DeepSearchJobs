from datetime import datetime, timezone, timedelta
from tempfile import TemporaryDirectory
from threading import Thread
from http.client import HTTPConnection
import json
import unittest
from unittest.mock import patch

import app
from n8n_digest import Snapshots, IngestHandler, BoundedHTTPServer

NOW = datetime(2026, 12, 21, 5, 0, tzinfo=timezone.utc)
KEY = "Bearer " + "z" * 40
SOURCE = "https://himalayas.app/companies/fixture/jobs/ai-engineer"


def listing(**fields):
    return {"title":"Fixture engineer","company":"Example Co.","sourceLink":SOURCE,"locationRestrictions":["India"],
            "employment":"Full time","sourceUpdatedAt":"2026-12-20T07:00:00Z","listedUntil":"2026-12-22T06:00:00Z",
            "listedSalary":None, **fields}


def snapshot(*items, at=NOW):
    return {"checkedAt":at.isoformat().replace("+00:00","Z"),"jobs":list(items)}


class DigestTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Snapshots(tmp.name, app.listing_ref, app.explicitly_india, clock=lambda:NOW)
        self.ingest = BoundedHTTPServer(("127.0.0.1",0), IngestHandler)
        self.ingest.authorization = KEY.encode()
        self.ingest.snapshots = self.store
        self.feed = BoundedHTTPServer(("127.0.0.1",0), app.Handler)
        self.feed.snapshots = self.store
        for server in (self.feed,self.ingest):
            thread = Thread(target=server.serve_forever,daemon=True)
            thread.start()
            self.addCleanup(thread.join, 2)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

    def req(self, server, path, *, method="GET", payload=None, auth=None):
        conn = HTTPConnection(*server.server_address,timeout=3)
        headers = {"Host":"127.0.0.1:8307"}
        if auth:
            headers["Authorization"] = auth
        if payload is not None:
            headers["Content-Type"] = "application/json"
            payload = json.dumps(payload)
        try:
            conn.request(method,path,payload,headers)
            response = conn.getresponse()
            return response.status,response.getheader("Cache-Control"),response.read()
        finally:
            conn.close()

    def push(self, body, auth=KEY):
        return self.req(self.ingest,"/v1/snapshot",method="POST",payload=body,auth=auth)[0]

    def test_idempotent_snapshot_and_older_data_does_not_overwrite(self):
        job = listing()
        self.assertEqual(self.push(snapshot(job,job)),204)
        before = self.store.path.stat().st_mtime_ns
        self.assertEqual(self.push(snapshot(job)),204)
        self.assertEqual(self.store.path.stat().st_mtime_ns,before)
        self.assertEqual(len(self.store.read()["jobs"]),1)
        self.assertEqual(self.push(snapshot(listing(title="Conflict"))),409)
        self.assertEqual(self.push(snapshot(job,at=NOW-timedelta(hours=1))),409)
        self.assertEqual(self.push(snapshot(at=NOW+timedelta(minutes=1))),204)
        self.assertEqual(self.store.read()["jobs"],[])

    def test_credential_and_bad_data_do_not_write_or_replace_snapshot(self):
        self.assertEqual(self.push(snapshot(listing()),None),403)
        self.assertEqual(self.push(snapshot(listing()),"Bearer invalid"),403)
        self.assertIsNone(self.store.read())
        self.assertEqual(self.req(self.feed,"/v1/snapshot",method="POST",auth=KEY)[0],501)
        self.assertEqual(self.push(snapshot(listing())),204)
        for fake in (listing(sourceLink="https://example.test/a"),
                     listing(sourceLink=SOURCE+"?redir=x"),
                     listing(locationRestrictions=["Worldwide","India"]),
                     listing(locationRestrictions=["Asia"]),
                     listing(applyLink="https://example.test/private"),
                     listing(employment="Part time"),
                     listing(listedSalary={"currency":"INR","min":24,"max":19,"period":"annual"})):
            self.assertEqual(self.push(snapshot(fake,at=NOW+timedelta(minutes=1))),400)
        self.assertEqual(self.store.read()["jobs"][0]["sourceLink"],SOURCE)

    def test_missing_update_date_and_conflicting_digest_chronology(self):
        self.assertEqual(self.push(snapshot(listing(sourceUpdatedAt=None))),204)
        with patch.object(app, "datetime", wraps=datetime) as dt:
            dt.now.return_value=NOW
            dt.fromisoformat.side_effect=datetime.fromisoformat
            status, cache, html = self.req(self.feed,"/jobs?view=digest")
        self.assertEqual((status,cache),(200,"no-store"))
        self.assertIn(b"Source update date not listed",html)
        self.assertNotIn(b"Posted ",html)
        self.assertEqual(self.push(snapshot(listing(sourceUpdatedAt="2026-12-22T07:00:00Z"),at=NOW+timedelta(minutes=1))),400)
        self.assertIsNone(self.store.read()["jobs"][0]["sourceUpdatedAt"])

    def test_view_is_separate_and_only_shows_unexpired_rows(self):
        with patch.object(app, "MATCHER_LINK", True):
            self.assertIn(b"No digest has arrived", self.req(self.feed,"/jobs?view=digest")[2])
            self.assertEqual(self.push(snapshot(listing(title="<fixture>"),
                             listing(title="Expired fixture",sourceLink=SOURCE+"-old",listedUntil="2026-12-21T04:59:59Z"))),204)
            with patch.object(app, "datetime", wraps=datetime) as dt:
                dt.now.return_value=NOW
                dt.fromisoformat.side_effect=datetime.fromisoformat
                status, cache, html = self.req(self.feed,"/jobs?view=digest")
            self.assertEqual((status,cache),(200,"no-store"))
            self.assertIn(b"&lt;fixture&gt;",html)
            self.assertNotIn(b"Expired fixture",html)
            self.assertIn(b"Salary not listed",html)
            self.assertIn(b"Source updated",html)
            self.assertNotIn(b"Posted ",html)
            self.assertIn(SOURCE.encode(),html)
            self.assertIn(b"/match/fit?listing=",html)
            self.assertIn(b"/match?listing=",html)
            self.assertIn("No recent digest".encode(),app.digest_body(self.store,NOW+timedelta(days=3)).encode())
