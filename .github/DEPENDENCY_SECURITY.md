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
