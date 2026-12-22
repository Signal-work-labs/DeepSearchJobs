"""One atomic public-metadata snapshot; no résumés, custom URLs, or network calls."""
from datetime import datetime, timedelta, timezone
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler
from ipaddress import ip_address
from pathlib import Path
import json
import os
import re
from tempfile import NamedTemporaryFile
from threading import Lock
from bounded_http import BoundedHTTPServer

MAX_BYTES = 32768
MAX_JOBS = 12
UTC = timezone.utc
STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z\Z")
JOB_KEYS = {"title", "company", "sourceLink", "locationRestrictions", "sourceUpdatedAt", "listedUntil", "listedSalary", "employment"}
TOKEN = re.compile(r"[A-Za-z0-9._~-]{32,160}\Z")


def stamp(value):
    if not isinstance(value, str) or not STAMP.fullmatch(value):
        raise ValueError("Expected UTC timestamp")
    return datetime.fromisoformat(value[:-1] + "+00:00")


def text(value, limit):
    if (not isinstance(value, str) or not 0 < len(value) <= limit or not value.strip()
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise ValueError("Invalid listing text")
    return " ".join(value.split())


def normalize(payload, canonical_path, eligible, now):
    if not isinstance(payload, dict) or set(payload) != {"checkedAt", "jobs"}:
        raise ValueError("Invalid snapshot")
    checked = stamp(payload["checkedAt"])
    if checked < now - timedelta(days=2) or checked > now + timedelta(minutes=5):
        raise ValueError("Snapshot clock outside freshness window")
    rows = payload["jobs"]
    if not isinstance(rows, list) or len(rows) > MAX_JOBS:
        raise ValueError("Invalid job count")
    result = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != JOB_KEYS:
            raise ValueError("Invalid job fields")
        if row["employment"] != "Full time":
            raise ValueError("Digest is full-time only")
        link = row["sourceLink"]
        path = canonical_path(link)
        tags = row["locationRestrictions"]
        if not path or not isinstance(tags, list) or not 1 <= len(tags) <= 25:
            raise ValueError("Non-canonical or unscoped listing")
        tags = sorted({text(tag, 44) for tag in tags})
        if not eligible({"locationRestrictions": tags}):
            raise ValueError("Listing does not explicitly allow India")
        updated = stamp(row["sourceUpdatedAt"]) if row["sourceUpdatedAt"] is not None else None
        expiry = stamp(row["listedUntil"]) if row["listedUntil"] is not None else None
        if (updated and updated > checked + timedelta(minutes=5)) or (updated and expiry and updated >= expiry):
            raise ValueError("Invalid job chronology")
        salary = row["listedSalary"]
        if salary is not None:
            if not isinstance(salary, dict) or set(salary) != {"currency", "period", "min", "max"}:
                raise ValueError("Invalid salary")
            currency, period, low, high = (salary[k] for k in ("currency", "period", "min", "max"))
            if (not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency)
                    or period not in (None, "annual", "monthly", "hourly", "weekly")
                    or any(x is not None and (type(x) is not int or not 0 < x <= 100_000_000) for x in (low, high))
                    or (low is None and high is None) or (low is not None and high is not None and low > high)):
                raise ValueError("Invalid salary fields")
        if expiry and expiry <= now:
            continue
        item = {"title":text(row["title"],150), "company":text(row["company"],100), "sourceLink":link,
                "locationRestrictions":tags, "employment":row["employment"], "sourceUpdatedAt":updated.isoformat() if updated else None,
                "listedUntil":expiry.isoformat() if expiry else None, "listedSalary":salary}
        if path in result and result[path] != item:
            raise ValueError("Conflicting duplicate listing")
        result[path] = item
    return {"checkedAt":checked.isoformat(), "jobs":[result[key] for key in sorted(result)]}


