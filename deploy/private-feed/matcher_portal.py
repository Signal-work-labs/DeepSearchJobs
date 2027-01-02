"""Private, Google-verified HTTP portal; no test identity mode."""
from datetime import datetime, timezone
from email import policy
from email.parser import BytesParser
from html import escape
from http.server import BaseHTTPRequestHandler
from bounded_http import BoundedHTTPServer
import json
import re
import sqlite3
from urllib.parse import parse_qs, urlencode, urlsplit

from matcher_adapter import csrf_token, verify_csrf
from matcher_career import (STATUSES, PRACTICE_TEXT_LIMIT, PracticeConflict,
                            practice_due, practice_next, practice_prompt_id, practice_today, role_fit, salary_evidence)
from matcher_pdf_sections import source_pdf_sections
from matcher_pdf_layout import arranged_pdf_layout
from matcher_listings import ORIGIN, PATH
from app import jobs_return
from matcher_queue import QueueFull
from matcher_upload_guard import COMPRESSED

GET = {"/match", "/match/draft", "/match/pdf", "/match/original", "/match/original-preview", "/match/pdf-preview", "/match/fit", "/match/career", "/match/career/export"}
POST = {"/match/start", "/match/approve", "/match/erase", "/match/career/save", "/match/interview/save"}
DRAFT = re.compile(r"[0-9a-f]{32}\Z")
PROMPT = re.compile(r"[0-9a-f]{64}\Z")
MULTIPART = re.compile(r'multipart/form-data;\s*boundary=("?[A-Za-z0-9._-]{1,70}"?)\Z', re.IGNORECASE)

STYLE = b""".practice-note{margin-bottom:.7rem}.practice-prompt q{overflow-wrap:anywhere}
.practice-prompt{scroll-margin-top:1rem}.practice-prompt h2{margin-top:0}.practice-prompt .answer-fields{display:grid;gap:.6rem}
.practice-prompt .answer-fields>div{min-width:0}.practice-prompt .answer-fields label{margin-top:0}
.practice-progress{display:flex;flex-wrap:wrap;gap:.55rem 1.2rem;align-items:center;background:var(--shade);border:1px solid var(--line);border-radius:.6rem;padding:.8rem 1rem}
.practice-progress p{margin:0}.practice-history ol{padding-left:1.25rem}.practice-history li{overflow-wrap:anywhere}.practice-progress progress{width:100%;max-width:16rem;height:.8rem;accent-color:var(--accent)}
.practice-prompt .status{font-weight:650;color:var(--accent);margin-bottom:.3rem}.practice-archive dd{margin:0 0 .65rem;white-space:pre-wrap;overflow-wrap:anywhere}
@media(min-width:75rem){.practice-prompt .answer-fields{grid-template-columns:repeat(3,minmax(0,1fr))}}
.pdf-review{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.35fr);gap:.75rem;align-items:start}
.pdf-review section{margin:0}.pdf-review h2{margin-top:0}.pdf-review blockquote{margin:.4rem 0 .7rem;overflow-wrap:anywhere}.pdf-review ul{list-style:none;padding:0}
.template-choice{margin:1rem 0}.template-choice summary{cursor:pointer;padding:.7rem 0;min-height:44px;font-weight:650}
.template-choice summary:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
@media(max-width:630px){.pdf-review{grid-template-columns:1fr}}
.journey{display:flex;flex-wrap:wrap;gap:.25rem .8rem;list-style:none;padding:0;margin:.4rem 0 .9rem;color:var(--quiet);font-size:.86rem}.journey li{white-space:nowrap}.journey [aria-current=step]{font-weight:750;color:var(--accent);border-bottom:2px solid var(--accent)}.context-note{margin:.6rem 0;color:var(--quiet)}.fit-quick{padding-left:1.15rem;margin:.55rem 0}.fit-quick li+li{margin-top:.35rem}
*{box-sizing:border-box}
:root{color-scheme:light;--page:#f5f4ed;--ink:#202923;--quiet:#45544a;--line:#d4d7cb;--paper:#fffdf8;--accent:#294934;--shade:#eaf0e6}
body{margin:0;background:var(--page);color:var(--ink);font:1rem/1.55 system-ui,sans-serif}
main{max-width:50rem;margin:auto;padding:1.25rem 1.1rem 3rem}.workspace{max-width:68rem}
nav{display:flex;gap:1rem;flex-wrap:wrap;border-bottom:1px solid var(--line);margin-bottom:1.5rem;padding-bottom:.5rem}
nav a,.jump a{display:inline-flex;align-items:center;min-height:44px}a{color:var(--accent);text-underline-offset:.2em;text-decoration-thickness:1px}
h1,h2,h3,p,li,dd{overflow-wrap:anywhere}h1,h2,h3{line-height:1.2;margin:0;font-weight:700}
h1{font-size:2.15rem;letter-spacing:-.03em;margin-bottom:.65rem}h2{font-size:1.3rem;margin:1.2rem 0 .5rem}h3{font-size:1.05rem;margin-bottom:.35rem}
p{margin:.45rem 0 .8rem;max-width:70ch}small,.muted{color:var(--quiet)}.muted{font-size:.9rem}
section{padding:1rem;background:var(--paper);border:1px solid var(--line);border-radius:.7rem;margin:.65rem 0}
label{font-weight:650;display:block;margin:.55rem 0 .25rem}button,.button{display:inline-flex;align-items:center;min-height:44px;margin:.35rem 0;padding:.45rem .9rem;
border:1px solid var(--accent);border-radius:.4rem;background:var(--accent);color:white;font:inherit;font-weight:650;text-decoration:none;cursor:pointer}
button:hover,.button:hover{background:#1b3525}form{margin:0}input,textarea,select{max-width:100%;min-height:44px;font:inherit;border:1px solid #819287;border-radius:.4rem;padding:.45rem;color:var(--ink);background:#fff}
input[type=file]{width:100%}textarea{width:100%;resize:vertical}::placeholder{color:var(--quiet)}:focus-visible{outline:3px solid #376849;outline-offset:3px}
.subtle{background:transparent;color:var(--accent);border-color:#809387}.subtle:hover{background:var(--shade)}
.titleline{margin-bottom:5px}.jump,.actions{display:flex;flex-wrap:wrap;gap:.4rem 1rem;align-items:center}.jump{margin:.8rem 0 1.15rem}
.workspace-grid{display:grid;gap:1rem}.workspace-grid>div{min-width:0}.panel-head{display:flex;align-items:baseline;flex-wrap:wrap;justify-content:space-between;gap:.4rem}
section[aria-label] h2:first-child{margin-top:0}.label{font-size:.86rem;font-weight:700;color:var(--quiet);margin-right:.35rem}
.next{background:var(--shade);padding:.6rem .65rem;border-radius:.4rem;margin:.55rem 0}
.stage form{display:flex;flex-wrap:wrap;gap:.45rem .65rem;align-items:flex-end}.stage label{margin:0}.stage button{margin:0}.stage select{display:block;margin-top:.15rem}
details{margin-top:.65rem}summary{cursor:pointer;font-weight:650;min-height:44px;display:list-item;padding:.55rem 0}
.actions>a:not(.button){display:inline-flex;align-items:center;min-height:44px}.fit-meta{margin:.65rem 0;display:grid;gap:.45rem}
.fit-meta div{border-bottom:1px solid var(--line);padding:.38rem 0}.fit-meta dt{font-weight:650}.fit-meta dd{margin:0}
.fit-decision h2{margin:0 0 .35rem}.fit-decision p{margin:.25rem 0 .5rem}.requirements{padding-left:1.25rem}.requirements li{margin:.55rem 0}.requirements li p{margin:.3rem 0 0;color:var(--quiet)}
.empty{border:1px dashed #8e9a8d;border-radius:.6rem;padding:1rem;margin:.6rem 0}.anchor{scroll-margin-top:1.1rem}
.skip{position:absolute;left:-9999px}.skip:focus{left:1rem;top:.5rem;z-index:2;background:var(--paper);padding:.45rem}
@media(min-width:48rem){main{padding:1.5rem 2rem 4rem}.workspace-grid{grid-template-columns:minmax(0,1.2fr) minmax(0,1fr);gap:1.5rem}.fit-meta{grid-template-columns:repeat(2,minmax(0,1fr))}}
"""
LIMITED = "Upload a PDF with selectable text (up to 5 pages) or a Word .docx, up to 2 MB. The draft stays in this workspace temporarily. No application is sent."


