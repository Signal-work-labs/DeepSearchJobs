from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
import email.message
from hashlib import sha256
from html import unescape
import json
from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path
import re
import sqlite3
from secrets import token_hex
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from zipfile import ZipFile

from pypdf import PdfReader
from matcher_google import GoogleBoundary
from matcher_career import CareerWorkspace, practice_next
from matcher_export import resume_pdf
from matcher_listings import Listing
from matcher_portal import Portal
from matcher_queue import MatchQueue
from matcher_upload_guard import DOC_MIME, DOC_NS, OPC_REL
from matcher_workflow import MatcherWorkflow

REF = "/companies/fixture/jobs/example"
CLIENT = "fixture.apps.googleusercontent.com"
TOKENS = {"aaa.bbb.ccc": "one", "ddd.eee.fff": "two"}


class FixtureWorker:
    def __init__(self, label):
        self.label = label
        self.clear_workspace()

    def clear_workspace(self):
        self.records = {}
        self.source_document = None

    def upload(self, document, kind):
        assert (kind == "docx" and document.startswith(b"PK")) or (kind == "pdf" and document.startswith(b"%PDF-"))
        self.source_document = document
        ident = f"1{self.label}111111-1111-1111-1111-111111111111"
        return {"processing_status":"ready","resume_id":ident}

    def preview(self, source, description):
        assert source.startswith("1" + self.label) and description.startswith("Python APIs")
        return f"2{self.label}111111-1111-1111-1111-111111111111", {"data": {"resume_preview": {
            "personalInfo": {"name":"Fictional Applicant " + self.label}, "summary":"Python engineer"}}}

    def confirm(self, source, job, review):
        assert source.startswith("1" + self.label) and job.startswith("2" + self.label)
        assert review["personalInfo"]["name"] == "Fictional Applicant " + self.label
        draft = f"3{self.label}111111-1111-1111-1111-111111111111"
        self.records[draft] = {"resume_id":draft,"parent_id": source,
                               "raw_resume":{"content_type":"json","content":json.dumps(review)},
                               "processed_resume": {**review,"sectionMeta":[{"displayName":"Added by read view"}]}}
        return {"data":{"resume_id":draft}}

    def original(self, approved):
        return {"data":self.records[approved]}