class Snapshots:
    def __init__(self, directory, canonical_path, eligible, *, clock=lambda: datetime.now(UTC)):
        self.path = Path(directory) / "latest.json"
        self.canonical_path, self.eligible, self.clock = canonical_path, eligible, clock
        self.lock = Lock()

    def read(self):
        try:
            with self.path.open("rb") as f:
                raw = f.read(MAX_BYTES + 1)
        except FileNotFoundError:
            return None
        if len(raw) > MAX_BYTES:
            raise ValueError("Digest snapshot exceeds limit")
        return json.loads(raw)

    def put(self, payload):
        snapshot = normalize(payload, self.canonical_path, self.eligible, self.clock())
        with self.lock:
            last = self.read()
            if last and snapshot["checkedAt"] <= last["checkedAt"]:
                if snapshot == last:
                    return False
                # Clean retries after a listing expires may normalize to a
                # subset of the same snapshot. Compare before dropping expiry.
                if snapshot["checkedAt"] == last["checkedAt"]:
                    current = [j for j in last["jobs"] if not j["listedUntil"]
                               or datetime.fromisoformat(j["listedUntil"]) > self.clock()]
                    if current == snapshot["jobs"]:
                        return False
                raise FileExistsError("Outdated or conflicting snapshot")
            tmp = None
            try:
                with NamedTemporaryFile(dir=self.path.parent, delete=False) as stream:
                    tmp = Path(stream.name)
                    stream.write(json.dumps(snapshot, ensure_ascii=False).encode())
                    stream.flush()
                    os.fsync(stream.fileno())
                tmp.replace(self.path)
            finally:
                if tmp:
                    tmp.unlink(missing_ok=True)
            return True


class Receiver(BoundedHTTPServer):
    max_request_threads = 2
    request_queue_size = 4


class IngestHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def reply(self, code):
        self.send_response(code)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        return self.reply(404)

    def do_POST(self):
        if self.path != "/v1/snapshot":
            return self.reply(404)
        auth = self.headers.get_all("Authorization", [])
        if len(auth) != 1 or not compare_digest(auth[0].encode("latin1"), self.server.authorization):
            return self.reply(403)
        sizes = self.headers.get_all("Content-Length", [])
        if (self.headers.get("Transfer-Encoding") or len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,6}", sizes[0])
                or not 0 < int(sizes[0]) <= MAX_BYTES or self.headers.get_content_type() != "application/json"):
            return self.reply(400)
        try:
            body = self.rfile.read(int(sizes[0]))
            if len(body) != int(sizes[0]):
                return self.reply(400)
            payload = json.loads(body.decode("utf-8"))
            self.server.snapshots.put(payload)
        except FileExistsError:
            return self.reply(409)
        except (ValueError, UnicodeError, RecursionError):
            return self.reply(400)
        except OSError:
            return self.reply(503)
        return self.reply(204)


def configured(canonical_path, eligible):
    directory = os.environ.get("JOBS_DIGEST_DIR")
    bind = os.environ.get("JOBS_DIGEST_BIND")
    secret_path = os.environ.get("JOBS_DIGEST_TOKEN_FILE")
    if not any((directory, bind, secret_path)):
        return None, None
    if not all((directory, bind, secret_path)):
        raise ValueError("Digest requires state, internal bind IP, and token file")
    address = ip_address(bind)
    if address.version != 4 or address.is_unspecified or not address.is_private:
        raise ValueError("Digest bind must be a private IPv4 interface")
    folder = Path(directory)
    if not folder.is_absolute() or folder.is_symlink() or not folder.is_dir():
        raise ValueError("Digest state requires an owned writable directory")
    permissions = folder.stat()
    if permissions.st_uid != os.getuid() or permissions.st_mode & 0o077:
        raise ValueError("Digest state must be private to the service user")
    with Path(secret_path).open(encoding="ascii") as stream:
        secret = stream.read(162).strip()
    if not TOKEN.fullmatch(secret):
        raise ValueError("Digest token configuration invalid")
    snapshots = Snapshots(folder, canonical_path, eligible)
    server = Receiver((bind, 8310), IngestHandler)
    server.authorization = b"Bearer " + secret.encode("ascii")
    server.snapshots = snapshots
    return snapshots, server
