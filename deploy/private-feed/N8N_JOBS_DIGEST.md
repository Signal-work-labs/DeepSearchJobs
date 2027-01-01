# Private n8n daily AI jobs digest
Jobs already searches Himalayas directly. This optional inbox is a bounded snapshot
of the existing digest, not another crawler or replacement for Jobs search. No
settings change, outbound request, or extra database occurs when disabled.

## n8n producer
On workflow `SwlIndiaJobsP001`, branch from **Filter, deduplicate and preview**
before Slack's new-item selection. Map the whole selected list (up to 12), retain
the provider's actual `locationRestrictions` on each item before this mapping,
and let the Jobs app independently require explicit India eligibility while
excluding worldwide results. Publish only a complete successful collection, not
partial/failing fetches; if all lookups succeeded and found zero, send an empty
list. Keep the producer's same `checkedAt` value and body during retry. Do not
send Slack delivery IDs, exclusion reasons, resumes, descriptions, contact info,
tokens, or salary/fit guesses.

Send `POST http://<dedicated Jobs IPv4>:8310/v1/snapshot` using Header Auth stored
as an n8n credential, `Authorization: Bearer <digest-only token>` and
`Content-Type: application/json`. No credentials in workflow expressions or
examples. Example body (replace timestamps with that run's provider values):
```json
{"checkedAt":"2026-12-21T02:00:00Z","jobs":[{"title":"AI Engineer","company":"Fictional Co.","sourceLink":"https://himalayas.app/companies/fixture/jobs/ai-engineer","locationRestrictions":["India"],"employment":"Full time","sourceUpdatedAt":"2026-12-20T14:00:00Z","listedUntil":"2026-12-25T00:00:00Z","listedSalary":null}]}
```
All job keys shown above are required. Missing dates or salary are JSON `null`.
A salary object, if present, has `currency` (three uppercase letters), `period`
(`annual`, `monthly`, `weekly`, `hourly`, or `null`), and whole-number `min` and
`max` (either may be missing as `null`). Map only verified values; if no valid
amount or currency, set `listedSalary: null`. Never translate an unknown period
into annual pay or infer a date. Only canonical Himalayas listing links are accepted.
External employer URLs aren't accepted here. The existing fit/tailor screens
revalidate each specific listing and can show its provider-declared employer link.

Responses: `204` saved or same-run retry, `400` invalid data, `403` credential
missing/wrong, `409` obsolete/conflicting snapshot, `503` local storage failure.
Expired jobs aren't shown. No digest older than 48 hours is displayed. Retaining
the last successful snapshot does not make it a live source.

## Operator configuration (not applied)
- Create a dedicated internal Docker network `jobs-digest-private` solely for the
  feed and n8n. Reserve a conflict-free private static IPv4 for the feed. Port
  8310 binds only to that interface: do not publish it, route it via Caddy/OAuth,
  or connect shared/untrusted workloads. A private network alone is not a
  replacement for the token. If hosts are separate, require approved TLS or an
  encrypted private tunnel before sending the credential.
- Provision a private writable directory (owner UID 65532, mode 0700) plus a
  read-only service token file (32+ random URL-safe characters, readable only
  by the intended UID). Mount only these two paths using the overlay example,
  adapting the existing feed service names if required. Leave existing matcher
  state, worker volumes, ingress, and OAuth settings alone.
- Add the HTTP Request node in the existing workflow and set the dedicated
  credential; leave Slack delivery alone. Verify a dry run with fictional records
  in disposable environments, then deploy only with approval. After release,
  confirm authorized Jobs navigation at `/jobs?view=digest`; signed-out users
  must still receive no data, exactly as with Jobs.

Himalayas `pubDate` / digest `sourceUpdatedAt` is the source's last-updated timestamp, not the employer's original posting date ([provider data dictionary](https://himalayas.app/docs/data-dictionary)). The UI labels it Source updated; missing or contradictory dates are not presented as posting dates.
