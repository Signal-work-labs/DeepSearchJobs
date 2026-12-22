from copy import deepcopy
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json

import release_guard as guard

OLD = "a" * 40
NEW = "b" * 40
IDS = {role:"sha256:" + ch * 64 for role,ch in zip(guard.SERVICES,"123345")}
NEW_IMAGES = {"feed":"sha256:" + "6" * 64, "gateway":"sha256:" + "7" * 64}


def rows():
    base = {role:{"name":role, "revision":OLD if role in guard.PAIRED else "",
                  "image":IDS[role], "user":"65532:65532", "readonly":True,
                  "privileged":False, "drop":["ALL"], "add":None, "security":["no-new-privileges:true"],
                  "ports":{}, "publish_all":False, "network_mode":"private", "running":True,
                  "health":"healthy" if role in {"worker-one","worker-two","model"} else None,
                  "restart":"no", "mounts":[], "networks":[], "tmpfs":{}} for role in guard.SERVICES}
    base["feed"]["networks"] = ["auth-feed","feed-egress"]
    base["gateway"]["networks"] = ["auth-matcher","gateway-egress","gateway-one","gateway-two"]
    base["gateway"]["tmpfs"] = {"/state":"size=16m,uid=65532,gid=65532,mode=0700"}
    base["gateway"]["mounts"] = [["/career-data","bind","/fictional/career",True],
                               ["/run/matcher/config.json","bind","/fictional/config",False]]
    base["auth"]["networks"] = ["auth-feed","auth-matcher","caddy"]
    base["auth"]["mounts"] = [["/run/owner","bind","/fictional/auth",False]]
    base["worker-one"]["networks"] = ["gateway-one","model-one"]
    base["worker-two"]["networks"] = ["gateway-two","model-two"]
    for role in ("worker-one","worker-two"):
        base[role]["tmpfs"] = {"/data":"size=32m,uid=65532,gid=65532,mode=0700","/tmp":"size=64m,mode=1777"}
    base["model"]["networks"] = ["model-one","model-two"]
    base["model"]["mounts"] = [["/model-store","bind","/fictional/model",False]]
    return base


class GuardTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.old = rows()
        self.good = self.tmp / "known-good.json"
        self.candidate = self.tmp / "candidate.json"
        for path, record in (
            (self.good, {"source":OLD,"images":{role:IDS[role] for role in guard.PAIRED},"topology":self.old}),
            (self.candidate, {"source":NEW,"images":NEW_IMAGES}),
        ):
            guard.save(path, {"version":1,"contract":guard.STATE_CONTRACT,"smoke":"synthetic record",**record})

    def invoke(self, command, live):
        with patch.object(guard, "snapshot", return_value=live), patch.object(guard,"check_auth") as gate, \
                patch.object(guard,"verify_images"), patch("sys.argv",["guard",command,"--known-good",str(self.good),
                            "--candidate",str(self.candidate)]), patch("sys.stdout",new_callable=StringIO) as out:
            guard.main()
            return json.loads(out.getvalue()),gate.call_count

    def test_preflight_returns_exact_candidate_only(self):
        packet, calls = self.invoke("preflight",self.old)
        self.assertEqual(packet["images"],NEW_IMAGES)
        self.assertEqual(calls,1)
        self.assertFalse(packet["changed"])

    def test_refuses_mount_or_dependency_drift(self):
        active = deepcopy(self.old)
        active["gateway"]["mounts"][0][2]="/fictional/copied-db"
        with self.assertRaisesRegex(ValueError,"drift: gateway"):
            self.invoke("preflight",active)
        active = deepcopy(self.old)
        active["auth"]["image"]="sha256:" + "8"*64
        with self.assertRaisesRegex(ValueError,"drift: auth"):
            self.invoke("preflight",active)

    def test_rollback_allows_interrupted_switch_but_rejects_unknown_image(self):
        mixed = deepcopy(self.old)
        mixed["feed"].update(image=NEW_IMAGES["feed"],revision=NEW)
        mixed["gateway"]["running"]=False
        packet,calls = self.invoke("rollback",mixed)
        self.assertEqual(packet["images"],{role:IDS[role] for role in guard.PAIRED})
        self.assertEqual(calls,0)
        mixed["feed"]["image"]="sha256:"+"9"*64
        with self.assertRaisesRegex(ValueError,"part of either"):
            self.invoke("rollback",mixed)

    def test_worker_storage_and_auth_edges_are_fail_closed(self):
        active = deepcopy(self.old)
        active["worker-two"]["networks"].append("gateway-one")
        with self.assertRaisesRegex(ValueError,"share a network"):
            guard.validate_topology(active)
        active = deepcopy(self.old)
        active["gateway"]["ports"]={"8308/tcp":[{"HostIp":"0.0.0.0"}]}
        with self.assertRaisesRegex(ValueError,"published ports"):
            guard.validate_topology(active)

    def test_revision_role_and_image_ids_are_verified(self):
        def inspect(_, ident, _fmt):
            role = next(role for role,image in NEW_IMAGES.items() if ident == image)
            return {"revision":NEW,"image":ident,"arch":"arm64","os":"linux","user":"65532:65532",
                    "contract":guard.STATE_CONTRACT,"role":role}
        with patch.object(guard,"inspect",side_effect=inspect):
            guard.verify_images(NEW_IMAGES,NEW)
            with self.assertRaisesRegex(ValueError,"Wrong role"):
                guard.verify_images({"feed":NEW_IMAGES["gateway"],"gateway":NEW_IMAGES["feed"]},NEW)
            with self.assertRaisesRegex(ValueError,"Source, platform"):
                guard.verify_images(NEW_IMAGES,OLD)

    def test_auth_gate_rejects_missing_no_store_or_wrong_status(self):
        class Reply:
            code=200
            headers={"Strict-Transport-Security":"max-age=3600"}
            def __enter__(self): return self
            def __exit__(self,*_): pass
        with patch.object(guard,"build_opener") as mocked:
            mocked.return_value.open.return_value=Reply()
            with self.assertRaisesRegex(ValueError,"Signed-out gate"):
                guard.check_auth()
