"""Private, local career planning based on published text and user-entered facts."""
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from secrets import token_hex
import sqlite3

LIMIT = 30
STATUSES = {"Considering", "Preparing", "Applied", "Interviewing", "Closed"}
PRACTICE_LIMIT = 120
PRACTICE_ROLE_LIMIT = 30
PRACTICE_TEXT_LIMIT = 400
PRACTICE_STATES = {"Draft", "Rehearsed"}
REVIEW_INTERVALS = (1, 3, 7, 14)
PRACTICE_HISTORY_LIMIT = 8


class PracticeConflict(Exception):
    """A stale tab must not overwrite or delete newer private notes."""


def practice_prompt_id(ref, role, requirement):
    # Bind an answer to the exact published excerpt (or general prompt) and role.
    # Never trust client-supplied prompt wording or reuse an index across edits.
    return sha256(json.dumps([ref, role, requirement], ensure_ascii=False).encode()).hexdigest()


def _career_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS private_career (
        account TEXT NOT NULL, id TEXT NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT '', PRIMARY KEY(account,id))""")


def _practice_rows(db, account):
    # Keep answers in the existing owner-partitioned table. The old gateway's
    # export, clear-all and account deletion still cover these records on rollback.
    return [{**json.loads(value), "prompt": ident, "stage": status} for ident, value, status
            in db.execute("SELECT id,value,status FROM private_career WHERE account=? AND kind='practice'"
                          " ORDER BY rowid DESC", (account,)).fetchall()]


def _practice_text(value):
    if not isinstance(value, str) or len(value) > PRACTICE_TEXT_LIMIT or any(
            ord(c) < 32 and c not in "\n\r\t" for c in value):
        raise ValueError("Enter at most 400 characters in each field.")
    return value.strip()


def practice_today():
    """A calendar day is UTC, consistently across devices."""
    return datetime.now(timezone.utc).date()


def practice_due(row, today):
    """Legacy rehearsed answers are eligible for their first dated review."""
    if row.get("stage") != "Rehearsed":
        return False
    due = row.get("study", {}).get("due")
    return due is None or date.fromisoformat(due) <= today


def practice_next(questions, current, today):
    """Recommend a current prompt only: unanswered, draft, then oldest review."""
    for prompt in questions:
        if prompt not in current:
            return prompt, "Start an unanswered prompt"
    for prompt in questions:
        if current[prompt]["stage"] == "Draft":
            return prompt, "Finish a draft answer"
    due = [prompt for prompt in questions if practice_due(current[prompt], today)]
    if due:
        return min(due, key=lambda prompt: current[prompt].get("study", {}).get("due") or ""), "Rehearse a due answer"
    return None, None


def _study_update(previous, action, today, interval=None):
    old = previous.get("study", {}) if previous else {}
    history = [*old.get("history", []), {"date": today.isoformat(), "event": action}]
    return {"history": history[-PRACTICE_HISTORY_LIMIT:],
            "interval": interval,
            "due": (today + timedelta(days=REVIEW_INTERVALS[interval])).isoformat()
                   if interval is not None else None}


class CareerWorkspace:
    def __init__(self, path):
        self.path = path

    @classmethod
    def open_private(cls, filename):
        path = Path(filename)
        if not path.is_absolute() or path.name in {"", ".", ".."}:
            raise ValueError("Career database needs an absolute private path.")
        parent = path.parent
        info = parent.lstat()
        if (parent.resolve() != parent or not stat.S_ISDIR(info.st_mode)
                or stat.S_IMODE(info.st_mode) != 0o700 or info.st_uid != os.geteuid()):
            raise ValueError("Career database directory must be owned by the gateway with mode 0700.")
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                    or info.st_uid != os.geteuid() or info.st_nlink != 1):
                raise ValueError("Career database must be a private regular file.")
        finally:
            os.close(fd)
        return cls(path)

    def edit(self, account, action, value, status=""):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("PRAGMA secure_delete = ON")
            db.execute("BEGIN IMMEDIATE")
            _career_schema(db)
            if action == "remove":
                db.execute("DELETE FROM private_career WHERE account=? AND id=? AND kind!='practice'", (account, value))
            elif action == "clear":
                if value != "CLEAR":
                    raise ValueError("Type CLEAR to delete your career data.")
                db.execute("DELETE FROM private_career WHERE account=?", (account,))
            elif action == "edit":
                ident, _, fact = value.partition(":")
                fact = " ".join(fact.split())
                if not 5 <= len(fact) <= 500:
                    raise ValueError("Enter between 5 and 500 characters.")
                db.execute("UPDATE private_career SET value=? WHERE account=? AND kind='fact' AND id=?",
                           (fact, account, ident))
            elif action == "salary":
                match = re.fullmatch(r"([1-9][0-9]{0,2})\s*[-–]\s*([1-9][0-9]{0,2})", value.strip())
                if not match or int(match.group(1)) > int(match.group(2)):
                    raise ValueError("Enter an annual INR range in lakhs, for example 20-30.")
                db.execute("DELETE FROM private_career WHERE account=? AND kind='salary'", (account,))
                db.execute("INSERT INTO private_career VALUES(?,?,?,?,?)",
                           (account, token_hex(16), "salary", "-".join(match.groups()), ""))
            elif action == "update":
                ident, _, stage = value.partition(":")
                if stage not in STATUSES:
                    raise ValueError("Invalid stage")
                db.execute("UPDATE private_career SET status=? WHERE account=? AND kind='track' AND id=?",
                           (stage, account, ident))
            elif action in {"fact", "track"}:
                value = " ".join(value.split())
                if not 5 <= len(value) <= 500:
                    raise ValueError("Enter between 5 and 500 characters.")
                if action == "track" and db.execute(
                    "SELECT 1 FROM private_career WHERE account=? AND kind='track' AND value=?", (account, value)
                ).fetchone():
                    return []
                if db.execute("SELECT count(*) FROM private_career WHERE account=? AND kind=?",
                              (account, action)).fetchone()[0] >= LIMIT:
                    raise ValueError("Delete an old item first.")
                db.execute("INSERT INTO private_career VALUES(?,?,?,?,?)",
                           (account, token_hex(16), action, value, status))
            elif action != "list":
                raise ValueError("Unknown career action")
            return db.execute("SELECT id,kind,value,status FROM private_career WHERE account=? AND kind!='practice' ORDER BY rowid DESC",
                              (account,)).fetchall()

    def practices(self, account, ref=None):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            _career_schema(db)
            return [row for row in _practice_rows(db, account) if ref is None or row["listing"] == ref]

    def save_practice(self, account, ref, prompt, role, requirement, revision,
                      situation, contribution, outcome, stage):
        if prompt != practice_prompt_id(ref, role, requirement):
            raise ValueError("The prompt changed. Reopen the role.")
        situation, contribution, outcome = map(_practice_text, (situation, contribution, outcome))
        if not any((situation, contribution, outcome)):
            raise ValueError("Write at least one part of your answer.")
        if stage not in PRACTICE_STATES or (stage == "Rehearsed" and not all(
                (situation, contribution, outcome))):
            raise ValueError("Complete the three parts before marking your answer rehearsed.")
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("PRAGMA secure_delete = ON")
            db.execute("BEGIN IMMEDIATE")
            _career_schema(db)
            records = _practice_rows(db, account)
            previous = next((row for row in records if row["prompt"] == prompt and row["listing"] == ref), None)
            if (previous["revision"] if previous else "new") != revision:
                raise PracticeConflict()
            fields = {"listing": ref, "role": role, "requirement": requirement,
                      "situation": situation, "contribution": contribution, "outcome": outcome}
            changed = (previous is None or previous["stage"] != stage or any(
                previous[key] != value for key, value in fields.items()))
            # Editing or returning to a draft resets the schedule. Saving the same
            # answer does not silently count as another rehearsal.
            study = (_study_update(previous, "Rehearsed" if stage == "Rehearsed" else "Draft saved",
                                   practice_today(), 0 if stage == "Rehearsed" else None)
                     if changed else previous.get("study"))
            payload = {**fields, "revision": token_hex(16)}
            if study is not None:
                payload["study"] = study
            record = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            if previous is None:
                if len(records) >= PRACTICE_LIMIT:
                    raise ValueError("Delete an old practice answer before adding another.")
                roles = {row["listing"] for row in records}
                if ref not in roles and len(roles) >= PRACTICE_ROLE_LIMIT:
                    raise ValueError("Delete old role practice answers before adding another role.")
                db.execute("INSERT INTO private_career VALUES(?,?,?,?,?)",
                           (account, prompt, "practice", record, stage))
            else:
                db.execute("UPDATE private_career SET value=?, status=? WHERE account=? AND id=? AND kind='practice'",
                           (record, stage, account, prompt))

    def review_practice(self, account, ref, prompt, revision):
        """Log an explicit rehearsal only when due; never change answer text."""
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("PRAGMA secure_delete = ON")
            db.execute("BEGIN IMMEDIATE")
            _career_schema(db)
            previous = next((row for row in _practice_rows(db, account)
                             if row["prompt"] == prompt and row["listing"] == ref), None)
            if previous is None or previous["revision"] != revision:
                raise PracticeConflict()
            today = practice_today()
            if not practice_due(previous, today):
                raise ValueError("Only a rehearsed answer due for review can advance its schedule.")
            interval = previous.get("study", {}).get("interval")
            interval = 0 if interval is None else min(interval + 1, len(REVIEW_INTERVALS) - 1)
            payload = {key: value for key, value in previous.items() if key not in {"prompt", "stage"}}
            payload["study"] = _study_update(previous, "Reviewed", today, interval)
            payload["revision"] = token_hex(16)
            db.execute("UPDATE private_career SET value=? WHERE account=? AND id=? AND kind='practice'",
                       (json.dumps(payload, ensure_ascii=False, separators=(",", ":")), account, prompt))

    def delete_practice(self, account, ref, prompt, revision):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("PRAGMA secure_delete = ON")
            db.execute("BEGIN IMMEDIATE")
            _career_schema(db)
            records = _practice_rows(db, account)
            previous = next((row for row in records if row["prompt"] == prompt and row["listing"] == ref), None)
            if previous is None or previous["revision"] != revision:
                raise PracticeConflict()
            db.execute("DELETE FROM private_career WHERE account=? AND id=? AND kind='practice'", (account, prompt))
            return any(row["listing"] == ref and row["prompt"] != prompt for row in records)


def role_fit(listing, evidence):
    """Show provider statements exactly; a missing text match is not proof of a gap."""
    raw = listing.description
    chunks = re.split(r"(?<=[.!?;])\s+|\n+", raw)
    requirement = re.compile(r"\b(required|requirements?|must|minimum|proficiency|experience with|years of experience)\b", re.I)
    excerpts = [x.strip()[:380] for x in chunks if 15 <= len(x) and requirement.search(x)][:6]
    tokens = lambda value: set(re.findall(r"[\w+.#-]{3,}", value.casefold()))
    facts = [(value, tokens(value)) for _, kind, value, _ in evidence if kind == "fact"]
    shared = []
    for excerpt in excerpts:
        matched = []
        for fact, fact_words in facts:
            overlap = (tokens(excerpt) & fact_words) - {"and", "the", "for", "with", "you", "your", "experience", "required"}
            if len(overlap) >= 2:
                matched.append(fact)
        shared.append((excerpt, matched[:2]))
    return shared


ANNUAL_RANGE = re.compile(r"(?<![\w.])(?:₹\s*|INR\s*)?([1-9][0-9]{0,2})(?:\s*LPA)?\s*[-–]\s*(?:₹\s*|INR\s*)?([1-9][0-9]{0,2})\s*LPA\b", re.I)


def salary_evidence(listing, items):
    """Compare only a clearly labelled annual INR range, not inferred conversion."""
    matches = ANNUAL_RANGE.findall(listing.description)
    if len(set(matches)) != 1:
        provider = ("Source field: " + listing.salary + ". Pay period unverified. ") if listing.salary else ""
        return provider + "Unknown for comparison. No unambiguous annual INR range was found."
    low, high = map(int, matches[0])
    if low > high:
        return "Unknown for comparison. Confirm compensation with the employer."
    base = f"Listing text states {low}–{high} LPA. Confirm base pay versus total compensation."
    preferred = next((value for _, kind, value, _ in items if kind == "salary"), None)
    if not preferred:
        return base + " No personal target saved."
    first, last = map(int, preferred.split("-"))
    return base + (f" Overlaps your {first}–{last} LPA target." if max(low, first) <= min(high, last)
                   else f" Does not overlap your {first}–{last} LPA target.")
