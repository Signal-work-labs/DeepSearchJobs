# Optional employer-board discovery

Use operator-vetted (provider, board slug) tuples with discover(); never take URLs
or config from a search request. Empty config performs no requests. Preserve the
existing Himalayas feed and filters; merge_jobs(existing, supplemental) keeps the
first link for recognized ATS duplicates. Render the board slug as a source label,
not as a verified legal employer name. This adapter does not infer seniority or
eligibility from job descriptions or city names. Apply and validation remain manual.

Public GET docs: [Greenhouse](https://developers.greenhouse.io/job-board.html),
[Lever](https://github.com/lever/postings-api), [Ashby](https://developers.ashbyhq.com/docs/public-job-posting-api).
Verify provider and individual employer terms, attribution and reuse permissions
before redistributing listings. Public availability is not blanket redistribution
permission. No credentials, scraping, submissions, or background polling.

Supplementary rows have workplaceType=unverified; do not include them in a remote-only view or label them remote without independently verified structured work-arrangement evidence.

### Private, on-demand verification in Company Discovery

The production feed starts with no approved boards. An operator must check the
employer's official careers site links to the exact Ashby board and review
provider/employer terms, then explicitly configure up to three comma-separated
slugs using `JOBS_APPROVED_ASHBY_BOARDS` on the private feed only.
No config is accepted from a browser. Example variable shape: `example-board`
(illustrative only, not a vetted board). No production board is enabled by this PR.

The user must deliberately select a configured board and click **Check current
listings**. It checks the [official Ashby public API](https://developers.ashbyhq.com/docs/public-job-posting-api)
once; only explicitly listed remote, full-time, primary-country India records
with exact same-board posting URLs appear. Missing/ambiguous eligibility is
excluded. The page displays the check time and publisher-supplied publishedAt
when valid; neither guarantees employer freshness or original post date.
Salary/experience are not verified. No descriptions, contact data, applicant
data, model inputs, application submissions, background polling, or external
résumé processing. Links are opened by the user.

The verifier is separate from the Himalayas feed. HTTPS is fixed to the API
host, DNS public answers only with pinned address and hostname TLS, no redirects
or proxies, bounded 1 MB responses, limited time, one in-flight request and a
30-second cooldown. The owner Google proxy and no-store/noindex gates remain
unchanged. Greenhouse and Lever remain offline adapters, not enabled verification.
