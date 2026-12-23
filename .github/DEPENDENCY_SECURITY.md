# Dependency security checks

The read-only dependency-security workflow runs on PRs into main, pushes to
main, manual runs, and weekly even when no PR changes. It does not log in to a
registry, publish images, deploy, or access private application data.

- npm: scan each of the three committed lockfiles, including development
  dependencies; moderate and above fail. No dependency installation or
  lifecycle scripts are needed.
- Python: strictly audit both hash-locked private Matcher dependencies, including
  transitives, without installing the application packages. Any advisory or
  skipped dependency fails the check.
- Containers: build the private feed and gateway on Linux ARM64, then scan the
  exact local image archives for high/critical OS and library advisories
  (including unfixed advisories). No Docker socket is passed to the scanner.

The ARM Matcher worker's hash lock is audited, but its final image is not
covered by the container check: worker context requires a separately pinned
upstream source checkout. The original upstream worker deployment also has
separate, incompletely locked runtime dependencies (including unpinned
`hf_xet`); npm audits cover its frontend/backend but not that Python runtime.
Those gaps must be closed before claiming full stack/image coverage.

Dependabot configuration asks GitHub for weekly dependency update PRs. This
does not enable repository-level alerts or security updates by itself, and
custom Python input/hash filenames must be checked for updater support. Review
and regenerate hash locks when an upstream version changes, and never merge
an update PR before the check results are reviewed. A finding must be fixed
or the release held; do not ignore advisories just to get a passing check.

## December 23 remediation

The initial Debian candidates had unfixed base distribution advisories.
Both private service candidates now use the official pinned Python 3.13
Alpine 3.24 base and signed Alpine package upgrades. All six original
gateway dependencies downloaded successfully with their existing hashes
for CPython 3.13/musllinux ARM64: cffi and cryptography have native wheels
and the remaining four dependencies have universal wheels. No package
version, service path, port, or numeric user changed. This is a candidate
base change, not a production migration; the separately built model worker
and its glibc lock are untouched.

The gateway uses hash-pinned pip 26.3.1 with patched vendored msgpack and
urllib3 during build. Neither private service needs an installer at runtime,
so both remove pip and ensurepip's bundled wheel. CI checks non-root UID/GID,
CA trust, SQLite, imports, absence of installers, and runs existing
synthetic feed/authorization/ownership/PDF tests inside exact candidates
on native Linux ARM64 with no network, read-only filesystems, and temporary
test state. App source is not overlaid, only synthetic tests and the
hash-verified test-only PDF reader. The actual candidate build/test/scan
must pass before any release is considered. No scan findings are suppressed.

Legacy npm lockfiles were updated within their existing direct dependency
ranges using `npm audit fix --package-lock-only --ignore-scripts` (no
`--force`). The root audit cleared, the legacy backend reduced to 12
findings (5 moderate, 7 high), and the legacy frontend to 2 (1 low, 1
moderate); both legacy TypeScript builds succeeded after script-free
`npm ci`. Remaining findings need separately reviewed dependency upgrades,
and any remaining candidate image findings still block release. This is
not a claim of a clean full-stack audit.

The second remediation round upgraded the existing adm-zip, protobufjs, and
sharp pins to 0.6.1, 7.6.6, and 0.35.6 respectively, within their immediate
dependents' stated compatible ranges. Removed the global brace-expansion 1.x
override so each consumer can resolve its intended major version. Updated
i18next to the fixed 26.x line and migrated the removed `initImmediate`
option to `initAsync` per the upstream migration guide; the patched
i18next-http-backend 4.x is retained. Root and frontend audits now clear;
backend has four remaining findings. Both builds and three offline synthetic
tests passed, covering the compiled Fastify translation/ICU plugin,
React locale rendering/fallback, and the patched ZIP, protobuf, and native
image APIs. These checks run independently of the audit result in CI.

Remaining backend blockers require compatible vendor updates rather than
arbitrary overrides:

- `@fastify/swagger-ui` latest 6.1.5 still requires `@fastify/static ^10.1.0`;
  static 10.x requires glob ^13.0.0. The last 13.x glob and 10.x minimatch
  releases are still reported vulnerable. Do not force a major static,
  glob or minimatch override across that unsupported chain.
- ExcelJS latest 4.4.0 requires unzipper ^0.10.11; its security fix is in
  unzipper 0.12.5 outside that range. Do not downgrade ExcelJS or force
  the vulnerable import pipeline through an unsupported transitive version.

The strict backend audit is still expected to fail on those four rows.
