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

Both private image bases are refreshed and digest-pinned. The gateway also
applies available signed Debian package upgrades (including the bookworm
util-linux and libc fixes), then installs the unchanged hash-locked app
requirements using a hash-pinned pip 26.3.1 build. That pip release updates
vendored msgpack and urllib3. Neither private service uses an installer at
runtime, so both image builds uninstall pip and remove ensurepip's bundled
wheel. Candidate smoke tests require the actual runtime to import its
application modules as non-root and confirm those installer modules are
absent. The scanner remains unchanged and scans the resulting real filesystem.

Legacy npm lockfiles were updated within their existing direct dependency
ranges using `npm audit fix --package-lock-only --ignore-scripts` (no
`--force`). The root audit cleared, the legacy backend reduced to 12
findings (5 moderate, 7 high), and the legacy frontend to 2 (1 low, 1
moderate); both legacy TypeScript builds succeeded after script-free
`npm ci`. Remaining findings need separately reviewed dependency upgrades,
and the unfixed Debian findings still block the image check. This is
not a claim of a clean full-stack audit.
