"""Read-only Jobs release/rollback guard. It never changes Docker or user data."""
import argparse
import json
from pathlib import Path
import re
import subprocess
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPRedirectHandler, Request

PAIRED = ("feed", "gateway")
ANCHORS = ("worker-one", "worker-two", "model", "auth")
SERVICES = PAIRED + ANCHORS
LIVE = {
    "feed":"deepsearchjobs-google-feed-1",
    "gateway":"dsj-source-release-matcher-gateway-1",
    "worker-one":"dsj-source-release-matcher-one-1",
    "worker-two":"dsj-source-release-matcher-two-1",
    "model":"deepsearchjobs-google-matcher-model-1",
    "auth":"deepsearchjobs-google-auth-1",
}
COMMIT = re.compile(r"[0-9a-f]{40}\Z")
IMAGE = re.compile(r"sha256:[0-9a-f]{64}\Z")
STATE_CONTRACT = "jobs-paired-v1:career-sqlite-v1:queue-tmpfs-v1:worker-pdf-v1"
ORIGIN = "https://jobs.signalworklabs.dev"

# Field allowlist: no environment, commands, application logs, or file contents.
CONTAINER = """{"name":{{json .Name}},"image":{{json .Image}},"revision":{{json (index .Config.Labels "org.opencontainers.image.revision")}},"user":{{json .Config.User}},"readonly":{{json .HostConfig.ReadonlyRootfs}},"privileged":{{json .HostConfig.Privileged}},"drop":{{json .HostConfig.CapDrop}},"add":{{json .HostConfig.CapAdd}},"security":{{json .HostConfig.SecurityOpt}},"ports":{{json .HostConfig.PortBindings}},"publish_all":{{json .HostConfig.PublishAllPorts}},"network_mode":{{json .HostConfig.NetworkMode}},"tmpfs":{{json .HostConfig.Tmpfs}},"mounts":{{json .Mounts}},"networks":{{json .NetworkSettings.Networks}},"running":{{json .State.Running}},"health":{{if .State.Health}}{{json .State.Health.Status}}{{else}}null{{end}},"restart":{{json .HostConfig.RestartPolicy.Name}}}"""
META = """{"image":{{json .Id}},"revision":{{json (index .Config.Labels "org.opencontainers.image.revision")}},"contract":{{json (index .Config.Labels "io.signalwork.jobs.state-contract")}},"role":{{json (index .Config.Labels "io.signalwork.jobs.component")}},"os":{{json .Os}},"arch":{{json .Architecture}},"user":{{json .Config.User}}}"""


def require(value, message):
    if not value:
        raise ValueError(message)


def inspect(kind, name, fmt):
    result = subprocess.run(["docker", kind, "inspect", "--format", fmt, name],
                            capture_output=True, text=True, timeout=12)
    require(result.returncode == 0, f"Missing or unreadable Docker {kind}: {name}")
    return json.loads(result.stdout)


def snapshot(names=LIVE):
    result = {}
    for role, name in names.items():
        row = inspect("container", name, CONTAINER)
        row["mounts"] = sorted([[m["Destination"],m["Type"],m["Source"],m["RW"]] for m in row["mounts"]],
                               key=lambda mount:mount[0])
        row["networks"] = sorted(row["networks"])
        row["tmpfs"] = row["tmpfs"] or {}
        result[role] = row
    return result


