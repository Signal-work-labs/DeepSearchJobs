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
