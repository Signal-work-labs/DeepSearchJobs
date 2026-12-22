/* Optional n8n Code node, mode: Run Once for All Items. No network access. */
const FLOOR_INR = 3_000_000;
const MAX_ROLES = 24;
const HIMALAYAS = /^https:\/\/himalayas\.app\/companies\/[a-z0-9][a-z0-9-]{0,99}\/jobs\/[a-z0-9][a-z0-9-]{0,159}$/;
const TARGET_ROLE = /\b(ai|llm|ml|genai|machine learning|artificial intelligence|agentic|platform|infrastructure|full[ -]?stack|back[ -]?end)\b/i;
const TECH_ROLE = /\b(engineer|engineering|developer|architect|research scientist)\b/i;
const INDIA = /^(india|in|ind)$/i;
const WORLDWIDE = /^(worldwide|global|anywhere)$/i;
const currencyValid = /^[A-Z]{3}$/;

function httpsLink(value) {
  if (typeof value !== 'string' || value.length > 2048 || /[\s\\]/.test(value)) return false;
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && !url.username && !url.password && !!url.hostname;
  } catch {
    return false;
  }
}

function utc(value) {
  return typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$/.test(value)
    ? Date.parse(value)
    : NaN;
}

function classify(envelope, verification = {}, now = new Date()) {
  const nowMs = now.getTime();
  const evidenceByLink = verification && typeof verification === 'object' ? verification : {};
  const higher = [];
  const unverified = [];
  const belowOrTouchesTarget = [];
  let excluded = 0;
  const dedup = new Set();
  const rows = Array.isArray(envelope?.jobs) ? envelope.jobs.slice(0, MAX_ROLES) : [];
  for (const row of rows) {
    if (!row || typeof row !== 'object' || typeof row.sourceLink !== 'string') { excluded++; continue; }
    const e = Object.hasOwn(evidenceByLink, row.sourceLink) ? evidenceByLink[row.sourceLink] : null;
    // Official board entries may be added by a curator. Nothing is fetched here.
    const fromFeed = HIMALAYAS.test(row.sourceLink);
    const fromVerifiedBoard = e && e.employerListingUrl === row.sourceLink && httpsLink(row.sourceLink);
    if ((!fromFeed && !fromVerifiedBoard) || dedup.has(row.sourceLink)) continue;
    dedup.add(row.sourceLink);
    const tags = Array.isArray(row.locationRestrictions) ? row.locationRestrictions.map(x => typeof x === 'string' ? x.trim() : '') : [];
    const expiry = utc(row.listedUntil);
    const remote = /^(?:Remote; source permits applicants in India|Remote India|India remote)$/i.test(row.workArrangement || '');
    const fullTime = /^full[ -]?time$/i.test(row.employment || '');
    const knownExpiry = row.listedUntil != null;
    if (!remote || !fullTime || !tags.some(x => INDIA.test(x)) || tags.some(x => WORLDWIDE.test(x)) ||
        !TARGET_ROLE.test(row.title || '') || !TECH_ROLE.test(row.title || '') ||
        (knownExpiry && (!Number.isFinite(expiry) || expiry <= nowMs))) {
      excluded++;
      continue;
    }
    const feed = { title: row.title, company: row.company, sourceLink: row.sourceLink };
    const verifiedAt = utc(e?.verifiedAt);
    const statementFresh = Number.isFinite(verifiedAt) && verifiedAt <= nowMs && nowMs - verifiedAt <= 7 * 86_400_000;
    if (!e || !statementFresh || !httpsLink(e.employerListingUrl) || e.hiringIndiaRemote !== true ||
        e.fullTimeEmployee !== true || e.verifiedOpen !== true) {
      unverified.push({...feed, reason: 'India employment and current employer posting not independently verified'});
      continue;
    }
    if (e.employerBasedOutsideIndia === false) { excluded++; continue; }
    if (e.employerBasedOutsideIndia !== true || !httpsLink(e.employerOriginUrl)) {
      unverified.push({...feed, reason: 'Employer origin not verified'});
      continue;
    }
    const pay = e.compensation;
    if (!pay || pay.region !== 'India' || pay.basis !== 'base' || pay.period !== 'annual' ||
        typeof pay.currency !== 'string' || !currencyValid.test(pay.currency) ||
        !Number.isSafeInteger(pay.min) || pay.min <= 0 ||
        (pay.max != null && (!Number.isSafeInteger(pay.max) || pay.max < pay.min))) {
      unverified.push({...feed, reason: 'India annual fixed base floor not stated; exclude equity, bonus and generic global bands'});
      continue;
    }
    const verified = {...feed, employerListingUrl:e.employerListingUrl, verifiedAt:e.verifiedAt,
      annualBaseCurrency:pay.currency, annualBaseMin:pay.min, annualBaseMax:pay.max ?? null};
    if (pay.currency !== 'INR') {
      unverified.push({...verified, reason: 'India-specific base found, but needs a dated INR comparison; no hard-coded exchange rate'});
    } else if (pay.min > FLOOR_INR) {
      higher.push(verified);
    } else {
      belowOrTouchesTarget.push(verified);
    }
  }
  higher.sort((a,b) => b.annualBaseMin - a.annualBaseMin);
  return { floorInr: FLOOR_INR, higher, unverified, belowOrTouchesTarget, excluded };
}

if (typeof $input !== 'undefined') {
  return $input.all().map(({json}) => {
    const {employerVerification, ...digest} = json;
    return {json:{...digest, payWatch:classify(digest, employerVerification)}};
  });
}
if (typeof module !== 'undefined') module.exports = {classify};