def validate_topology(rows, *, running=True, paired=True):
    require(set(rows) == set(SERVICES), "Expected exactly six production roles")
    for role, row in rows.items():
        require(IMAGE.fullmatch(row["image"]), f"Invalid running immutable image ID for {role}")
        require((row["user"] == "65532:65532" or (role == "auth" and row["user"] == "65532"))
                and row["readonly"] and not row["privileged"]
                and "ALL" in (row["drop"] or []) and not row["add"] and not row["ports"]
                and not row["publish_all"] and row["network_mode"] != "host"
                and "no-new-privileges:true" in (row["security"] or []),
                f"Unsafe container isolation or published ports: {role}")
        if running:
            require(row["running"] and row["health"] in (None, "healthy"),
                    f"Runtime is not ready: {role}")
            if role in ("worker-one","worker-two","model"):
                require(row["health"] == "healthy", f"Missing healthy runtime probe: {role}")
    feed, gateway = (rows[role] for role in PAIRED)
    mounts = {m[0]:m[1:] for m in gateway["mounts"]}
    require(set(mounts) == {"/career-data","/run/matcher/config.json"}
            and mounts["/career-data"][0] == "bind" and mounts["/career-data"][2] is True
            and mounts["/run/matcher/config.json"][0] == "bind" and mounts["/run/matcher/config.json"][2] is False,
            "Gateway must retain its dedicated writable career DB and read-only auth config binds")
    require(set(gateway["tmpfs"]) == {"/state"} and not feed["mounts"] and not feed["tmpfs"],
            "Gateway queue must stay in /state tmpfs; current Jobs feed must remain stateless")
    for n in ("one","two"):
        worker = rows["worker-"+n]
        require(not worker["mounts"] and set(worker["tmpfs"]) == {"/data","/tmp"},
                "Worker résumé data must remain disposable tmpfs")
        require(set(worker["networks"]) & set(gateway["networks"]), "Gateway lacks a worker-only upstream")
        require(not set(worker["networks"]) & set(rows["auth"]["networks"]), "Worker exposed toward OAuth ingress")
    require(not set(rows["worker-one"]["networks"]) & set(rows["worker-two"]["networks"]),
            "Worker accounts share a network")
    require(rows["worker-one"]["image"] == rows["worker-two"]["image"],
            "Worker versions differ")
    require(COMMIT.fullmatch(feed["revision"] or "") and COMMIT.fullmatch(gateway["revision"] or ""),
            "Feed and gateway require verified source revisions")
    if paired:
        require(feed["revision"] == gateway["revision"], "Feed and gateway must have the same verified source revision")
    require(all({"uid=65532","gid=65532","mode=0700"} <= set(rows[role]["tmpfs"][path].split(","))
                for role,path in (("gateway","/state"),("worker-one","/data"),("worker-two","/data"))),
            "Queue and résumé tmpfs must be owned and private")
    for role, destination in (("auth","/run/owner"),("model","/model-store")):
        binds = rows[role]["mounts"]
        require(len(binds) == 1 and binds[0][0] == destination and binds[0][1] == "bind" and binds[0][3] is False,
                f"Expected read-only private bind: {role}")
    require(set(feed["networks"]) & set(rows["auth"]["networks"])
            and set(gateway["networks"]) & set(rows["auth"]["networks"]),
            "OAuth proxy does not reach the two public-facing private services")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def check_auth():
    opener = build_opener(NoRedirect)
    for path, expected in (("/jobs", {401, 403}), ("/match", {401, 403}),
                           ("/match/career", {401, 403}), ("/oauth2/sign_in?rd=%2Fjobs", {200})):
        try:
            got = opener.open(Request(ORIGIN + path, method="GET"), timeout=10)
        except HTTPError as exc:
            got = exc
        with got:
            require(got.code in expected and "no-store" in (got.headers.get("Cache-Control") or "").lower(),
                    f"Signed-out gate or no-store header failed: {path}")
            require(bool(got.headers.get("Strict-Transport-Security")), f"HTTPS policy absent: {path}")


def load(path):
    return json.loads(Path(path).read_text())


def save(path, value):
    # Operator-owned evidence only. No default file path or overwrite.
    import os
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as file:
        json.dump(value, file, sort_keys=True, indent=2)
        file.write("\n")


def compatible(old, current):
    for role in SERVICES:
        invariant = ["name", "user", "readonly", "privileged", "drop", "add", "security",
                     "ports", "publish_all", "network_mode", "tmpfs", "mounts", "networks", "restart"]
        if role in ANCHORS:
            invariant.append("image")
        require(all(old[role][x] == current[role][x] for x in invariant),
                f"Live topology or pinned dependency drift: {role}")


