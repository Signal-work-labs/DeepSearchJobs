"""Optional read-only public employer-board inputs."""
import itertools
import json
import re
from time import monotonic
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

ENDPOINTS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}",
}
SLUG = r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}"
ID = r"[A-Za-z0-9_-]{1,90}"
INDIA = re.compile(r"(?:^|[,(/;]|\s[-–]\s)\s*India\s*(?:$|[,)/;])", re.I)
DENY = re.compile(r"\b(?:not|except|outside|exclud\w*|worldwide|global|anywhere|no)\b", re.I)
LIMIT = 1_000_000


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_json(url, timeout):
    deadline = monotonic() + timeout
    request = Request(url, headers={"Accept":"application/json","User-Agent":"DeepSearchJobs/1.0"})
    with build_opener(NoRedirect).open(request, timeout=timeout) as r:
        if r.headers.get_content_type() != "application/json":
            raise ValueError("Unexpected board format")
        data = bytearray()
        while monotonic() < deadline and len(data) <= LIMIT:
            part = r.read1(min(16384, LIMIT + 1 - len(data)))
            if not part:
                return json.loads(data)
            data.extend(part)
    raise ValueError("Board response exceeded limits")


def canonical_job_url(link):
    """Return provider, board and canonical URL; never dereference it."""
    if not isinstance(link, str) or len(link) > 500 or not link.isascii() or any(ord(ch) < 33 or ch == chr(92) for ch in link):
        return None
    try:
        u = urlsplit(link)
    except ValueError:
        return None
    if u.scheme != "https" or u.netloc != u.hostname:
        return None
    host = u.hostname
    if host in {"boards.greenhouse.io","job-boards.greenhouse.io"}:
        pattern, provider, host = rf"/({SLUG})/jobs/([0-9]{{1,25}})/?", "greenhouse", "job-boards.greenhouse.io"
    elif host in {"jobs.lever.co","jobs.ashbyhq.com"}:
        pattern = rf"/({SLUG})/({ID})(?:/apply|/application)?/?"
        provider = "lever" if host == "jobs.lever.co" else "ashby"
    else:
        return None
    m = re.fullmatch(pattern, u.path)
    if not m:
        return None
    middle = "/jobs/" if provider == "greenhouse" else "/"
    return provider, m[1], "https://" + host + "/" + m[1] + middle + m[2]


def obj(v):
    return v if isinstance(v,dict) else {}


def normalize(provider, board, row):
    j = obj(row)
    if provider == "greenhouse":
        title, link, loc = j.get("title"), j.get("absolute_url"), [obj(j.get("location")).get("name")]
    elif provider == "lever":
        c = obj(j.get("categories"))
        extra = c.get("allLocations")
        title, link, loc = j.get("text"), j.get("hostedUrl"), [c.get("location")] + (extra[:20] if isinstance(extra,list) else [])
    else:
        if j.get("isListed") is False:
            return None
        country = obj(obj(j.get("address")).get("postalAddress")).get("addressCountry")
        title, link, loc = j.get("title"), j.get("jobUrl"), [j.get("location"),country]
    labels = [x for x in loc if isinstance(x,str) and len(x) <= 240]
    if not any(INDIA.search(x) for x in labels) or any(DENY.search(x) for x in labels):
        return None
    preferred = canonical_job_url(link)
    if not isinstance(title,str) or not title.strip() or not preferred or preferred[:2] != (provider,board):
        return None
    return dict(title=title.strip()[:240], companyName=board, applicationLink=preferred[2],
                locationRestrictions=["India"], employmentType="", seniority=[], source=provider, workplaceType="unverified")


def merge_jobs(*feeds):
    seen, result = set(), []
    for row in itertools.chain.from_iterable(feeds):
        link = obj(row).get("applicationLink")
        if not isinstance(link,str) or not link:
            continue
        canonical = canonical_job_url(link)
        key = canonical[2] if canonical else link
        if key not in seen:
            seen.add(key)
            result.append(row)
    return result


def discover(boards, *, fetch=fetch_json):
    deadline = monotonic() + 7
    result, seen = [], set()
    for spec in itertools.islice(boards,3):
        if not isinstance(spec,(list,tuple)) or len(spec) != 2:
            continue
        provider, slug = spec
        if not isinstance(provider,str) or provider not in ENDPOINTS or not isinstance(slug,str) or not re.fullmatch(SLUG,slug) or (provider,slug) in seen:
            continue
        seen.add((provider,slug))
        remaining = deadline - monotonic()
        if remaining <= 0:
            break
        try:
            payload = fetch(ENDPOINTS[provider].format(slug), min(3,remaining))
        except (OSError,ValueError):
            continue
        rows = payload if provider == "lever" else obj(payload).get("jobs")
        if isinstance(rows,list):
            result.extend(job for raw in rows[:500] if (job := normalize(provider,slug,raw)))
    return merge_jobs(result)