class Portal(BoundedHTTPServer):
    daemon_threads = True
    request_queue_size = 8

    def __init__(self, address, boundary, workflow, secret, *, allow_uploads=True, career=None):
        if not isinstance(secret, bytes) or len(secret) < 32:
            raise ValueError("Missing portal session secret")
        self.boundary, self.workflow, self.secret = boundary, workflow, secret
        self.allow_uploads, self.career = allow_uploads, career
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(7)

    def log_message(self, *_args):
        pass

    def respond(self, status, text, mime="text/html; charset=utf-8", location=None, download="tailored-resume.pdf", *, inline_pdf=False):
        raw = text.encode() if isinstance(text, str) else text
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if mime == "application/pdf" or mime == "application/json":
            disposition = "inline" if inline_pdf and mime == "application/pdf" else "attachment"
            self.send_header("Content-Disposition", f'{disposition}; filename="{download}"')
        if location:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(raw)

    def page(self, title, body, status=200, *, workspace=False):
        name = escape(title)
        return self.respond(status, '<!doctype html><html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{name} · Signalwork Jobs</title><link rel="stylesheet" href="/match/style.css">'
            '<a class="skip" href="#content">Skip to content</a>'
            f'<main class="{"workspace" if workspace else ""}"><nav aria-label="Jobs navigation"><a href="/jobs">India jobs</a>'
            f'<a href="/match/career">Career workspace</a></nav><h1 id="content" tabindex="-1">{name}</h1>{body}</main></html>')

    def journey(self, ref, back, step):
        # Context is always a locally canonicalized return path. No arbitrary URL.
        back=jobs_return(back)
        query=urlencode({"listing":ref, **({"back":back} if back!="/jobs" else {})})
        fit="/match/fit?"+query
        steps=("Find jobs","Review fit","Prepare résumé","Review & download","Apply manually")
        items=[]
        for index,label in enumerate(steps,1):
            current=' aria-current="step"' if index==step else ''
            if index==1:
                label=f'<a href="{escape(back,quote=True)}">Find jobs</a>'
            elif index==2 and step>2:
                label=f'<a href="{escape(fit,quote=True)}">Review fit</a>'
            items.append(f'<li{current}>{index}. {label}</li>')
        return f'<ol class="journey" aria-label="Application steps">{"".join(items)}</ol>'

    def interview_link(self, ref, back):
        return f'<a href="{escape(self.listing_link("/match/interview",ref,back),quote=True)}">Prepare for interview</a>'

    def selected_query(self, query):
        args=parse_qs(query,strict_parsing=True,max_num_fields=2)
        if set(args) not in ({"listing"},{"listing","back"}) or any(len(v)!=1 for v in args.values()):
            raise ValueError("Invalid request.")
        ref=args["listing"][0]
        if not PATH.fullmatch(ref):
            raise ValueError("Choose an India-eligible Jobs listing.")
        return ref,jobs_return(args.get("back",["/jobs"])[0])

    def listing_link(self, route, ref, back):
        back=jobs_return(back)
        return route+"?"+urlencode({"listing":ref,**({"back":back} if back!="/jobs" else {})})

    def form(self, route, label, *, fields=None, inner="", multipart=False, subtle=False):
        token = csrf_token(self.server.secret, self.identity.key, route, self.identity.session)
        values = {"csrf": token, **(fields or {})}
        hidden = "".join(f'<input type="hidden" name="{escape(k)}" value="{escape(v, quote=True)}">'
                         for k, v in values.items())
        enc = ' enctype="multipart/form-data"' if multipart else ""
        klass = ' class="subtle"' if subtle else ""
        return f'<form action="{route}" method="post"{enc}>{hidden}{inner}<button{klass}>{escape(label)}</button></form>'

    def read_form(self, route):
        sizes = self.headers.get_all("Content-Length") or []
        types = self.headers.get_all("Content-Type") or []
        if (self.headers.get_all("Transfer-Encoding") or len(types) != 1 or len(sizes) != 1
                or not re.fullmatch(r"[0-9]{1,8}", sizes[0])):
            raise ValueError("Invalid form.")
        size, ctype = int(sizes[0]), types[0]
        upload = route == "/match/start"
        practice = route == "/match/interview/save"
        if not 0 < size <= (COMPRESSED + 8192 if upload else 18_000 if practice else 2048):
            raise ValueError("The upload is too large.")
        if upload:
            if not MULTIPART.fullmatch(ctype):
                raise ValueError("A PDF or DOCX file is required.")
        elif ctype != "application/x-www-form-urlencoded":
            raise ValueError("Invalid form.")
        data = self.rfile.read(size)
        if len(data) != size:
            raise ValueError("The upload was incomplete.")
        if upload:
            msg = BytesParser(policy=policy.default).parsebytes(
                f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode("ascii") + data)
            if not msg.is_multipart() or msg.defects:
                raise ValueError("Invalid upload.")
            fields = {}
            for part in msg.iter_parts():
                key = part.get_param("name", header="Content-Disposition")
                if (part.is_multipart() or part.defects or key not in {"csrf", "listing", "document", "back"}
                        or key in fields or part.get_content_disposition() != "form-data"
                        or part.get_all("Content-Transfer-Encoding")):
                    raise ValueError("Invalid upload field.")
                value = part.get_payload(decode=True)
                if not isinstance(value, bytes):
                    raise ValueError("Invalid upload field.")
                if key == "document":
                    filename = part.get_filename() or ""
                    kind = filename.rsplit(".", 1)[-1].casefold() if "." in filename else ""
                    if kind not in {"docx", "pdf"}:
                        raise ValueError("A PDF or DOCX file is required.")
                    fields[key] = value
                    fields["kind"] = kind
                else:
                    if len(value) > 300:
                        raise ValueError("Invalid upload field.")
                    fields[key] = value.decode("utf-8")
        else:
            pairs = parse_qs(data.decode("ascii"), strict_parsing=True,
                             max_num_fields=10 if practice else 4 if route == "/match/career/save" else 2,
                             keep_blank_values=practice, errors="strict")
            if any(len(v) != 1 for v in pairs.values()):
                raise ValueError("Invalid form.")
            fields = {k: v[0] for k, v in pairs.items()}
        allowed = ({"csrf", "listing", "document", "kind"}, {"csrf", "listing", "document", "kind", "back"}) if upload else ({"csrf", "draft"},)
        if route == "/match/career/save":
            allowed = ({"csrf", "action", "value"}, {"csrf", "action", "value", "id"}, {"csrf", "action", "value", "back"})
        if practice:
            base = {"csrf", "listing", "back", "prompt", "revision", "operation"}
            allowed = (base, base | {"situation", "contribution", "outcome", "stage"})
            if fields.get("operation") == "save" and set(fields) != allowed[1]:
                raise ValueError("Missing practice answer fields.")
            if fields.get("operation") in {"delete", "review"} and set(fields) != allowed[0]:
                raise ValueError("Invalid practice action fields.")
        if set(fields) not in allowed:
            raise ValueError("Invalid form fields.")
        if not verify_csrf(fields["csrf"], self.server.secret, self.identity.key, route, self.identity.session):
            raise PermissionError("This form expired. Reopen the page and try again.")
        return fields

    def only_query(self, query, name):
        args = parse_qs(query, strict_parsing=True, max_num_fields=1)
        if set(args) != {name} or len(args[name]) != 1:
            raise ValueError("Invalid request.")
        return args[name][0]

    def original_first_pdf(self, ident, draft, original, erase):
        listing = draft["listing"]
        review = draft["review"]
        pdf_sections = source_pdf_sections(review)
        matches = next((lines for title, lines in pdf_sections or [] if title == "Relevant wording"), [])
        if matches:
            snippets = "".join(f'<li><blockquote>{escape(line)}</blockquote></li>' for line in matches)
            advice = ('<p>These quotes from your résumé share wording with the listing. '
                      'Consider moving the strongest relevant evidence higher.</p>'
                      f'<ul>{snippets}</ul><p class="muted">Word overlap is not a qualification check.</p>')
        else:
            advice = ('<p>No specific overlap was identified. Compare the employer’s requirements '
                      'with your experience and keep only claims you can substantiate.</p>')
        suggestions = ('<section aria-labelledby="pdf-suggestions"><h2 id="pdf-suggestions">Suggestions for this role</h2>'
                       '<p><strong>Not applied to your PDF.</strong> Edit your original Word, Docs, or design file '
                       'and export it again to preserve its layout.</p>' + advice + '</section>')
        if review.get("customSections") and not pdf_sections:
            template = '<p class="muted">The app template is not available for this résumé. Your original remains available.</p>'
        else:
            preview = (f'<p><a href="/match/pdf-preview?draft={ident}" target="_blank" rel="noopener noreferrer">'
                       'Preview app-template PDF ↗</a></p>')
            export = (f'<a class="button" href="/match/pdf?draft={ident}">Download app-template PDF</a>'
                      if draft["state"] == "approved" else
                      self.form("/match/approve", "Approve app-template PDF", fields={"draft": ident}))
            template = ('<details class="template-choice"><summary>Optional: use the app’s single-column PDF template</summary>'
                        '<p>This separate copy is rebuilt from extracted text. It won’t keep the original layout, '
                        'fonts, or page count. Check the preview before choosing to use it.</p>' +
                        preview + export + '</details>')
        return self.page("Review your résumé", self.journey(draft["listing_ref"],draft.get("return_to"),4)+f'<p>For <strong>{escape(listing.title)}</strong> · {escape(listing.company)}</p>'
                         f'<div class="pdf-review">{original}{suggestions}</div>' +
                         '<p class="muted">Nothing has been submitted.</p>' + template +
                         f'<p><a href="{escape(listing.apply_url, quote=True)}" target="_blank" rel="noopener noreferrer">'
                         'Open employer application ↗</a></p><p>' +
                         self.interview_link(draft["listing_ref"],draft.get("return_to")) +
                         ' — optional practice, whether or not you have applied.</p>' + erase)

    def draft_ui(self, ident, draft):
        link = "/match/draft?draft=" + ident
        erase = self.form("/match/erase", "Delete draft and résumé", fields={"draft": ident}, subtle=True)
        state = draft["state"]
        journey=self.journey(draft["listing_ref"],draft.get("return_to"),5 if state=="approved" else 3 if state in {"queued","matching","unreadable","failed"} else 4)
        original_link = (
            '<section aria-label="Original uploaded PDF"><h2>Original uploaded PDF</h2>'
            f'<p class="muted">File reference: <code>{escape(draft["original_pdf_ref"])}</code>. '
            'Same file, layout, and page count. No changes were applied.</p>'
            f'<div class="actions"><a href="/match/original-preview?draft={ident}" target="_blank" '
            'rel="noopener noreferrer">Preview original PDF ↗</a>'
            f'<a href="/match/original?draft={ident}">Download original PDF (unchanged)</a></div>'
            '<p class="muted">If preview doesn’t open, download the PDF instead.</p></section>'
            if draft.get("has_original_pdf") else "")
        tailored_link = (
            f'<a href="/match/pdf-preview?draft={ident}" target="_blank" rel="noopener noreferrer">'
            'Preview tailored PDF ↗</a>')
        if state in {"queued", "matching", "approving"}:
            return self.page("Working on your draft",journey+
                f'<p>Tailoring for <a href="{escape(ORIGIN + draft["listing_ref"], quote=True)}" target="_blank" rel="noopener noreferrer">the job you chose ↗</a>. '
                'This usually takes a few minutes. You can come back to this page.</p>'
                f'<p><a href="{link}">Refresh status</a></p>' + original_link + erase)
        if state == "unreadable":
            return self.page("Couldn’t read the résumé",journey+
                "<p>For PDF, use an unlocked file with selectable text, not a scan. "
                "Delete this attempt, then upload a text-based PDF or a Word file.</p>" + original_link + erase)
        if state == "failed":
            return self.page("Couldn’t finish this draft",journey+
                "<p>Delete this attempt and try another PDF or Word file. Nothing was sent to an employer.</p>" + original_link + erase)
        if original_link:
            return self.original_first_pdf(ident, draft, original_link, erase)
        listing = draft["listing"]
        summary = (f"<p>Tailored for <strong>{escape(listing.title)}</strong> · {escape(listing.company)}<br>"
                   "<small>Listing from Himalayas. Use this draft for this job only.</small></p>")
        if state == "approved":
            return self.page("Your draft is approved", journey + summary +
                f'<div class="actions"><a class="button" href="/match/pdf?draft={ident}">Download tailored PDF</a>'
                + tailored_link +
                f'<a href="{escape(listing.apply_url, quote=True)}" target="_blank" rel="noopener noreferrer">Open employer application ↗</a></div>'
                + "<p class='muted'>Review the downloaded PDF before applying. Nothing was submitted.</p>"
                + '<p>' + self.interview_link(draft["listing_ref"],draft.get("return_to"))
                + ' — optional practice, whether or not you have applied.</p>' + original_link + erase)
        review = draft["review"]
        info = review.get("personalInfo", {})
        sections = [f'<section><h2>{escape(info.get("name", ""))}</h2>']
        for info_keys in (("title","location"), ("email","phone"), ("website","linkedin","github")):
            line = " · ".join(escape(info[k]) for k in info_keys if isinstance(info.get(k), str) and info[k])
            if line:
                sections.append(f"<p>{line}</p>")
        if review.get("summary"):
            sections.append(f'<p>{escape(review["summary"])}</p>')
        for name, key, labels in (("Experience","workExperience",("title","company","years","location")),
                                  ("Education","education",("degree","institution","years")),
                                  ("Projects","personalProjects",("name","role","years"))):
            entries = review.get(key) or []
            if entries:
                sections.append(f"<h3>{name}</h3>")
                for entry in entries:
                    heading = " · ".join(escape(entry[k]) for k in labels if isinstance(entry.get(k), str) and entry[k])
                    desc = entry.get("description") or []
                    if isinstance(desc, str):
                        desc = [desc]
                    sections.append(f"<p><strong>{heading}</strong></p>" +
                        "<ul>" + "".join(f"<li>{escape(d)}</li>" for d in desc if isinstance(d,str)) + "</ul>")
        for label, key in (("Skills","technicalSkills"),("Languages","languages"),("Certifications","certificationsTraining"),("Awards","awards")):
            values = review.get("additional", {}).get(key) or []
            if values:
                sections.append(f"<h3>{label}</h3><p>" + ", ".join(escape(x) for x in values if isinstance(x,str)) + "</p>")
        pdf_sections = source_pdf_sections(review)
        if pdf_sections:
            in_list = False
            for kind, line in arranged_pdf_layout(pdf_sections, info.get("name", "")):
                if kind == "bullet":
                    if not in_list:
                        sections.append("<ul>")
                        in_list = True
                    sections.append(f"<li>{escape(line)}</li>")
                    continue
                if in_list:
                    sections.append("</ul>")
                    in_list = False
                if kind == "heading":
                    sections.append(f"<h3>{escape(line)}</h3>")
                elif kind == "entry":
                    sections.append(f"<p><strong>{escape(line)}</strong></p>")
                elif kind in {"date","contact"}:
                    sections.append(f"<p><small>{escape(line)}</small></p>")
                else:
                    sections.append(f"<p>{escape(line)}</p>")
            if in_list:
                sections.append("</ul>")
        sections.append("</section>")
        if review.get("customSections") and not pdf_sections:
            return self.page("This draft needs manual review",journey+summary + "".join(sections) +
                "<p>This version cannot export custom sections.</p>" + original_link + erase)
        return self.page("Review your tailored draft", journey+summary +
            "<p>Check dates, skills, and achievements against your original résumé before approving.</p>" +
            '<section aria-label="Tailored PDF preview"><h2>Tailored PDF preview</h2><p>' + tailored_link +
            '</p><p class="muted">Opens in a new tab. If the PDF does not open on this device, use the text review below. '
            'The separate download button appears after you approve. Nothing has been submitted.</p></section>' +
            original_link + "".join(sections) + self.form("/match/approve","Approve draft",fields={"draft": ident}) +
            '<p>' + self.interview_link(draft["listing_ref"],draft.get("return_to")) + '</p>' + erase)

    def practice_context(self, ref, items, flow, records):
        saved = next(((title, status) for _, kind, value, status in items if kind == "track"
                      for title, _, path in [value.rpartition(" · ")] if path == ref), None)
        try:
            listing = flow.listing_loader(ref)
        except (ValueError, OSError, LookupError):
            listing = None
        # A previously saved practice answer alone is sufficient to reopen one's own
        # notes after a listing expires; never present archived requirements as current.
        role = listing.title + " · " + listing.company if listing else (
            saved[0] if saved else records[0]["role"] if records else None)
        questions = {}
        if listing and role:
            for requirement, matches in role_fit(listing, items)[:4]:
                questions[practice_prompt_id(ref, role, requirement)] = (requirement, matches)
        if role and not questions:
            questions[practice_prompt_id(ref, role, "")] = ("", [])
        return listing, saved, role, questions

    def practice_delete_form(self, ref, back, record):
        return self.form("/match/interview/save", "Delete answer", fields={
            "listing": ref, "back": back, "prompt": record["prompt"],
            "revision": record["revision"], "operation": "delete"}, subtle=True)

    def practice_history(self, record):
        history = record.get("study", {}).get("history", [])
        if not history:
            return ""
        events = "".join(f'<li>{escape(event["date"])} UTC · {escape(event["event"])}</li>'
                         for event in reversed(history))
        return ('<details class="practice-history"><summary>Recent practice activity</summary>'
                '<p class="muted">Dates and actions only, not old copies of your answers.</p>'
                f'<ol>{events}</ol></details>')

    def practice_review(self, ref, back, record, today):
        if not record or record["stage"] != "Rehearsed":
            return ""
        due = record.get("study", {}).get("due")
        if practice_due(record, today):
            schedule = (f'Review due · scheduled {escape(due)} UTC' if due else
                        "Review due · no previous review date")
            form = self.form("/match/interview/save", "Log rehearsal", fields={
                "listing": ref, "back": back, "prompt": record["prompt"],
                "revision": record["revision"], "operation": "review"}, subtle=True)
            return (f'<p class="status">{schedule}</p>'
                    '<p class="muted">Rehearse the saved answer aloud before logging it.</p>' + form)
        return f'<p class="muted">Next review: {escape(due)} UTC. You can rehearse early without changing the schedule.</p>'

    def practice_editor(self, ref, back, prompt, record, today):
        if self.server.career is None:
            return '<p class="muted">Practice storage is unavailable. You can still rehearse aloud.</p>'
        values = record or {}
        missing = [label for key, label in (("situation", "situation"), ("contribution", "your contribution"),
                   ("outcome", "the result and supporting evidence")) if not values.get(key)]
        feedback = ("Next: add " + ", ".join(missing) + "." if missing else
                    "All three sections are filled in. Check that each claim is accurate, then practise aloud.")
        state = values.get("stage", "Draft")
        controls = []
        for key, label, hint in (
            ("situation", "Situation", "What problem, constraint or goal?"),
            ("contribution", "My contribution", "What did you personally do and why?"),
            ("outcome", "Result and evidence", "What changed and how can you support it?"),
        ):
            ident = f"{key}-{prompt}"
            controls.append(f'<div><label for="{ident}">{label}</label><p class="muted">{hint}</p>'
                            f'<textarea id="{ident}" name="{key}" rows="4" maxlength="{PRACTICE_TEXT_LIMIT}">'
                            f'{escape(values.get(key, ""))}</textarea></div>')
        stage_id = "stage-" + prompt
        status_dropdown = (f'<div><label for="{stage_id}">My practice status</label>'
                     f'<select id="{stage_id}" name="stage"><option value="Draft"'
                     + (' selected' if state == "Draft" else '') + '>Draft / needs another try</option>'
                     + '<option value="Rehearsed"' + (' selected' if state == "Rehearsed" else '')
                     + '>I checked my facts and rehearsed aloud</option></select></div>')
        form = self.form("/match/interview/save", "Save practice answer", fields={
            "listing": ref, "back": back, "prompt": prompt, "revision": values.get("revision", "new"),
            "operation": "save"}, inner='<div class="answer-fields">' + "".join(controls) + '</div>' + status_dropdown)
        return (f'<p class="status">{"Saved · " + escape(state) if record else "Not answered yet"}</p>'
                f'<p class="next">{escape(feedback)} Your status is self-assessed, not a score.</p>' + form +
                self.practice_review(ref, back, record, today) +
                (self.practice_history(record) if record else "") +
                ('<details><summary>Delete saved answer</summary>' + self.practice_delete_form(ref, back, record)
                 + '</details>' if record else ''))

    def archived_practice(self, ref, back, records):
        if not records:
            return ""
        cards = []
        for row in records:
            quote = ('<p><strong>Previous listing wording:</strong> <q>' + escape(row["requirement"]) + '</q></p>'
                     if row["requirement"] else '<p>General practice prompt</p>')
            fields = "".join(f'<dt><strong>{label}</strong></dt><dd>{escape(row[key]) or "Not recorded"}</dd>'
                             for key, label in (("situation", "Situation"), ("contribution", "My contribution"),
                                                ("outcome", "Result and evidence")))
            cards.append(f'<section class="practice-archive" id="prompt-{row["prompt"]}">'
                         f'<h3>{escape(row["role"])}</h3>{quote}<p class="muted">{escape(row["stage"])} · Saved earlier</p>'
                         f'<dl>{fields}</dl>' + self.practice_history(row) + '<details><summary>Delete saved answer</summary>'
                         + self.practice_delete_form(ref, back, row) + '</details></section>')
        return ('<h2>Earlier practice answers</h2><p>These prompts are no longer current. Your notes remain available; '
                'they are not used as current listing evidence or counted in your current progress.</p>' + "".join(cards))

    def interview_save(self, query, flow, bank):
        if self.command != "POST" or query:
            raise LookupError("Not found.")
        fields = self.read_form("/match/interview/save")
        ref, prompt, revision = fields["listing"], fields["prompt"], fields["revision"]
        back = jobs_return(fields["back"])
        if not PATH.fullmatch(ref) or not PROMPT.fullmatch(prompt) or (
                revision != "new" and not DRAFT.fullmatch(revision)):
            raise ValueError("Invalid practice answer.")
        link = self.listing_link("/match/interview", ref, back)
        account = self.identity.key
        try:
            if fields["operation"] == "delete":
                remaining = bank.delete_practice(account, ref, prompt, revision)
                # The last answer might have been the only way to reopen an expired role.
                return self.respond(303, b"", location=link if remaining else "/match/career#practice")
            if fields["operation"] not in {"save", "review"}:
                raise ValueError("Invalid practice action.")
            items, records = bank.edit(account, "list", ""), bank.practices(account, ref)
            _, _, role, questions = self.practice_context(ref, items, flow, records)
            if not role or prompt not in questions:
                raise PracticeConflict()
            if fields["operation"] == "review":
                bank.review_practice(account, ref, prompt, revision)
            else:
                bank.save_practice(account, ref, prompt, role, questions[prompt][0], revision,
                                   fields["situation"], fields["contribution"], fields["outcome"], fields["stage"])
        except PracticeConflict:
            return self.page("Practice changed",
                             '<p>Your answer was not changed. The listing or saved answer may have changed in another tab. '
                             f'<a href="{escape(link, quote=True)}">Reopen practice</a> before saving again.</p>', 409)
        except ValueError as exc:
            return self.page("Check your practice answer",
                             f'<p>{escape(str(exc))}</p><p>Use your browser Back button to revise the form, or '
                             f'<a href="{escape(link, quote=True)}">reopen practice</a>.</p>', 400)
        return self.respond(303, b"", location=link + "#prompt-" + prompt)

    def interview(self, ref, back, items, flow):
        bank = self.server.career
        records = bank.practices(self.identity.key, ref) if bank else []
        listing, saved, role, questions = self.practice_context(ref, items, flow, records)
        if role is None:
            return self.page("Role could not be verified",
                             '<p>Choose an available role from India jobs; no interview is assumed.</p>'
                             f'<p><a href="{escape(back,quote=True)}">Back to jobs</a></p>', 404)
        context = escape(role)
        evidence = []
        resumé_link = ""
        ident = flow.current(self.identity)
        if ident:
            try:
                draft = flow.inspect(self.identity, ident)
            except LookupError:
                draft = None
            if draft and draft["listing_ref"] == ref:
                if back == "/jobs":
                    back = jobs_return(draft.get("return_to"))
                resumé_link = f'<a href="/match/draft?draft={ident}">Return to your résumé draft</a>'
                if draft["state"] in {"review","approved"}:
                    review = draft.get("review") or {}
                    if draft.get("has_original_pdf"):
                        evidence = next((lines for title, lines in source_pdf_sections(review) or []
                                         if title == "Relevant wording"), [])
                    else:
                        # Only role-related draft descriptions, not contact fields or model scores.
                        for key in ("workExperience", "personalProjects"):
                            for entry in review.get(key) or []:
                                if isinstance(entry, dict):
                                    value = entry.get("description") or []
                                    evidence.extend([value] if isinstance(value,str) else value)
        links = (f'<a href="{escape(self.listing_link("/match/fit",ref,back),quote=True)}">Back to fit</a> '
                 f'<a href="{escape(back,quote=True)}">Back to jobs</a>')
        evidence = [v[:380] for v in evidence if isinstance(v,str) and v.strip()][:30]
        draft_facts = [(None,"fact",value,"") for value in evidence]
        draft_matches = dict(role_fit(listing, draft_facts)) if listing else {}
        prompts = []
        answers = {row["prompt"]: row for row in records}
        current = {prompt: answers[prompt] for prompt in questions if prompt in answers}
        rehearsed = sum(row["stage"] == "Rehearsed" for row in current.values())
        today = practice_today()
        due_count = sum(practice_due(row, today) for row in current.values())
        progress = (f'<section class="practice-progress" aria-label="Practice progress"><p><strong>'
                    f'{len(current)} of {len(questions)} saved · {rehearsed} rehearsed</strong></p>'
                    f'<progress aria-label="Saved prompts" value="{len(current)}" max="{len(questions)}">'
                    f'{len(current)} of {len(questions)}</progress>'
                    f'<p>{len(questions)-len(current)} unanswered · {len(current)-rehearsed} '
                    f'{"draft" if len(current)-rehearsed == 1 else "drafts"} · {due_count} '
                    f'{"review" if due_count == 1 else "reviews"} due</p>'
                    '<p class="muted">Your own marks, not an assessment. Reviews use UTC dates and 1, 3, 7, then 14-day intervals.</p></section>'
                    if bank else "")
        if bank:
            next_prompt, reason = practice_next(questions, current, today)
            if next_prompt:
                progress += (f'<p class="next"><strong>Next practice:</strong> {escape(reason)}. '
                             f'<a class="button" href="#prompt-{next_prompt}">Continue practice</a></p>')
            else:
                progress += '<p class="next">All current prompts rehearsed; no reviews due. Return on your next review date.</p>'
        for i, (prompt, (requirement, matched)) in enumerate(questions.items(), 1):
            if requirement:
                fact = (f'<p><strong>Saved example to check:</strong> {escape(matched[0])}</p>'
                        if matched else '<p>No matching saved example. That does not mean you lack the experience.</p>')
                candidate = draft_matches.get(requirement, [])
                if candidate:
                    fact += (f'<p><strong>Résumé draft wording to verify:</strong> {escape(candidate[0])}. '
                             'Use it only if supported by your original experience.</p>')
                question = (f'<h2>Practice prompt {i}</h2><p><strong>From the listing:</strong> <q>{escape(requirement)}</q></p>'
                            '<p>What have you done that relates to this requirement? Explain the situation, '
                            'your own action, and the result you can support.</p>' + fact)
            else:
                reason = ("The listing could not be rechecked. No role requirements have been assumed."
                          if listing is None else "The listing did not provide a clear requirement to quote.")
                question = (f'<h2>General practice prompt</h2><p>{reason}</p>'
                            '<p>Describe a relevant project: what problem did you own, what did you do, '
                            'and how do you know it worked?</p>')
            prompts.append(f'<section class="practice-prompt" id="prompt-{prompt}" tabindex="-1">' + question
                           + self.practice_editor(ref, back, prompt, current.get(prompt), today) + '</section>')
        archive = self.archived_practice(ref, back, [row for row in records if row["prompt"] not in questions])
        tracker = ("Tracker status: " + escape(saved[1]) if saved else
                   "Not saved to your application tracker. You can practise without saving.")
        resume = (resumé_link + ' · The draft is temporary and remains private.' if resumé_link else
                  'No active résumé draft for this role. You can practise with saved facts or prepare a résumé from the fit check.')
        return self.page("Prepare for interview",
            f'<p class="practice-note"><strong>{context}</strong></p>'
            f'<p class="muted">{tracker}<br>{resume}</p>'
            '<p>Optional practice before or after applying. No interview is scheduled or assumed. '
            'Only answers you explicitly save stay in your private career workspace. No answer is sent to a model or employer. '
            'Leave out customer names, secrets and private employer information.</p>'
            f'<div class="actions">{links} <a href="/match/career#tracker">Application tracker</a></div>'
            '<section aria-label="Preparation checklist"><h2>Before the conversation</h2>'
            '<ol><li>Read the role and company context; confirm what is still open.</li>'
            '<li>Choose two real examples and explain your contribution, trade-offs and outcome.</li>'
            '<li>Prepare your questions about role scope, team expectations, India payroll and compensation.</li>'
            '<li>Rehearse a short introduction, then revise using only evidence you can support.</li></ol></section>'
            '<h2>Practice with role requirements</h2><p>Questions are based on listing text and local wording matches, not an assessment.</p>'
            + progress + "".join(prompts) + archive + '<p><a href="/match/career#accomplishments">Add an accomplishment</a></p>',
            workspace=True)

    def career(self, route, query, flow):
        bank = self.server.career
        if bank is None and route not in {"/match/fit","/match/interview"}:
            return self.page("Career workspace not available yet",
                             '<p>Private storage is not configured. You can still <a href="/jobs">browse jobs</a> '
                             'and tailor your résumé.</p>', 503)
        account = self.identity.key
        if route == "/match/interview/save":
            return self.interview_save(query, flow, bank)
        if route == "/match/career/save":
            if self.command != "POST" or query:
                raise LookupError("Not found.")
            fields = self.read_form(route)
            action, value = fields["action"], fields["value"]
            if "back" in fields and action != "track":
                raise ValueError("Invalid form.")
            tracked_ref = value if action == "track" else None
            if action == "edit":
                value = fields["id"] + ":" + value if "id" in fields else ""
            if action == "track":
                listing = flow.listing_loader(value)
                value = listing.title + " · " + listing.company + " · " + value
            bank.edit(account, action, value, "Considering" if action == "track" else "")
            if tracked_ref and "back" in fields:
                return self.respond(303,b"",location=self.listing_link("/match/fit",tracked_ref,fields["back"]))
            section = {"track":"#tracker", "update":"#tracker", "fact":"#accomplishments",
                       "edit":"#accomplishments", "salary":"#preferences"}.get(action, "")
            return self.respond(303, b"", location="/match/career" + section)
        if self.command != "GET":
            raise LookupError("Not found.")
        items = bank.edit(account, "list", "") if bank is not None else []
        if route == "/match/career/export":
            if query:
                raise LookupError("Not found.")
            records = [{"kind": kind, "value": value, "status": status} for _,kind,value,status in items]
            records.extend({"kind": "practice", "value": {k: row[k] for k in (
                "listing", "role", "requirement", "situation", "contribution", "outcome")} |
                ({"study": row["study"]} if "study" in row else {}), "status": row["stage"]}
                for row in bank.practices(account))
            return self.respond(200, json.dumps(records, ensure_ascii=False), "application/json", download="career-workspace.json")
        if route == "/match/interview":
            ref, back = self.selected_query(query)
            return self.interview(ref, back, items, flow)
        if route == "/match/fit":
            ref, back = self.selected_query(query)
            try:
                listing = flow.listing_loader(ref)
            except (ValueError, OSError, LookupError):
                return self.page("Listing could not be verified",
                                 self.journey(ref,back,2)+'<p>It may have expired, changed eligibility, or be temporarily unavailable. '
                                 'Do not assume it is still open.</p>', 400)
            day = lambda x: datetime.fromtimestamp(x, timezone.utc).strftime("%d %b %Y") if x else "Not listed"
            updated, expiry, checked = listing.published, listing.expires, listing.checked_at
            conflict = updated is not None and ((checked is not None and updated > checked)
                                                or (expiry is not None and updated >= expiry))
            source_dates = ("Source dates disagree" if conflict else
                            (f"Source updated {day(updated)}" if updated else "Source update date not listed")
                            + f" · Expires {day(expiry)}")
            excerpts = []
            fit_rows = role_fit(listing, items)
            for requirement, matches in fit_rows:
                related = ("Saved facts to check: " + " / ".join(matches)) if matches else "No matching saved fact. Verify before treating this as a gap."
                excerpts.append(f"<li><q>{escape(requirement)}</q><p>{escape(related)}</p></li>")
            details = (
                f"<p><strong>{escape(listing.company)}</strong> · India eligibility confirmed in the Himalayas listing. "
                "Confirm payroll and time-zone requirements with the employer.</p>"
                "<dl class='fit-meta'>"
                f"<div><dt>Work type</dt><dd>{escape(listing.work_type or 'Not listed')}</dd></div>"
                f"<div><dt>Salary</dt><dd>{escape(salary_evidence(listing, items))}</dd></div>"
                f"<div><dt>Source dates</dt><dd>{source_dates}</dd></div>"
                f"<div><dt>Listing checked</dt><dd>{day(listing.checked_at)}</dd></div></dl>"
                f'<p><a href="{escape(ORIGIN + ref, quote=True)}">Himalayas listing</a>. '
                "Himalayas supplies the employer application link; employer-site freshness is not independently verified.</p>"
                "<h2>Requirements and evidence to check</h2><p class='muted'>No score is assigned. "
                "Decide against employer requirements and your confirmed experience.</p>"
                + ("<ul class='requirements'>" + "".join(excerpts) + "</ul>" if excerpts else "<p>No clear requirement excerpt was identified. Read the original listing.</p>")
            )
            has_fact_evidence = any(matches for _, matches in fit_rows)
            decision = ("Some requirements overlap with your saved facts. Check the remaining requirements and confirm pay before applying."
                        if has_fact_evidence else
                        "The listing is open to India, but your fit is not yet established. Check the requirements and confirm pay before applying.")
            def short(value):
                return escape(value if len(value) <= 170 else value[:169].rstrip() + "…")
            overlap = next(((requirement, matches[0]) for requirement, matches in fit_rows if matches), None)
            unconfirmed = next((requirement for requirement, matches in fit_rows if not matches), None)
            quick_evidence = '<ul class="fit-quick">'
            if overlap:
                quick_evidence += f'<li><strong>Saved fact to check:</strong> {short(overlap[1])} <small>against “{short(overlap[0])}”</small></li>'
            else:
                quick_evidence += "<li><strong>Saved evidence:</strong> No overlap established from your saved facts.</li>"
            if unconfirmed:
                quick_evidence += f'<li><strong>Still to check:</strong> {short(unconfirmed)}</li>'
            else:
                quick_evidence += "<li><strong>Still to check:</strong> " + ("Confirm requirements and pay with the employer." if fit_rows else "No clear requirements were supplied in the feed description.") + "</li>"
            quick_evidence += '</ul>'
            tracked = any(kind=="track" and value.rsplit(" · ",1)[-1]==ref for _,kind,value,_ in items)
            tracker_link = ('<a href="/match/career#tracker">View saved role</a>' if tracked else
                            self.form("/match/career/save", "Save to my tracker", fields={"action":"track", "value":ref, "back":back},subtle=True)
                            if bank is not None else '<span class="muted">Tracker unavailable</span>')
            decision_card = ('<section class="fit-decision" aria-label="Fit decision"><h2>Before you apply</h2>'
                    + f'<p>{escape(decision)}</p>{quick_evidence}<div class="actions">'
                    + f'<a class="button" href="{escape(self.listing_link("/match",ref,back),quote=True)}">Tailor résumé for this job</a> '
                    + tracker_link + self.interview_link(ref,back)
                    + f'<a href="{escape(listing.apply_url, quote=True)}" rel="noopener noreferrer">Employer source</a></div></section>')
            return self.page("Should I apply? · " + listing.title, self.journey(ref,back,2)+f'<p class="muted">{escape(listing.company)}</p>' + decision_card + details)
        if query:
            raise LookupError("Not found.")
        facts, tracker = [], []
        practice_groups = {}
        for row in bank.practices(account):
            practice_groups.setdefault(row["listing"], []).append(row)
        practice_cards = []
        today = practice_today()
        for ref, rows in practice_groups.items():
            completed = sum(row["stage"] == "Rehearsed" for row in rows)
            reviews = sum(practice_due(row, today) for row in rows)
            link = self.listing_link("/match/interview", ref, "/jobs")
            practice_cards.append(f'<section><h3>{escape(rows[0]["role"])}</h3>'
                                  f'<p>{len(rows)} saved {"answer" if len(rows) == 1 else "answers"} · {completed} marked rehearsed '
                                  '(includes earlier prompts)</p>'
                                  f'<p>{reviews} saved review {"candidate" if reviews == 1 else "candidates"} due. Reopen to check current prompts.</p>'
                                  f'<a class="button" href="{escape(link,quote=True)}">Resume practice</a></section>')
        for ident, kind, value, status in items:
            remove = self.form("/match/career/save", "Delete", fields={"action":"remove", "value":ident}, subtle=True)
            if kind == "salary":
                continue
            if kind == "fact":
                edit = self.form("/match/career/save", "Save edit", fields={"action":"edit", "id":ident},
                                 inner=f'<label>Edit fact <textarea name="value" rows="3" maxlength="500" required>{escape(value)}</textarea></label>')
                facts.append(f'<section><p><strong>{escape(value)}</strong></p><p class="next"><strong>Interview practice:</strong> '
                             f'Explain your role, what you did, and how you know the outcome. '
                             f'Use only what you can demonstrate.</p><details><summary>Edit or delete fact</summary>{edit}{remove}</details></section>')
            else:
                title, _, ref = value.rpartition(" · ")
                links = escape(urlencode({"listing":ref}), quote=True)
                review = (f'<a class="button" href="/match/interview?{links}">Prepare for interview</a> '
                          f'<a href="/match?{links}">Tailor résumé for this job</a> '
                          f'<a href="/match/fit?{links}">Recheck listing</a>') if PATH.fullmatch(ref) else ""
                steps = {"Considering":"Confirm eligibility and compensation.", "Preparing":"Pick your strongest relevant evidence.",
                         "Applied":"Note the date privately and decide when to follow up.", "Interviewing":"Practice a result you can substantiate.",
                         "Closed":"Review what you learned for the next role."}
                choices = "".join(f'<option value="{ident}:{stage}"'
                                  + (" selected" if stage == status else "") + f">{stage}</option>" for stage in sorted(STATUSES))
                update = self.form("/match/career/save", "Update stage", fields={"action":"update"},
                                   inner=f'<label>Stage <select name="value">{choices}</select></label>')
                tracker.append(f'<section><div class="panel-head"><h3>{escape(title or value)}</h3>'
                               f'<span class="muted">{escape(status)}</span></div>'
                               f'<p class="next"><span class="label">Next step</span> {escape(steps.get(status,""))}</p>'
                               f'<div class="actions">{review}</div><div class="stage">{update}</div><details><summary>Remove application</summary>{remove}</details></section>')
        form = self.form("/match/career/save", "Save fact", fields={"action":"fact"},
                         inner='<label for="fact">An accomplishment you can confirm</label><textarea id="fact" name="value" rows="4" maxlength="500" required></textarea>')
        target = next((value for _, kind, value, _ in items if kind == "salary"), "")
        salary_form = self.form("/match/career/save", "Save salary target", fields={"action":"salary"},
                           inner=f'<label>Annual INR target (LPA) <input name="value" value="{escape(target, quote=True)}" placeholder="20-30" maxlength="9" required></label>')
        clear_form = self.form("/match/career/save", "Delete all career data", fields={"action":"clear"},
                           inner='<label>Type CLEAR to confirm <input name="value" required maxlength="5"></label>', subtle=True)
        return self.page("Career workspace",
                         '<p class="muted">Private to this Google account until you delete it. '
                         'Leave out customer names, secrets and private employer information.</p>'
                         '<div class="jump"><a href="#tracker">Applications</a><a href="#accomplishments">Accomplishment bank</a>'
                         '<a href="#practice">Interview practice</a><a href="#preferences">Preferences and data</a></div><div class="workspace-grid">'
                         '<div><h2 id="tracker" class="anchor">My application tracker</h2>'
                         + ("".join(tracker) or '<div class="empty"><p>Save a role from its fit check to track it and prepare for its interview.</p>'
                            '<a href="/jobs">Browse India jobs</a></div>')
                         + '<h2 id="practice" class="anchor">My interview practice</h2>' + ("".join(practice_cards) or
                             '<div class="empty"><p>Save an answer from any role’s Prepare for interview page to resume it here.</p></div>')
                         + '</div><div><h2 id="accomplishments" class="anchor">Accomplishment bank</h2>'
                         '<p class="muted">Keep reusable examples you can back up. To practise for a specific role, choose Prepare for interview from its saved card.</p>'
                         + form + "".join(facts) + '</div></div>'
                         '<details id="preferences" class="anchor" open><summary>Salary preference and private data</summary>'
                         + salary_form + '<p><a href="/match/career/export">Export career data</a></p>' + clear_form
                         + '</details>', workspace=True)

    def handle_portal(self):
        try:
            if len(self.path) > 640:
                raise ValueError("Invalid request.")
            url = urlsplit(self.path)
            if url.scheme or url.netloc or url.fragment:
                raise LookupError("Not found.")
            route = url.path
            if route == "/match/style.css" and self.command == "GET" and not url.query:
                return self.respond(200, STYLE, "text/css; charset=utf-8")
            self.identity = self.server.boundary.authenticate(self.headers)
            if not self.server.allow_uploads:
                if route != "/match" or self.command != "GET" or url.query:
                    raise LookupError("Not found.")
                return self.page("Google access confirmed",
                    "<p>Your account can reach Resume Matcher. Uploads are not enabled.</p>")
            flow = self.server.workflow
            if route in {"/match/fit", "/match/interview", "/match/interview/save", "/match/career", "/match/career/save", "/match/career/export"}:
                return self.career(route, url.query, flow)
            if self.command == "GET":
                if route not in GET:
                    raise LookupError("Not found.")
                if route == "/match":
                    ref, back = self.selected_query(url.query) if url.query else (None,"/jobs")
                    if ref is not None and not PATH.fullmatch(ref):
                        raise ValueError("Choose an India-eligible Jobs listing.")
                    back_to_fit = (f'<p><a href="{escape(self.listing_link("/match/fit",ref,back),quote=True)}">Back to fit</a></p>'
                                   if ref is not None else "")
                    current = flow.current(self.identity)
                    if current:
                        held = flow.inspect(self.identity, current)
                        if ref is None or ref == held["listing_ref"]:
                            return self.respond(303, b"", location=f"/match/draft?draft={current}")
                        # One draft per account: never reuse a draft made for another job.
                        return self.page("You have a draft for another job", self.journey(ref,back,3)+
                            f'<p>Your current draft was made for <a href="{escape(ORIGIN + held["listing_ref"], quote=True)}" '
                            'target="_blank" rel="noopener noreferrer">a different listing</a>. '
                            'Delete it before tailoring your résumé for this job.</p>'
                            f'<p><a class="button" href="/match/draft?draft={current}">Open current draft</a></p>' + back_to_fit, 409)
                    if ref is None:
                        return self.page("Choose a job first",
                            '<p>Open the Jobs list and choose <strong>Tailor résumé for this job</strong> on the listing you want to apply for.</p>'
                            '<p><a class="button" href="/jobs">Browse India jobs</a></p>')
                    try:
                        selected = flow.listing_loader(ref)
                    except (ValueError, OSError, LookupError):
                        return self.page("Listing could not be verified", self.journey(ref,back,3)+
                            '<p>Return to the fit check or choose another role. No résumé has been uploaded.</p>' +
                            back_to_fit, 400)
                    controls = '<label for="resume">Your résumé</label><input id="resume" type="file" name="document" accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document" required>'
                    return self.page("Tailor your résumé for this job", self.journey(ref,back,3)+
                        f'<p><strong>{escape(selected.title)}</strong> · {escape(selected.company)}</p>' +
                        back_to_fit + f"<p>{LIMITED}</p>" +
                        self.form("/match/start", "Create a draft", fields={"listing":ref, **({"back":back} if back!="/jobs" else {})}, inner=controls, multipart=True))
                ident = self.only_query(url.query, "draft")
                if not DRAFT.fullmatch(ident):
                    raise LookupError("Draft not found.")
                if route in {"/match/pdf", "/match/pdf-preview"}:
                    preview = route == "/match/pdf-preview"
                    draft = flow.inspect(self.identity, ident)
                    filename = "app-template-resume.pdf" if draft.get("has_original_pdf") else "tailored-resume.pdf"
                    pdf = flow.preview_pdf(self.identity, ident) if preview else flow.export(self.identity, ident)
                    return self.respond(200, pdf, "application/pdf", download=filename, inline_pdf=preview)
                if route == "/match/original-preview":
                    return self.respond(200, flow.original_pdf(self.identity, ident), "application/pdf",
                                        download="original-resume.pdf", inline_pdf=True)
                if route == "/match/original":
                    return self.respond(200, flow.original_pdf(self.identity, ident), "application/pdf", download="original-resume.pdf")
                return self.draft_ui(ident, flow.inspect(self.identity, ident))
            if route not in POST or url.query:
                raise LookupError("Not found.")
            fields = self.read_form(route)
            if route == "/match/start":
                if not PATH.fullmatch(fields["listing"]):
                    raise ValueError("Choose an India-eligible Jobs listing.")
                ident = flow.submit(self.identity, fields["document"], fields["listing"], kind=fields["kind"], return_to=jobs_return(fields.get("back")))
                return self.respond(303,b"",location=f"/match/draft?draft={ident}")
            ident = fields["draft"]
            if not DRAFT.fullmatch(ident):
                raise LookupError("Draft not found.")
            if route == "/match/approve":
                flow.approve(self.identity, ident)
                return self.respond(303,b"",location=f"/match/draft?draft={ident}")
            held=flow.inspect(self.identity,ident)
            flow.erase(self.identity, ident)
            retry=self.listing_link("/match",held["listing_ref"],held.get("return_to"))
            return self.page("Deletion requested", self.journey(held["listing_ref"],held.get("return_to"),3)+
                "<p>Your draft is no longer visible. The temporary worker clears it once any current work stops.</p>"+
                f'<p><a href="{escape(retry,quote=True)}">Retry this role after cleanup</a></p>')
        except PermissionError:
            return self.page("Private access only", "<p>Sign in with an allowed Google account.</p>", 403)
        except LookupError:
            return self.page("Not found", "<p>This draft is not available.</p>", 404)
        except sqlite3.Error:
            return self.page("Private workspace temporarily unavailable",
                              '<p>Try again shortly or <a href="/jobs">return to jobs</a>. Reopen the workspace before resubmitting.</p>', 503)
        except QueueFull:
            return self.page("Matcher is busy", '<p><a href="/match">Return to your draft</a> and try again shortly.</p>', 409)
        except (ValueError, OSError, KeyError, TypeError):
            return self.page("Couldn’t complete the request",
                f'<p>{LIMITED} <a href="/match">Return to Matcher</a>.</p>', 400)

    do_GET = handle_portal
    do_POST = handle_portal