def verify_images(images, source, *, legacy=False):
    require(COMMIT.fullmatch(source), "Expected complete git revision")
    require(set(images) == set(PAIRED) and len(set(images.values())) == 2, "Expected distinct feed and gateway images")
    for role, ident in images.items():
        require(IMAGE.fullmatch(ident), "Expected immutable sha256 image ID, not a tag")
        meta = inspect("image", ident, META)
        require(meta["image"] == ident and meta["revision"] == source
                and meta["os"] == "linux" and meta["arch"] == "arm64" and meta["user"] == "65532:65532",
                f"Source, platform, user or immutable identity mismatch: {role}")
        if not legacy:
            require(meta["role"] == role and meta["contract"] == STATE_CONTRACT,
                    f"Wrong role or incompatible state protocol: {role}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command",required=True)
    capture = sub.add_parser("capture", help="Record currently healthy image pair and topology into a new private file")
    capture.add_argument("--out", required=True)
    capture.add_argument("--known-stable-smoke", required=True, help="Operator evidence reference for current stable authenticated Jobs/career/matcher smoke")
    preflight = sub.add_parser("preflight", help="Verify current topology, known good and candidate artifact; print a read-only plan")
    preflight.add_argument("--known-good",required=True)
    preflight.add_argument("--candidate",required=True)
    post = sub.add_parser("postflight", help="Verify expected candidate is currently running and signed-out gates pass")
    post.add_argument("--known-good",required=True)
    post.add_argument("--candidate", required=True)
    rollback = sub.add_parser("rollback", help="Print only the compatible known-good image pair; never restart containers")
    rollback.add_argument("--known-good",required=True)
    rollback.add_argument("--candidate",required=True)
    args = parser.parse_args()
    live = snapshot()
    validate_topology(live, running=args.command != "rollback", paired=args.command != "rollback")
    active = {role:live[role]["image"] for role in PAIRED}
    if args.command == "capture":
        check_auth()
        source = live["feed"]["revision"]
        verify_images(active, source, legacy=True)
        require(args.known_stable_smoke.strip(), "Known-good capture requires signed-in synthetic evidence")
        save(args.out, {"version":1, "contract":STATE_CONTRACT, "source":source, "images":active,
                        "topology":live, "smoke":args.known_stable_smoke})
        print("Recorded stable production pair; no service changed.")
        return
    last = load(args.known_good)
    candidate = load(args.candidate)
    for record in (last, candidate):
        require(record.get("version") == 1 and record.get("contract") == STATE_CONTRACT
                and isinstance(record.get("smoke"), str) and record["smoke"].strip(),
                "Incompatible state contract or missing operator smoke reference")
    validate_topology(last["topology"])
    require(last["source"] == last["topology"]["feed"]["revision"]
            and last["images"] == {role:last["topology"][role]["image"] for role in PAIRED},
            "Known-good record doesn't match its captured topology")
    compatible(last["topology"], live)
    verify_images(last["images"], last["source"], legacy=True)
    if args.command == "rollback":
        # Accept either known release ID in either of the corresponding slots:
        # recovery must also work when recreation stopped between the two jobs.
        require(all((active[role], live[role]["revision"]) in
                    ((last["images"][role], last["source"]), (candidate["images"][role], candidate["source"]))
                    for role in PAIRED),
                "Running image not part of either named release; reconcile manually")
    else:
        verify_images(candidate["images"], candidate["source"])
        expected = candidate if args.command == "postflight" else last
        require(active == expected["images"] and live["feed"]["revision"] == expected["source"],
                "Unexpected active image pair; refusing the release plan")
        check_auth()
    target = last if args.command == "rollback" else candidate
    print(json.dumps({"action":args.command, "source":target["source"], "images":target["images"],
                      "contract":STATE_CONTRACT, "changed":False}, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, ValueError, TypeError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"Jobs release guard refused: {exc}")
