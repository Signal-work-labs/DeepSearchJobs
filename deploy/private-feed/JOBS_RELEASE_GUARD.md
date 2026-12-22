# Jobs/Matcher paired release and recovery

This guard is read-only with respect to Docker and production data. A reviewed
PR does not deploy. Use the tested existing operator release process; do not run
a new project over production volumes. Scope is both **feed + matcher gateway**
together. Keep OAuth, model, worker-one and worker-two pinned and unchanged.
No auth or data values are read. The operator manifest contains private mount
paths and must stay on the deployment host, not be committed.

## Before production

1. Verify the approved PR is merged and exact 40-character reviewed source is on
   main. In a separate clean checkout at that commit, build both ARM64 images
   together. Do not build on the live checkout or pull/build during the switch.
   Add these OCI/application labels to **both** local builds:

   ```sh
   rev=$(git rev-parse HEAD)
   contract='jobs-paired-v1:career-sqlite-v1:queue-tmpfs-v1:worker-pdf-v1'
   cd deploy/private-feed
   for role in feed gateway; do
     dockerfile=Dockerfile
     [ "$role" != gateway ] || dockerfile=Dockerfile.matcher
     docker build --platform linux/arm64 -f "$dockerfile" \
       --label "org.opencontainers.image.revision=$rev" \
       --label "io.signalwork.jobs.state-contract=$contract" \
       --label "io.signalwork.jobs.component=$role" \
       -t "jobs-release-$role:$rev" .
   done
   ```

   A change to the worker contract, auth, storage schema, persistent mounts, or
   enabled n8n digest state needs its own reviewed migration and recovery plan;
   do not increment/reuse this compatibility label to bypass the guard.
2. Run focused regression suites and smoke **the immutable built images** in
   an isolated equivalent topology, two synthetic Google subjects + distinct
   fixture PDFs, signed-out Jobs and Matcher, normal authorized Jobs/role
   selection, original and tailored previews, denied cross-account access and
   career data persisted across gateway restart. Existing suite:
   `python -m unittest test_app test_matcher_portal test_matcher_google test_matcher_google_signature test_matcher_upload_guard test_bounded_http`.
   The guard requires a reviewed smoke evidence reference but does not assert
   the truth of a manually entered reference. Attach its command output and exact
   image IDs (the local Docker image `Id`, not a mutable tag) to the release record.
3. Transfer already-built immutable images to the release host with the existing
   operator transport. Validate resulting image IDs/labels. Create a local mode
   0600 candidate JSON, never in Git:
   `{"version":1,"contract":"jobs-paired-v1:career-sqlite-v1:queue-tmpfs-v1:worker-pdf-v1","source":"<full tested git rev>","images":{"feed":"sha256:<feed ID>","gateway":"sha256:<gateway ID>"},"smoke":"<reviewed synthetic smoke evidence reference>"}`.
4. While the verified known-good pair is live, test through the actual edge with
   authorized synthetic accounts. Zip/archive the two immutable known-good
   images securely, keep their exact Compose/overlay configuration and a consistent
   protected career DB backup (SQLite backup API, not just copying a live file),
   and rehearse its restore on a disposable copy. Never point a fixture at live
   data. **Restarting the gateway clears active résumé drafts and queues even
   though their career workspace persists**; ask people to finish active drafts or
   accept interruption first. Workers/auth/model are not recreated.
5. From the trusted deployment host, record and check the reviewed pair:

   ```sh
   python3 deploy/private-feed/release_guard.py capture \
     --known-stable-smoke '<existing signed-in synthetic verification reference>' \
     --out /private/ops/jobs-known-good.json
   python3 deploy/private-feed/release_guard.py preflight \
     --known-good /private/ops/jobs-known-good.json --candidate /private/ops/jobs-candidate.json
   ```

   Signed-out GETs verify 401/403 on Jobs and Matcher and 200 sign-in, along with
   no-store and HSTS. They do not verify Google sign-in or real-user access.
   Keep legacy known-good tagged and locally present (capture validates its
   deployed source label, not that it predated the new compatibility labels).
   No releases from a mismatched image pair or changed runtime graph.

## Switch, verify, or roll back

Use the existing reviewed Compose projects: `deepsearchjobs-google/feed` and
`dsj-source-release/matcher-gateway`. Retain the original environment, mounts,
networks, resource/isolation settings, auth/worker/model images and services.
Resolve planned image IDs to dedicated local release tags and confirm each tag
still resolves to the exact SHA immediately before the switch; **no build/pull**
or dependencies recreated. Run the preflight immediately before touching
production under the operator's deployment lock; if topology changes, stop.
A printed preflight is a plan, not a deployment or proof of transactional safety.

After switching both services, replace `preflight` with `postflight` to verify
the exact pair and external signed-out gates. Recheck signed-in end-to-end with
disposable synthetic identity/data and ensure career data can still be read on
the unchanged mounted location. Stop on unexpected status or access.

If either half or subsequent smoke fails, invoke `rollback` with the same two
files. A partial switch is allowed only when each live role is one of that
role’s exact named release IDs. Restore the **old feed and gateway together**
with their immutable IDs and existing topology. Do not run `down -v`, prune,
clear match state manually, replace the career mount, or recreate auth/model/
workers. A rollback also clears transient in-memory drafts. Do not restore the
backup onto a healthy live SQLite database: first preserve it and rehearse in a
disposable location; request explicit approval for data recovery. After restoring
the pair run `preflight` again to verify the known-good image and auth gates and
repeat the signed-in smoke. If old images are absent, topology drift exists, or
the release changes state/auth compatibility, stop and recover via the reviewed
operator procedure instead.
