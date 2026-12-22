# Optional international remote pay watch
`higher-pay-watch.js` is a local-only n8n Code node candidate. Use **Run Once for
All Items** on a separate branch after the existing India AI daily digest's
filters, before rendering a dedicated pay section. Do not replace normal Jobs
results, Slack dedup, or n8n selection. Nothing is enabled by installing these
files. No network calls, résumé data, outreach, or live candidate submissions.

The normal editorial targets remain India-remote full-time AI/ML, AI platform
and infra, backend, or full-stack engineering, with good work-life balance
where independently established. Keep fully-remote scope (not onsite or hybrid
for this view); require explicit India before comparing compensation. Retain
original provider `locationRestrictions` in the upstream mapper. No
qualification score or work-life balance inference.

For publication as **above ₹30 LPA**, join an operator-reviewed, small mapping
`employerVerification` keyed by canonical candidate `sourceLink`. Record a
current direct employer listing URL, source for employer origin, verification
time, explicit India remote full-time employee eligibility, open status, and
an India-specific annual fixed INR base floor strictly greater than ₹30 lakh.
The script relies on those operator-reviewed fields; it does not independently
crawl or infer employment, origin, currency conversion, or pay guarantees.
Only use employer disclosure, not hiring-board estimates, US-only pay bands,
bonus/equity/CTC, or a pay range whose lower bound merely equals the cutoff.
A stated range is evidence, not a promised offer.

Partial or unsupported pay stays in **verify pay / eligibility**; an official
foreign-currency India base is not compared without a dated exchange rate.
Never use fluctuating FX as a baked-in threshold. A separate comparison could
later keep original amount, reference source/time and rounded INR estimate
distinct from the verified INR floor. Named employer disclosures can still need
confirmation of payroll vs contractor, fixed pay, shifts, and actual offer.

The input `jobs` array and existing result are preserved; read `payWatch` for the
optional section. If there is no verified role, report that rather than promote
unknown pay. Apply a narrow size/verification policy and skip employer review
records older than seven days. For the separate Jobs-app inbox, continue sending
only its existing allowlisted fields after this step: never send `payWatch` or
the verification map to the receiver.
