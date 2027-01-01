"""On-demand read-only Ashby verification for operator-approved boards only."""
from datetime import datetime, timezone
from http.client import HTTPException, HTTPSConnection
from ipaddress import ip_address
import json
from queue import Empty, Queue
import re
import socket
import ssl
from threading import BoundedSemaphore, Lock, Thread, Timer
from time import monotonic
from urllib.parse import urlsplit

HOST = "api.ashbyhq.com"
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}")
JOB_ID = re.compile(r"[A-Za-z0-9_-]{1,90}")
MAX_BYTES = 1_000_000
MAX_RESULTS = 40
_dns_slot = BoundedSemaphore(1)
_check_lock = Lock()
checked_at = 0.0


def approved_boards(raw):
    """Exact operator allowlist; malformed or oversized config fails closed."""
    values = raw.split(",") if raw else []
    if len(values) > 3 or any(not SLUG.fullmatch(v) for v in values) or len(set(values)) != len(values):
        return ()
    return tuple(values)


def public_addresses(deadline):
    # DNS calls have no socket timeout; bound the caller and at most one resolver thread.
    if not _dns_slot.acquire(blocking=False):
        raise ValueError("Board DNS unavailable")
    answer = Queue(maxsize=1)
    def resolve():
        try:
            answer.put(socket.getaddrinfo(HOST, 443, type=socket.SOCK_STREAM))
        except OSError:
            answer.put([])
        finally:
            _dns_slot.release()
    Thread(target=resolve, daemon=True).start()
    try:
        records = answer.get(timeout=max(0.0, deadline-monotonic()))
    except Empty:
        raise ValueError("Board DNS timed out") from None
    addresses = list(dict.fromkeys(row[4][0] for row in records))
    if not addresses or any(not ip_address(addr).is_global or ip_address(addr).is_multicast
                            or ip_address(addr).is_reserved for addr in addresses):
        raise ValueError("Board DNS is not public")
    return addresses


def fetch(slug, *, timeout=5):
    if not SLUG.fullmatch(slug):
        raise ValueError("Invalid board")
    deadline = monotonic() + timeout
    address = public_addresses(deadline)[0]
    remaining = deadline-monotonic()
    if remaining <= 0:
        raise ValueError("Board deadline exceeded")
    conn = HTTPSConnection(HOST, timeout=remaining, context=ssl.create_default_context())
    # Pin the validated numeric address (do not re-resolve); TLS still verifies
    # the official hostname. No redirects, proxy, cookies or user credentials.
    conn._create_connection = lambda _host, timeout, source_address: socket.create_connection(
        (address, 443), timeout=timeout, source_address=source_address)
    interrupted = []
    def abort():
        # Close the actual TLS socket even if HTTPResponse took ownership of it.
        for sock in interrupted:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
    timer = Timer(max(0.001,deadline-monotonic()),abort)
    timer.daemon = True
    try:
        conn.connect()
        if monotonic() >= deadline:
            raise ValueError("Board deadline exceeded")
        interrupted.append(conn.sock)
        conn.sock.settimeout(max(0.001,deadline-monotonic()))
        timer.start()
        conn.request("GET", "/posting-api/job-board/" + slug,
                     headers={"Accept":"application/json","User-Agent":"Signalwork-Private-JobSearch/1.0"})
        if monotonic() >= deadline:
            raise ValueError("Board deadline exceeded")
        response = conn.getresponse()
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            raise ValueError("Board unavailable")
        data = bytearray()
        while monotonic() < deadline and len(data) <= MAX_BYTES:
            # Keep each read within the remaining deadline, not a fresh timeout.
            if conn.sock is not None:
                conn.sock.settimeout(max(0.001, deadline-monotonic()))
            part = response.read1(min(16384, MAX_BYTES+1-len(data)))
            if not part:
                if monotonic() >= deadline:
                    raise ValueError("Board deadline exceeded")
                return json.loads(data)
            data.extend(part)
        raise ValueError("Board response exceeded limits")
    except HTTPException:
        raise ValueError("Invalid board HTTP response") from None
    finally:
        timer.cancel()
        conn.close()


def obj(value):
    return value if isinstance(value, dict) else {}


def normalize(slug, job, now):
    job = obj(job)
    # Require precise structured evidence. The listing location alone never proves India eligibility.
    country = obj(obj(job.get("address")).get("postalAddress")).get("addressCountry")
    if (country not in ("India", "IN") or job.get("isListed") is not True
            or job.get("isRemote") is not True or job.get("workplaceType") != "Remote"
            or job.get("employmentType") != "FullTime"):
        return None
    title, loc, link = job.get("title"), job.get("location"), job.get("jobUrl")
    if not isinstance(title,str) or not title.strip() or len(title)>240:
        return None
    if (not isinstance(loc,str) or len(loc)>240
            or not re.search(r"(?:^|[,(/;]|\s[-–]\s)\s*India\s*(?:$|[,)/;])",loc,re.I)
            or re.search(r"\b(?:outside|except|excluding|not|worldwide|global|anywhere)\b",loc,re.I)):
        return None
    if not isinstance(link,str) or len(link)>500 or not link.isascii() or any(ord(c)<33 or c=="\\" for c in link):
        return None
    try:
        u = urlsplit(link)
    except ValueError:
        return None
    if u.scheme != "https" or u.netloc != "jobs.ashbyhq.com" or u.query or u.fragment:
        return None
    parts = u.path.strip("/").split("/")
    if len(parts)!=2 or parts[0]!=slug or not JOB_ID.fullmatch(parts[1]):
        return None
    raw_date = job.get("publishedAt")
    date = None
    if isinstance(raw_date,str) and len(raw_date)<=60:
        try:
            date = datetime.fromisoformat(raw_date.replace("Z","+00:00"))
            if date.tzinfo is None or date > now:
                date = None
        except ValueError:
            date = None
    return {"title": " ".join(title.split()), "url": link, "published":date.astimezone(timezone.utc).strftime("%d %b %Y UTC") if date else None}


def check(slug, allowed, *, get=fetch, now=lambda:datetime.now(timezone.utc)):
    global checked_at
    if slug not in allowed:
        raise ValueError("Board not approved")
    # User click only: single request per 30 seconds, no background refresh or cross-user state.
    if not _check_lock.acquire(blocking=False):
        raise ValueError("Another board check is running")
    try:
        if monotonic() < checked_at + 30 and checked_at:
            raise ValueError("Please wait before another board check")
        checked_at = monotonic()
        payload = get(slug)
        jobs = obj(payload).get("jobs")
        if not isinstance(jobs,list) or len(jobs)>500:
            raise ValueError("Board response exceeded limits")
        observed = now()
        result, seen = [], set()
        for job in jobs:
            item = normalize(slug,job,observed)
            if item and item["url"] not in seen:
                seen.add(item["url"])
                result.append(item)
        return observed, result[:MAX_RESULTS], len(result)>MAX_RESULTS
    finally:
        _check_lock.release()
