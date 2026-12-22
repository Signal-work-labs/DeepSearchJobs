const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { classify } = require("./higher-pay-watch");
const now = new Date("2026-12-21T06:00:00Z");
const record = (slug, patch = {}) => ({
  title:"AI Platform Engineer", company:"Fixture Co.",
  sourceLink:`https://himalayas.app/companies/fixture/jobs/${slug}`, locationRestrictions:["India"],
  workArrangement:"Remote; source permits applicants in India", employment:"Full time",
  listedUntil:"2026-12-22T00:00:00Z", ...patch
});
const pay = {region:"India",basis:"base",period:"annual",currency:"INR", min:3100000, max:4900000};
const evidence = (patch = {}) => ({
  employerListingUrl:"https://jobs.example.test/confirmed-role", employerOriginUrl:"https://example.test/about",
  hiringIndiaRemote:true, fullTimeEmployee:true, verifiedOpen:true, employerBasedOutsideIndia:true,
  verifiedAt:"2026-12-21T05:00:00Z", compensation:pay, ...patch
});

test("only local annual base floor strictly above target qualifies", () => {
  const good = record("good"), edge = record("edge"), usd = record("fx"), monthly = record("month"), global = record("global");
  const result = classify({jobs:[good,edge,usd,monthly,global]}, {
    [good.sourceLink]:evidence(), [edge.sourceLink]:evidence({compensation:{...pay,min:3000000}}),
    [usd.sourceLink]:evidence({compensation:{...pay,currency:"USD", min:180000}}),
    [monthly.sourceLink]:evidence({compensation:{...pay,period:"monthly"}}),
    [global.sourceLink]:evidence({compensation:{...pay,region:"US"}})
  }, now);
  assert.deepEqual(result.higher.map(x=>x.sourceLink),[good.sourceLink]);
  assert.deepEqual(result.belowOrTouchesTarget.map(x=>x.sourceLink),[edge.sourceLink]);
  assert.equal(result.unverified.length,3);
});

test("feed estimates, stale evidence, contracting, ambiguous location and expired roles", () => {
  const feed = record("only-feed",{listedSalary:pay}), stale = record("stale"), worldwide = record("world",{locationRestrictions:["India","Worldwide"]});
  const us = record("us",{locationRestrictions:["United States"]}), contractor = record("contract",{employment:"Contractor"}), expired = record("expired",{listedUntil:"2026-12-20T23:00:00Z"});
  const result = classify({jobs:[feed,feed,stale,worldwide,us,contractor,expired]}, {[stale.sourceLink]:evidence({verifiedAt:"2026-12-01T05:00:00Z"})},now);
  assert.equal(result.higher.length,0);
  assert.equal(result.unverified.length,2);
  assert.equal(result.excluded,4);
});

test("n8n execution preserves the filtered jobs and returns a separate opt-in view", () => {
  const input = [{json:{status:"ready",checkedAt:"2026-12-21T06:00:00Z",jobs:[record("candidate")]}}];
  const src = fs.readFileSync(__dirname+"/higher-pay-watch.js","utf8");
  const output = vm.runInNewContext(`(function(){${src}\n})()`,{URL,$input:{all:()=>input}});
  assert.equal(output[0].json.jobs, input[0].json.jobs);
  assert.equal(output[0].json.payWatch.floorInr,3000000);
  assert.equal(output[0].json.payWatch.higher.length,0);
});