def make_docx():
    raw = BytesIO()
    with ZipFile(raw, "w") as z:
        z.writestr("[Content_Types].xml", f'<Types><Override PartName="/word/document.xml" ContentType="{DOC_MIME}"/></Types>')
        z.writestr("_rels/.rels", f'<Relationships xmlns="{OPC_REL}"><Relationship Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", f'<w:document xmlns:w="{DOC_NS}"><w:body><w:p/></w:body></w:document>')
    return raw.getvalue()


class TestPortal(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = 1000
        self.study_day = date(2027, 1, 2)
        for name in ("matcher_career.practice_today", "matcher_portal.practice_today"):
            clock = patch(name, side_effect=lambda: self.study_day)
            clock.start()
            self.addCleanup(clock.stop)
        def verify(token, audience):
            ident = TOKENS[token]
            return {"iss": "https://accounts.google.com", "sub": ident, "aud": audience,
                    "email": f"{ident}@example.test", "email_verified": True, "iat": 1000, "exp": 2800}
        self.tenant = {"matcher-one": FixtureWorker("1"), "matcher-two": FixtureWorker("2")}
        root = Path(tmp.name)
        self.boundary = GoogleBoundary(audience=CLIENT, allowed={"one@example.test":"matcher-one",
                "two@example.test":"matcher-two"}, pins=root/"pins", session_secret=b"s"*32,
                verify=verify, clock=lambda:self.now)
        self.boundary.init_pins()
        queue = MatchQueue(root/"queue", clock=lambda:self.now)
        queue.initialize()
        self.selections = []
        def listing(selection):
            self.selections.append(selection)
            return Listing("Backend developer", "Fixture Co.", "Python APIs", "https://example.test")
        self.workflow = MatcherWorkflow(queue, self.tenant.__getitem__, listing,
                                        clock=lambda:self.now, ttl=360)
        # Resolve macOS's /var -> /private/var alias before private path validation.
        self.career_dir = root.resolve() / "career"
        self.career_dir.mkdir(mode=0o700)
        bank = CareerWorkspace.open_private(self.career_dir / "career.sqlite")
        self.portal = Portal(("127.0.0.1",0), self.boundary, self.workflow,b"t"*32,career=bank)
        thread = Thread(target=self.portal.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join,3)
        self.addCleanup(self.portal.server_close)
        self.addCleanup(self.portal.shutdown)

    def req(self, route, user=None, *, method="GET", data=None, mime=None, disposition=None, filename=None):
        headers = {"Content-Type":mime} if mime else {}
        if user:
            headers["Authorization"] = "Bearer " + tuple(TOKENS)[user-1]
        conn = HTTPConnection(*self.portal.server_address,timeout=5)
        try:
            conn.request(method,route,body=data,headers=headers)
            got = conn.getresponse()
            self.assertEqual(got.getheader("Cache-Control"),"private, no-store")
            if disposition:
                self.assertEqual(got.getheader("Content-Type"), "application/pdf")
                self.assertTrue(got.getheader("Content-Disposition").startswith(disposition + "; "))
                self.assertIn("frame-ancestors 'none'", got.getheader("Content-Security-Policy"))
            if filename:
                self.assertIn(f'filename="{filename}"', got.getheader("Content-Disposition"))
            return got.status, got.getheader("Location"), got.read()
        finally:
            conn.close()

    def tokens(self, html):
        return re.findall(b'name="csrf" value="([^"]+)"',html)

    def submit(self, user, *, kind="docx", ref=REF, document=None, back=None):
        view = {"listing":ref, **({"back":back} if back else {})}
        status, _, html = self.req("/match?" + urlencode(view),user)
        self.assertEqual(status,200)
        csrf, = self.tokens(html)
        boundary = token_hex(15)
        fields = [(x,v.encode()) for x,v in view.items()] + [("csrf",csrf),("document", document if document is not None else (make_docx() if kind == "docx" else resume_pdf({"personalInfo":{"name":"Fictional applicant"}})))]
        data = []
        for key,value in fields:
            filename = f'; filename="sample.{kind}"' if key == "document" else ""
            data.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"{filename}\r\n\r\n'.encode() + value + b"\r\n")
        data.append(f"--{boundary}--\r\n".encode())
        status, location, _ = self.req("/match/start",user,method="POST",data=b"".join(data),mime="multipart/form-data; boundary=" + boundary)
        self.assertEqual(status,303)
        return location

    def post(self, route, user, token, draft):
        return self.req(route,user,method="POST",data=urlencode({"csrf":token.decode(),"draft":draft}),mime="application/x-www-form-urlencoded")

    def test_context_preserved_from_filtered_search_through_draft_and_export(self):
        back="/jobs?q=AI+Engineer&experience=mid&page=2&role=ai&city=bengaluru"
        query=urlencode({"listing":REF,"back":back})
        status,_,fit=self.req("/match/fit?"+query,1)
        self.assertEqual(status,200)
        self.assertIn(b'aria-label="Application steps"',fit)
        self.assertIn(b'aria-current="step">2. Review fit',fit)
        self.assertIn(back.replace("&","&amp;").encode(),fit)
        draft=self.submit(1,back=back)
        _,_,queued=self.req(draft,1)
        self.assertIn(b'aria-current="step">3. Prepare',queued)
        self.workflow.tick()
        _,_,review=self.req(draft,1)
        self.assertIn(b'aria-current="step">4. Review',review)
        self.assertIn(back.replace("&","&amp;").encode(),review)
        approve,erase=self.tokens(review)
        ident=draft.split("=")[1]
        self.assertEqual(self.post("/match/approve",1,approve,ident)[0],303)
        self.workflow.tick()
        _,_,approved=self.req(draft,1)
        self.assertIn(b'aria-current="step">5. Apply manually',approved)
        self.assertIn(b"Nothing was submitted",approved)
        self.assertIn(back.replace("&","&amp;").encode(),approved)
        self.assertEqual(self.req(draft.replace("/draft","/pdf"),1,disposition="attachment")[0],200)
        self.assertEqual(self.req(draft,2)[0],404)
        self.assertEqual(self.req(draft.replace("/draft","/pdf"),2)[0],404)

    def test_forged_return_url_not_rendered_or_redirected(self):
        for bad in ("https://evil.example","//evil.example/jobs","/jobs?next=https://evil.example","/jobs#external","/match/pdf"):
            status,_,page=self.req("/match/fit?"+urlencode({"listing":REF,"back":bad}),1)
            self.assertEqual(status,200)
            self.assertNotIn(b"evil.example",page)
            self.assertIn(b'href="/jobs">Find jobs',page)

    def test_real_http_upload_review_approval_pdf_and_isolation(self):
        self.assertEqual(self.req("/match")[0],403)
        one,two = self.submit(1),self.submit(2)
        self.workflow.tick()
        self.workflow.tick()
        for user,own,other in ((1,one,two),(2,two,one)):
            self.assertEqual(self.req(other,user)[0],404)
            self.assertEqual(self.req(other.replace("/draft","/pdf"),user)[0],404)
            _,_,html=self.req(own,user)
            self.assertIn(f"Fictional Applicant {user}".encode(),html)
            approve,erase=self.tokens(html)
            self.assertEqual(self.post("/match/approve",user,approve,other.split("=")[1])[0],404)
            self.assertEqual(self.post("/match/approve",3-user,approve,own.split("=")[1])[0],403)
            self.assertEqual(self.post("/match/approve",user,approve,own.split("=")[1])[0],303)
            self.workflow.tick()
            status,_,pdf=self.req(own.replace("/draft","/pdf"),user)
            self.assertEqual(status,200)
            self.assertIn(f"Fictional Applicant {user}",PdfReader(BytesIO(pdf)).pages[0].extract_text())
            self.assertEqual(self.post("/match/erase",user,erase,other.split("=")[1])[0],404)
            self.assertEqual(self.post("/match/erase",user,erase,own.split("=")[1])[0],200)
            self.workflow.tick()
            self.assertEqual(self.req(own,user)[0],404)
        self.assertTrue(all(not w.records for w in self.tenant.values()))

    def test_expired_draft_hidden_and_erased(self):
        loc = self.submit(1)
        self.workflow.tick()
        self.assertEqual(self.req(loc,1)[0],200)
        self.now += 361
        self.assertEqual(self.req(loc,1)[0],404)
        self.workflow.tick()
        self.assertNotIn("matcher-one", self.workflow.drafts)


    def test_draft_is_made_for_the_chosen_listing_only(self):
        self.assertIn(b"Choose a job first",self.req("/match",1)[2])
        self.assertEqual(self.req("/match?role=Backend",1)[0],400)
        loc = self.submit(1)
        self.assertIn(b"the job you chose",self.req(loc,1)[2])
        self.workflow.tick()
        self.assertEqual(self.selections,[REF, REF])
        self.assertEqual(self.req("/match?" + urlencode({"listing":REF}),1)[1],loc)
        status,_,html = self.req("/match?" + urlencode({"listing":REF + "-other"}),1)
        self.assertEqual(status,409)
        self.assertIn(b"draft for another job",html)
        self.assertNotIn(b'type="file"',html)
        _,_,html = self.req(loc,1)
        self.assertIn(b"Tailored for <strong>Backend developer</strong>",html)
        approve,_ = self.tokens(html)
        self.post("/match/approve",1,approve,loc.split("=")[1])
        self.workflow.tick()
        self.assertIn(b'href="https://example.test" target="_blank" rel="noopener noreferrer">Open employer application',self.req(loc,1)[2])

    def test_match_handoff_keeps_two_jobs_separate(self):
        other = REF + "-other"
        self.workflow.listing_loader = lambda ref: Listing(
            "Platform engineer" if ref == other else "Backend developer",
            "Second Co." if ref == other else "First Co.", "Python APIs experience required.", "https://example.test")
        self.assertIn(b"Choose a job first", self.req("/match",1)[2])
        for ref, title, company in ((REF, b"Backend developer", b"First Co."), (other, b"Platform engineer", b"Second Co.")):
            query = urlencode({"listing": ref}).encode()
            status, _, view = self.req("/match?" + query.decode(), 1)
            self.assertEqual(status, 200)
            self.assertIn(title,view)
            self.assertIn(company,view)
            self.assertIn(b'href="/match/fit?' + query + b'">Back to fit', view)
            self.assertIn(b'name="listing" value="' + ref.encode() + b'"', view)
        draft = self.submit(1, ref=REF)
        self.assertEqual(self.req("/match", 1)[1], draft)
        status, _, conflict = self.req("/match?" + urlencode({"listing":other}), 1)
        self.assertEqual(status, 409)
        self.assertIn(b"Open current draft", conflict)
        self.assertIn(b"Back to fit", conflict)
        self.assertNotIn(b'type="file"', conflict)
        self.workflow.tick()
        self.assertEqual(self.req("/match?" + urlencode({"listing":REF}), 1)[1], draft)

    def test_pdf_queues_for_the_chosen_listing(self):
        loc = self.submit(1, kind="pdf")
        self.workflow.tick()
        self.assertEqual(self.selections,[REF, REF])
        self.assertIn("Review your résumé".encode(),self.req(loc,1)[2])

    def test_google_access_check_cannot_take_uploads(self):
        self.portal.allow_uploads = False
        self.assertEqual(self.req("/match")[0],403)
        status,_,body=self.req("/match",1)
        self.assertEqual(status,200)
        self.assertIn(b"Google access confirmed",body)
        self.assertNotIn(b'type="file"',body)
        self.assertEqual(self.req("/match/start",1,method="POST",data=b"invalid")[0],404)


    def test_original_pdf_is_exact_and_account_private(self):
        loc = self.submit(1, kind="pdf")
        original = loc.replace("/draft","/original")
        status,_,data = self.req(original,1)
        self.assertEqual(status,200)
        self.assertEqual(data,resume_pdf({"personalInfo":{"name":"Fictional applicant"}}))
        self.assertEqual(self.req(original,2)[0],404)
        self.assertEqual(self.req(original)[0],403)
        self.workflow.tick()
        _,_,html = self.req(loc,1)
        self.assertIn(b"Download original PDF (unchanged)",html)
        _,erase=self.tokens(html)
        self.assertEqual(self.post("/match/erase",1,erase,loc.split("=")[1])[0],200)
        self.assertEqual(self.req(original,1)[0],404)

    def test_pdf_previews_bind_two_same_named_uploads_to_separate_drafts(self):
        originals = [resume_pdf({"personalInfo": {"name": "Original Fixture " + str(i)}}) for i in (1, 2)]
        one, two = [self.submit(i, kind="pdf", document=originals[i-1]) for i in (1, 2)]
        self.assertEqual(self.req(one.replace("/draft", "/pdf-preview"), 1)[0], 404)
        self.workflow.tick()
        self.workflow.tick()
        for user, own, other in ((1, one, two), (2, two, one)):
            status, _, html = self.req(own, user)
            self.assertEqual(status, 200)
            self.assertIn(sha256(originals[user-1]).hexdigest()[:12].encode(), html)
            self.assertNotIn(sha256(originals[2-user]).hexdigest()[:12].encode(), html)
            self.assertIn(b"Preview app-template PDF", html)
            self.assertIn(b"Preview original PDF", html)
            inline_original = own.replace("/draft", "/original-preview")
            inline_tailored = own.replace("/draft", "/pdf-preview")
            self.assertEqual(self.req(inline_original, user, disposition="inline")[2], originals[user-1])
            self.assertEqual(self.req(own.replace("/draft", "/original"), user, disposition="attachment", filename="original-resume.pdf")[2], originals[user-1])
            self.assertEqual(self.req(own.replace("/draft", "/pdf"), user)[0], 404)
            self.assertEqual(self.tenant["matcher-" + ("one" if user == 1 else "two")].source_document, originals[user-1])
            tailored = self.req(inline_tailored, user, disposition="inline")[2]
            self.assertNotEqual(tailored, originals[user-1])
            self.assertIn(f"Fictional Applicant {user}", PdfReader(BytesIO(tailored)).pages[0].extract_text())
            for path in ("/original-preview", "/pdf-preview"):
                self.assertEqual(self.req(other.replace("/draft", path), user)[0], 404)
                self.assertEqual(self.req(own.replace("/draft", path))[0], 403)
            approval, _ = self.tokens(html)
            self.assertEqual(self.post("/match/approve", user, approval, own.split("=")[1])[0], 303)
            self.workflow.tick()
            self.assertEqual(self.req(own.replace("/draft", "/pdf"), user, disposition="attachment", filename="app-template-resume.pdf")[2], tailored)

    def test_pdf_is_original_first_with_literal_suggestions_and_opt_in_template(self):
        literal = "- Designed Python APIs for a synthetic reporting team."
        source = [literal, "- Documented recovery steps for on-call engineers."]
        loc = self.submit(1, kind="pdf")
        self.workflow.tick()
        snapshot = {"personalInfo": {"name":"Fictional Applicant 1"}, "customSections": {
            "pdf_source": {"sectionType":"text", "text":"\n".join(source)},
            "pdf_matches": {"sectionType":"text", "text":literal}}}
        with self.workflow.lock:
            self.workflow.drafts["matcher-one"].review = snapshot
        _, _, html = self.req(loc, 1)
        self.assertIn(b"Not applied to your PDF",html)
        self.assertIn(literal.encode(),html)
        self.assertIn(b"Suggestions for this role",html)
        self.assertIn(b'<details class="template-choice">',html)
        self.assertLess(html.index(b"Preview original PDF"),html.index(b"Preview app-template PDF"))
        self.assertNotIn(b"Download app-template PDF",html)
        self.assertEqual(self.req(loc.replace("/draft","/pdf"),1)[0],404)
        preview = self.req(loc.replace("/draft","/pdf-preview"),1,disposition="inline")[2]
        pages = PdfReader(BytesIO(preview)).pages
        text = " ".join(page.extract_text() for page in pages)
        self.assertEqual(text.count("Designed Python APIs"),1)
        self.assertIn("Documented recovery steps",text)
        self.assertNotIn("Match highlights",text)
        approve,_ = self.tokens(html)
        self.assertEqual(self.post("/match/approve",1,approve,loc.split("=")[1])[0],303)
        self.workflow.tick()
        self.assertIn(b"Download app-template PDF",self.req(loc,1)[2])
        self.assertEqual(self.req(loc.replace("/draft","/pdf"),1,disposition="attachment")[2],preview)
        self.assertEqual(self.req(loc.replace("/draft","/pdf"),2)[0],404)
        with self.workflow.lock:
            self.workflow.drafts["matcher-one"].review["summary"] = "The review changed after approval."
        self.assertEqual(self.req(loc.replace("/draft","/pdf"),1)[0],404)
        _, _, changed = self.req(loc,1)
        self.assertNotIn(b"Download app-template PDF",changed)
        self.assertIn(b"Approve app-template PDF",changed)

    def test_removed_account_loses_access_without_affecting_teammate(self):
        one, two = self.submit(1), self.submit(2)
        self.workflow.tick()
        self.workflow.tick()
        self.assertEqual(self.req(one, 1)[0], 200)
        self.assertEqual(self.req(two, 2)[0], 200)
        del self.boundary.allowed["one@example.test"]
        for route in ("/match", one, one.replace("/draft", "/pdf"), one.replace("/draft", "/original")):
            with self.subTest(route=route):
                self.assertEqual(self.req(route, 1)[0], 403)
        self.assertEqual(self.req(two, 2)[0], 200)

    def test_expired_google_identity_cannot_open_portal(self):
        self.assertEqual(self.req("/match", 1)[0], 200)
        self.now = 2801  # Past the synthetic Google token expiry.
        self.assertEqual(self.req("/match", 1)[0], 403)

    def test_interview_preparation_is_private_and_saved_role_specific(self):
        other = REF + "-other"
        def loader(ref):
            return Listing("Platform engineer" if ref == other else "Backend developer",
                           "Second Co." if ref == other else "First Co.",
                           "Kubernetes deployments required." if ref == other else
                           "Python APIs required. Database migrations required.", "https://example.test")
        self.workflow.listing_loader = loader
        routes = ["/match/interview?" + urlencode({"listing": ref}) for ref in (REF, other)]
        self.assertEqual(self.req(routes[0])[0],403)
        self.assertIn(b"Not saved to your application tracker",self.req(routes[0],1)[2])
        def save(action,value):
            _, _, page = self.req("/match/career",1)
            token = self.tokens(page)[0].decode()
            return self.req("/match/career/save",1,method="POST",
                            data=urlencode({"csrf":token,"action":action,"value":value}),
                            mime="application/x-www-form-urlencoded")[0]
        self.assertEqual(save("track",REF),303)
        self.assertIn(b"No matching saved example",self.req(routes[0],1)[2])
        self.assertNotIn(b"Tracker status:",self.req(routes[0],2)[2])
        self.assertEqual(save("fact","Built Python APIs for weekly reporting"),303)
        self.assertEqual(save("track",other),303)
        first = self.req(routes[0],1)[2]
        second = self.req(routes[1],1)[2]
        self.assertIn(b"Python APIs required.",first)
        self.assertIn(b"Built Python APIs for weekly reporting",first)
        self.assertIn(b"Database migrations required.",first)
        self.assertIn(b"Kubernetes deployments required.",second)
        self.assertNotIn(b"Built Python APIs for weekly reporting",second)
        def gone(_):
            raise ValueError("Expired fixture listing")
        self.workflow.listing_loader=gone
        self.assertIn(b"General practice prompt",self.req(routes[0],1)[2])

    def test_interview_reuses_only_same_role_owned_draft_and_preserves_filter(self):
        self.workflow.listing_loader = lambda _: Listing("Backend developer","Fixture Co.",
            "Python APIs required. Database migrations required.", "https://example.test")
        back="/jobs?q=Backend&page=2"
        route="/match/interview?"+urlencode({"listing":REF,"back":back})
        first=self.req(route,1)[2]
        self.assertIn(b"No active r",first)
        self.assertIn(b"Preparation checklist",first)
        self.assertIn(b"/jobs?q=Backend&amp;page=2",first)
        self.assertIn(b"No interview is scheduled",first)
        loc=self.submit(1,back=back)
        self.workflow.tick()
        with self.workflow.lock:
            self.workflow.drafts["matcher-one"].review["workExperience"] = [
                {"description":["Built Python APIs for fictional widgets"]}]
        first=self.req(route,1)[2]
        self.assertIn(b"Built Python APIs for fictional widgets",first)
        self.assertIn(loc.encode(),first)
        self.assertEqual(first,self.req(route,1)[2])
        self.assertNotIn(b"fictional widgets",self.req(route,2)[2])
        other="/match/interview?"+urlencode({"listing":REF+"-other"})
        self.assertNotIn(b"fictional widgets",self.req(other,1)[2])
        self.assertNotIn(loc.encode(),self.req(other,1)[2])
        self.assertEqual(self.req(loc,2)[0],404)
        self.assertNotIn(b"https://evil.test",self.req("/match/interview?"+urlencode({"listing":REF,"back":"https://evil.test"}),1)[2])
        self.workflow.listing_loader=lambda _: (_ for _ in ()).throw(ValueError("expired"))
        self.assertEqual(self.req(other,1)[0],404)

    def practice_fields(self, page, operation="save", index=0):
        forms = re.findall(rb'<form action="/match/interview/save"[^>]*>(.*?)</form>', page, re.S)
        fields = [{k.decode(): unescape(v.decode()) for k, v in re.findall(
            rb'<input type="hidden" name="([^"]+)" value="([^"]*)">', form)} for form in forms]
        return [f for f in fields if f.get("operation") == operation][index]

    def post_practice(self, user, fields, **changes):
        return self.req("/match/interview/save", user, method="POST", data=urlencode({**fields, **changes}),
                        mime="application/x-www-form-urlencoded")

    def test_practice_answers_private_progress_and_manual_review(self):
        self.workflow.listing_loader = lambda _: Listing("Backend developer", "Fixture Co.",
            "Python APIs required. Database migrations required.", "https://example.test")
        back = "/jobs?q=Backend&page=2&city=bengaluru"
        route = "/match/interview?" + urlencode({"listing": REF, "back": back})
        first = self.req(route, 1)[2]
        self.assertIn(b"0 of 2 saved", first)
        fields = self.practice_fields(first)
        draft = {"situation": "Fixture <script>challenge</script>", "contribution": "", "outcome": "",
                 "stage": "Draft"}
        status, location, _ = self.post_practice(1, fields, **draft)
        self.assertEqual(status, 303)
        self.assertEqual(location, route + "#prompt-" + fields["prompt"])
        current = self.req(route, 1)[2]
        self.assertIn(b"1 of 2 saved", current)
        self.assertIn(b"&lt;script&gt;challenge&lt;/script&gt;", current)
        self.assertNotIn(b"<script>challenge", current)
        self.assertIn(b"Next: add your contribution, the result and supporting evidence.", current)
        self.assertNotIn(b"Fixture &lt;script", self.req(route, 2)[2])
        own = self.practice_fields(current)
        other = self.practice_fields(self.req(route, 2)[2])
        forged = self.post_practice(2, other, **{**draft, "revision": own["revision"]})
        self.assertEqual(forged[0], 409)
        old_tab = self.post_practice(1, fields, **{**draft, "situation": "Stale overwrite"})
        self.assertEqual(old_tab[0], 409)
        self.assertEqual(self.post_practice(1, own, **{**draft, "stage": "Rehearsed"})[0], 400)
        finished = {**draft, "contribution": "Implemented idempotent writes", "outcome": "Fixture tests",
                    "stage": "Rehearsed"}
        self.assertEqual(self.post_practice(1, own, **finished)[0], 303)
        current = self.req(route, 1)[2]
        self.assertIn("1 of 2 saved · 1 rehearsed".encode(), current)
        self.assertIn(b"All three sections are filled in", current)
        self.assertIn(b"not a score", current)
        self.assertIn(b"Resume practice", self.req("/match/career", 1)[2])
        self.assertNotIn(b"Resume practice", self.req("/match/career", 2)[2])
        records = json.loads(self.req("/match/career/export", 1)[2])
        self.assertEqual(records, [{"kind": "practice", "status": "Rehearsed", "value": {
            "listing": REF, "role": "Backend developer · Fixture Co.", "requirement": "Python APIs required.",
            "situation": finished["situation"], "contribution": finished["contribution"], "outcome": finished["outcome"],
            "study": {"history": [{"date":"2027-01-02","event":"Draft saved"},
                                  {"date":"2027-01-02","event":"Rehearsed"}],
                      "interval": 0, "due":"2027-01-03"}}}])
        self.assertEqual(json.loads(self.req("/match/career/export", 2)[2]), [])
        self.assertEqual(self.post_practice(1, own, **finished)[0], 409)
        self.assertEqual(self.post_practice(2, other, **{**draft, "listing": REF + "-other"})[0], 409)
        self.assertEqual(self.req(route, 1)[0], 200)
        self.assertEqual(self.req(route)[0], 403)

    def test_practice_changed_and_expired_role_preserves_only_own_archived_notes(self):
        self.workflow.listing_loader = lambda _: Listing("Backend developer", "Fixture Co.",
            "Python APIs required.", "https://example.test")
        route = "/match/interview?" + urlencode({"listing": REF})
        draft = {"situation": "First unique example", "contribution": "", "outcome": "", "stage": "Draft"}
        fields = self.practice_fields(self.req(route, 1)[2])
        self.assertEqual(self.post_practice(1, fields, **draft)[0], 303)
        prior = self.practice_fields(self.req(route, 1)[2])
        self.workflow.listing_loader = lambda _: Listing("Backend developer", "Fixture Co.",
            "Kubernetes deployments required.", "https://example.test")
        current = self.req(route, 1)[2]
        self.assertIn(b"Earlier practice answers", current)
        self.assertIn(b"Previous listing wording", current)
        self.assertIn(b"First unique example", current)
        self.assertIn(b"0 of 1 saved", current)
        self.assertNotEqual(prior["prompt"], self.practice_fields(current)["prompt"])
        self.assertEqual(self.post_practice(1, prior, **draft)[0], 409)
        self.workflow.listing_loader = lambda _: (_ for _ in ()).throw(ValueError("expired fixture"))
        current = self.req(route, 1)[2]
        self.assertIn(b"General practice prompt", current)
        self.assertIn(b"First unique example", current)
        self.assertEqual(self.req(route, 2)[0], 404)
        deletion = self.practice_fields(current, "delete")
        self.assertEqual(self.post_practice(1, {**deletion, "revision": "0"*32})[0], 409)
        self.assertEqual(self.post_practice(1, deletion)[0], 303)
        self.assertEqual(self.req(route, 1)[0], 404)
        self.assertEqual(json.loads(self.req("/match/career/export", 1)[2]), [])

    def test_practice_validation_limits_and_delete_all(self):
        self.workflow.listing_loader = lambda _: Listing("Backend developer", "Fixture Co.",
            "Python APIs required. Database migrations required.", "https://example.test")
        route = "/match/interview?" + urlencode({"listing": REF})
        first, second = [self.practice_fields(self.req(route, 1)[2], index=i) for i in (0,1)]
        blank = {"situation": "", "contribution": "", "outcome": "", "stage": "Draft"}
        self.assertEqual(self.post_practice(1, first, **blank)[0], 400)
        draft = {**blank,"situation":"Private Unicode example 💡"}
        self.assertEqual(self.post_practice(1, first, **{**draft,"situation":"x"*401})[0],400)
        self.assertEqual(self.post_practice(1, first, **{**draft,"situation":"bad\x00text"})[0],400)
        self.assertEqual(self.post_practice(1, first, **{**draft,"stage":"Approved by employer"})[0],400)
        self.assertEqual(self.post_practice(1, first, **{**draft,"csrf":"invalid"})[0],403)
        self.assertEqual(self.post_practice(2, first, **draft)[0],403)
        self.assertEqual(self.post_practice(1, first, **{**draft,"prompt":"0"*64})[0],409)
        self.assertEqual(self.post_practice(1, first, **{**draft,"extra":"field"})[0],400)
        with patch("matcher_career.PRACTICE_LIMIT", 1):
            self.assertEqual(self.post_practice(1, first, **draft)[0],303)
            self.assertEqual(self.post_practice(1, second, **draft)[0],400)
            other = self.practice_fields(self.req(route, 2)[2])
            self.assertEqual(self.post_practice(2, other, **{**draft,"situation":"Other account"})[0],303)
        # Reopening the same file preserves owner data, and clear deletes only caller's notes.
        self.portal.career = CareerWorkspace.open_private(self.career_dir / "career.sqlite")
        self.assertIn("Private Unicode example 💡".encode(), self.req(route, 1)[2])
        page = self.req("/match/career", 1)[2]
        token = re.search(rb'<form action="/match/career/save"[^>]*><input type="hidden" name="csrf" value="([^"]+)"', page)[1].decode()
        self.assertEqual(self.req("/match/career/save", 1, method="POST", data=urlencode(
            {"action":"clear","value":"CLEAR","csrf":token}), mime="application/x-www-form-urlencoded")[0],303)
        self.assertEqual(json.loads(self.req("/match/career/export", 1)[2]),[])
        self.assertIn(b"Other account", self.req(route, 2)[2])
        self.portal.career = None
        self.assertIn(b"Practice storage is unavailable", self.req(route, 1)[2])
        self.assertNotIn(b'Save practice answer', self.req(route, 1)[2])
        self.assertEqual(self.post_practice(1, first, **draft)[0],503)

    def test_practice_concurrent_save_and_legacy_career_storage_compatibility(self):
        self.workflow.listing_loader = lambda _: Listing("Backend developer", "Fixture Co.",
            "Python APIs required.", "https://example.test")
        route = "/match/interview?" + urlencode({"listing": REF})
        fields = self.practice_fields(self.req(route, 1)[2])
        draft = {"contribution": "My work", "outcome": "Verified fixture", "stage": "Rehearsed"}
        def submit(situation):
            return self.post_practice(1, fields, **draft, situation=situation)[0]
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(submit, ("one first tab", "one second tab")), [303, 409])
        current = self.req(route, 1)[2]
        self.assertIn("1 of 1 saved · 1 rehearsed".encode(), current)
        other = self.practice_fields(self.req(route, 2)[2])
        self.assertEqual(self.post_practice(2, other, **draft, situation="other account")[0], 303)
        own = self.practice_fields(current)
        # Generic tracker/fact removal cannot bypass practice's revision check.
        token = self.tokens(self.req("/match/career", 1)[2])[0].decode()
        self.assertEqual(self.req("/match/career/save", 1, method="POST", data=urlencode(
            {"action": "remove", "value": own["prompt"], "csrf": token}),
            mime="application/x-www-form-urlencoded")[0], 303)
        self.assertIn(b"1 of 1 saved", self.req(route, 1)[2])
        # The previous version exported and deleted all same-account rows in this
        # unchanged SQLite table. Its owner-scoped data controls still cover notes.
        with closing(sqlite3.connect(self.career_dir / "career.sqlite")) as db, db:
            self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(), [("private_career",)])
            account = "https://accounts.google.com|one"
            old_export = db.execute("SELECT id,kind,value,status FROM private_career WHERE account=? ORDER BY rowid DESC",
                                    (account,)).fetchall()
            self.assertEqual(len(old_export), 1)
            self.assertEqual(old_export[0][1], "practice")
            self.assertEqual(json.loads(old_export[0][2])["outcome"], "Verified fixture")
            db.execute("PRAGMA secure_delete = ON")
            db.execute("DELETE FROM private_career WHERE account=?", (account,))
        self.assertIn(b"0 of 1 saved", self.req(route, 1)[2])
        self.assertIn(b"other account", self.req(route, 2)[2])

    def test_next_practice_prioritizes_current_prompt_and_oldest_review(self):
        current = {
            "first": {"stage":"Rehearsed","study":{"due":"2027-01-02"}},
            "second": {"stage":"Rehearsed","study":{"due":"2027-01-01"}},
            "draft": {"stage":"Draft"},
            "archived": {"stage":"Rehearsed","study":{"due":"2026-12-31"}},
        }
        today = date(2027,1,2)
        self.assertEqual(practice_next(["first","second","draft","new"],current,today)[0],"new")
        self.assertEqual(practice_next(["first","second","draft"],current,today)[0],"draft")
        self.assertEqual(practice_next(["first","second"],current,today)[0],"second")
        self.assertEqual(practice_next(["first"],current,date(2027,1,1)),(None,None))

    def test_study_due_schedule_explicit_private_review_and_reset(self):
        self.workflow.listing_loader = lambda _: Listing("Backend developer", "Fixture Co.",
            "Python APIs required. Database migrations required.", "https://example.test")
        route = "/match/interview?" + urlencode({"listing": REF, "back": "/jobs?q=Backend&page=2"})
        answer = {"situation": "Synthetic example", "contribution": "Owned regression tests",
                  "outcome": "Verified fixture", "stage": "Rehearsed"}

        def page(user=1):
            return self.req(route, user)[2]

        def review_fields():
            return self.practice_fields(page(), operation="review")

        def exported():
            return json.loads(self.req("/match/career/export", 1)[2])[0]["value"]

        first = self.practice_fields(page())
        self.assertIn(b"2 unanswered", page())
        self.assertIn(b"Start an unanswered prompt", page())
        self.assertEqual(self.post_practice(1, first, **answer)[0], 303)
        self.assertIn(b"Next review: 2027-01-03 UTC", page())
        self.assertNotIn(b"Log rehearsal", page())
        self.assertEqual(exported()["study"]["due"], "2027-01-03")
        current = self.practice_fields(page())
        # A normal no-op save must not silently advance the schedule or history.
        self.assertEqual(self.post_practice(1, current, **answer)[0], 303)
        self.assertEqual(len(exported()["study"]["history"]), 1)
        current = self.practice_fields(page())
        self.assertEqual(self.post_practice(1, {**current, "operation":"review"})[0], 400)
        # Review action may not smuggle answer text or an arbitrary due date.
        self.assertEqual(self.post_practice(1, {**current, "operation":"review"}, **answer)[0], 400)
        self.assertEqual(self.post_practice(1, {**current, "operation":"review"}, due="2030-01-01")[0], 400)

        self.study_day = date(2027, 1, 3)
        self.assertIn(b"1 review due", page())
        self.assertIn(b"Log rehearsal", page())
        self.assertIn(b"1 saved review candidate due", self.req("/match/career", 1)[2])
        due = review_fields()
        own = self.practice_fields(page())
        other = self.practice_fields(page(2))
        self.assertEqual(self.post_practice(2, due)[0], 403)
        self.assertEqual(self.post_practice(2, {**other,"operation":"review","revision":due["revision"]})[0], 409)
        self.assertEqual(self.post_practice(1, {**due,"listing":REF+"-other"})[0], 409)
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(lambda _: self.post_practice(1, due)[0], range(2)), [303,409])
        self.assertEqual(self.post_practice(1, own, **answer)[0], 409)
        saved = exported()
        self.assertEqual(saved["study"]["due"], "2027-01-06")
        self.assertEqual(saved["outcome"], answer["outcome"])
        self.assertEqual(saved["study"]["history"][-1], {"date":"2027-01-03","event":"Reviewed"})
        self.assertNotIn(b"Verified fixture", page(2))
        self.assertEqual(json.loads(self.req("/match/career/export", 2)[2]), [])
        # 7 then 14 days, with capped history (no answer copies).
        self.study_day = date(2027, 1, 6)
        self.assertEqual(self.post_practice(1, review_fields())[0],303)
        self.assertEqual(exported()["study"]["due"],"2027-01-13")
        self.study_day = date(2027, 1, 13)
        self.assertEqual(self.post_practice(1, review_fields())[0],303)
        self.assertEqual(exported()["study"]["due"],"2027-01-27")
        for _ in range(8):
            self.study_day += timedelta(days=14)
            self.assertEqual(self.post_practice(1, review_fields())[0],303)
        self.assertEqual(len(exported()["study"]["history"]),8)
        self.assertTrue(all(set(event)=={"date","event"} for event in exported()["study"]["history"]))

        current = self.practice_fields(page())
        self.assertEqual(self.post_practice(1,current,**{**answer,"stage":"Draft"})[0],303)
        saved = exported()
        self.assertIsNone(saved["study"]["due"])
        self.assertNotIn(b"Log rehearsal",page())
        current = self.practice_fields(page())
        self.assertEqual(self.post_practice(1,current,**{**answer,"contribution":"Updated verified claim"})[0],303)
        self.assertEqual(exported()["study"]["due"],(self.study_day+timedelta(days=1)).isoformat())
        self.assertEqual(exported()["study"]["interval"],0)

    def test_legacy_answer_and_archived_reviews_are_not_current_progress(self):
        self.workflow.listing_loader = lambda _: Listing("Backend developer", "Fixture Co.",
            "Python APIs required.", "https://example.test")
        route = "/match/interview?" + urlencode({"listing":REF})
        fields = self.practice_fields(self.req(route,1)[2])
        answer={"situation":"Synthetic context","contribution":"Wrote tests","outcome":"Passed tests","stage":"Rehearsed"}
        self.assertEqual(self.post_practice(1,fields,**answer)[0],303)
        # Simulate the previous gateway saving an answer without study metadata.
        with closing(sqlite3.connect(self.career_dir / "career.sqlite")) as db, db:
            data = json.loads(db.execute("SELECT value FROM private_career WHERE kind='practice'").fetchone()[0])
            del data["study"]
            db.execute("UPDATE private_career SET value=? WHERE kind='practice'",(json.dumps(data),))
        current = self.req(route,1)[2]
        self.assertIn(b"Review due", current)
        self.assertIn(b"no previous review date",current)
        review = self.practice_fields(current,"review")
        self.assertEqual(self.post_practice(1,review)[0],303)
        self.assertIn(b"Next review: 2027-01-03 UTC", self.req(route,1)[2])
        self.study_day = date(2027,1,3)
        current = self.req(route,1)[2]
        self.assertIn(b"Rehearse a due answer",current)
        review = self.practice_fields(current,"review")
        self.workflow.listing_loader = lambda _: Listing("Backend developer","Fixture Co.",
            "Kubernetes deployments required.", "https://example.test")
        changed = self.req(route,1)[2]
        self.assertIn(b"0 of 1 saved",changed)
        self.assertIn(b"0 reviews due",changed)
        self.assertIn(b"Earlier practice answers",changed)
        self.assertIn(b"Recent practice activity",changed)
        self.assertNotIn(b"Log rehearsal",changed)
        self.assertEqual(self.post_practice(1,review)[0],409)
        self.assertNotIn(b"Recent practice activity",self.req(route,2)[2])

    def test_practice_role_limit_bounds_account_not_other_users(self):
        self.workflow.listing_loader = lambda _: Listing("Backend developer", "Fixture Co.",
            "Python APIs required.", "https://example.test")
        route = "/match/interview?" + urlencode({"listing": REF})
        other_role = "/match/interview?" + urlencode({"listing": REF+"-other"})
        answer = {"situation":"Private fixture", "contribution":"", "outcome":"", "stage":"Draft"}
        with patch("matcher_career.PRACTICE_ROLE_LIMIT", 1):
            first = self.practice_fields(self.req(route, 1)[2])
            second = self.practice_fields(self.req(other_role, 1)[2])
            self.assertEqual(self.post_practice(1, first, **answer)[0],303)
            self.assertEqual(self.post_practice(1, second, **answer)[0],400)
            other = self.practice_fields(self.req(other_role, 2)[2])
            self.assertEqual(self.post_practice(2, other, **answer)[0],303)

    def test_career_preparation_and_private_data_controls(self):
        def save(user, action, value, **extra):
            status, _, page = self.req("/match/career", user)
            self.assertEqual(status, 200)
            tokens = re.findall(b'action="/match/career/save"[^>]*><input type="hidden" name="csrf" value="([^"]+)"', page)
            self.assertTrue(tokens)
            data = urlencode({"action":action,"value":value,"csrf":tokens[0].decode(),**extra})
            return self.req("/match/career/save", user, method="POST", data=data, mime="application/x-www-form-urlencoded")
        self.workflow.listing_loader = lambda _: Listing("Backend developer", "Fixture Co.",
            "Python APIs experience required. Annual compensation 25–30 LPA.", "https://example.test",
            "Full time", "", 1000, 2600, 1100)
        self.assertEqual(self.req("/match/career")[0], 403)
        self.assertEqual(save(1, "fact", "Designed Python APIs for reporting")[0], 303)
        self.assertEqual(save(1, "salary", "20-30")[0], 303)
        status, _, fit = self.req("/match/fit?" + urlencode({"listing":REF}), 1)
        self.assertEqual(status, 200)
        self.assertIn(b"Saved facts to check: Designed Python APIs", fit)
        self.assertIn(b"Overlaps your", fit)
        self.assertIn(b"India eligibility confirmed", fit)
        self.assertIn(b"Source updated 01 Jan 1970", fit)
        self.assertNotIn(b"Posted ", fit)
        self.assertNotIn(b"Designed Python APIs", self.req("/match/fit?" + urlencode({"listing":REF}), 2)[2])
        self.assertEqual(save(1, "track", REF)[0], 303)
        raw = self.req("/match/career/export", 1)[2]
        self.assertIn(b"Backend developer", raw)
        self.assertEqual(json.loads(self.req("/match/career/export", 2)[2]), [])
        _, _, home = self.req("/match/career", 1)
        ident, = re.findall(b'name="id" value="([a-f0-9]{32})"', home)
        self.assertEqual(save(2, "edit", "Unrelated fact", id=ident.decode())[0], 303)
        self.assertIn(b"Designed Python APIs", self.req("/match/career/export", 1)[2])
        self.assertEqual(save(1, "edit", "Maintained Python APIs for reporting", id=ident.decode())[0], 303)
        self.assertIn(b"Maintained Python APIs", self.req("/match/career/export", 1)[2])
        self.assertEqual(save(1, "clear", "CLEAR")[0], 303)
        self.assertEqual(json.loads(self.req("/match/career/export", 1)[2]), [])

    def test_career_salary_with_no_annual_basis_is_unknown(self):
        self.workflow.listing_loader = lambda _: Listing("Backend developer", "Fixture Co.",
            "Python APIs experience required. Compensation ₹25.", "https://example.test")
        status, _, fit = self.req("/match/fit?" + urlencode({"listing":REF}), 1)
        self.assertEqual(status, 200)
        self.assertIn(b"Unknown for comparison", fit)
        self.assertIn(b"Source update date not listed", fit)
        self.assertNotIn(b"Posted ", fit)
        self.assertIn(b"No matching saved fact", fit)
        self.assertNotIn(b"No fit", fit)


    def test_career_conflicting_source_update_date_not_presented_as_fresh(self):
        self.workflow.listing_loader = lambda _: Listing("Backend developer", "Fixture Co.",
            "Python APIs experience required.", "https://example.test",
            "Full time", "", 1200, 2600, 1100)
        status, _, fit = self.req("/match/fit?" + urlencode({"listing": REF}), 1)
        self.assertEqual(status, 200)
        self.assertIn(b"Source dates disagree", fit)
        self.assertNotIn(b"Source updated ", fit)
        self.assertNotIn(b"Posted ", fit)

    def test_career_unverified_listing_is_not_called_open(self):
        def unavailable(_):
            raise ValueError("This listing is no longer open.")
        self.workflow.listing_loader = unavailable
        status, _, fit = self.req("/match/fit?" + urlencode({"listing":REF}), 1)
        self.assertEqual(status, 400)
        self.assertIn(b"Listing could not be verified", fit)
        self.assertNotIn(b"India eligibility confirmed", fit)
        self.assertNotIn(b"Save to my tracker", fit)


    def test_career_survives_gateway_restart_and_delete_stays_account_scoped(self):
        bank = self.portal.career
        one = "https://accounts.google.com|one"
        two = "https://accounts.google.com|two"
        bank.edit(one, "fact", "Verified synthetic fact for first account")
        bank.edit(two, "fact", "Verified synthetic fact for second account")
        # Recreate both the gateway and database handle with the same private file.
        self.portal.shutdown()
        self.portal.server_close()
        self.portal = Portal(("127.0.0.1",0), self.boundary, self.workflow,b"t"*32,
                             career=CareerWorkspace.open_private(self.career_dir / "career.sqlite"))
        thread = Thread(target=self.portal.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join,3)
        self.addCleanup(self.portal.server_close)
        self.addCleanup(self.portal.shutdown)
        self.assertIn(b"first account", self.req("/match/career/export", 1)[2])
        self.assertNotIn(b"second account", self.req("/match/career/export", 1)[2])
        _, _, html = self.req("/match/career", 1)
        token = self.tokens(html)[0]
        data = urlencode({"csrf":token.decode(),"action":"clear","value":"CLEAR"})
        self.assertEqual(self.req("/match/career/save", 1, method="POST", data=data,
                                 mime="application/x-www-form-urlencoded")[0], 303)
        self.assertEqual(json.loads(self.req("/match/career/export", 1)[2]), [])
        self.assertIn(b"second account", self.req("/match/career/export", 2)[2])

    def test_missing_career_storage_does_not_block_matcher(self):
        self.portal.career = None
        self.assertEqual(self.req("/match/career", 1)[0],503)
        self.assertEqual(self.req("/match", 1)[0],200)

    def test_career_storage_rejects_unowned_modes_and_symlinks(self):
        wrong = self.career_dir / "open"
        wrong.mkdir(mode=0o755)
        with self.assertRaises(ValueError):
            CareerWorkspace.open_private(wrong / "career.sqlite")
        aliased = self.career_dir / "alias.sqlite"
        aliased.symlink_to(self.career_dir / "career.sqlite")
        with self.assertRaises(OSError):
            CareerWorkspace.open_private(aliased)
