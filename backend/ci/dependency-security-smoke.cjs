// Synthetic package/API smoke: no database, model fetch, filesystem import or production data.
const assert = require("node:assert/strict");
const test = require("node:test");
const fastify = require("fastify");
const AdmZip = require("adm-zip");
const protobuf = require("protobufjs");
const sharp = require("sharp");
const i18nPlugin = require("../dist/src/plugins/i18n.js").default;

test("compiled translation plugin retains fallback, language change and ICU plurals", async () => {
  const api = fastify();
  try {
    api.decorateRequest("cookies");
    api.addHook("onRequest", async request => {
      request.cookies = { lang: request.headers["x-fixture-lang"] || "en" };
    });
    await api.register(i18nPlugin);
    api.get("/fixture", async request => ({
      message: request.t("companies.companiesDeleteSuccess", { count: 2 }),
      missing: request.t("companies.companyNotFound"),
    }));
    const en = await api.inject({ url: "/fixture" });
    assert.equal(en.statusCode, 200);
    assert.deepEqual(en.json(), {
      message: "2 companies deleted successfully.",
      missing: "Company not found.",
    });
    const fr = await api.inject({ url: "/fixture", headers: { "x-fixture-lang": "fr" } });
    assert.equal(fr.statusCode, 200);
    assert.deepEqual(fr.json(), {
      message: "2 sociétés supprimées avec succès.",
      missing: "Entreprise introuvable.",
    });
  } finally {
    await api.close();
  }
});

test("patched archive, protobuf and native image APIs handle synthetic data", async () => {
  const zip = new AdmZip();
  zip.addFile("fixture.txt", Buffer.from("synthetic"));
  assert.equal(new AdmZip(zip.toBuffer()).readAsText("fixture.txt"), "synthetic");
  const Fixture = new protobuf.Type("Fixture").add(new protobuf.Field("value", 1, "string"));
  assert.equal(Fixture.decode(Fixture.encode({ value: "synthetic" }).finish()).value, "synthetic");
  const encoded = await sharp({
    create: { width: 2, height: 3, channels: 3, background: "#336699" },
  }).png().toBuffer();
  const meta = await sharp(encoded).metadata();
  assert.equal(meta.format, "png");
  assert.equal(meta.width, 2);
  assert.equal(meta.height, 3);
});

// The patched static plugin is outside swagger-ui's declared range. Exercise
// the same Fastify 5 registration, documentation route and bundled assets.
test("development Swagger UI serves the spec and local static assets", async () => {
  const api = fastify();
  try {
    await api.register(require("@fastify/swagger"), {
      openapi: { info: { title: "Synthetic API", version: "1.0.0" } },
    });
    await api.register(require("@fastify/swagger-ui"), {
      routePrefix: "/documentation", staticCSP: true,
      uiConfig: { docExpansion: "full", deepLinking: false },
    });
    api.get("/fixture", { schema: { description: "Synthetic route" } }, async () => ({ ok: true }));
    const spec = await api.inject("/documentation/json");
    assert.equal(spec.statusCode, 200);
    assert.equal(spec.json().info.title, "Synthetic API");
    assert.equal(spec.json().paths["/fixture"].get.description, "Synthetic route");
    const page = await api.inject("/documentation/");
    assert.equal(page.statusCode, 200);
    assert.match(page.body, /swagger-ui-bundle\.js/);
    assert.ok(page.headers["content-security-policy"]);
    for (const asset of ["swagger-ui-bundle.js", "swagger-ui.css"]) {
      const result = await api.inject("/documentation/static/" + asset);
      assert.equal(result.statusCode, 200, asset);
      assert.ok(result.rawPayload.length > 1000, asset);
    }
    assert.equal((await api.inject("/documentation/static/missing.js")).statusCode, 404);
  } finally {
    await api.close();
  }
});

test("ExcelJS reads workbook and streaming worksheet through patched ZIP dependency", async () => {
  const ExcelJS = require("exceljs");
  const { Readable } = require("node:stream");
  const workbook = new ExcelJS.Workbook();
  const sheet = workbook.addWorksheet("Companies");
  sheet.addRow(["Name", "Website"]);
  sheet.addRow(["Synthetic Company", { text: "Website", hyperlink: "https://example.invalid" }]);
  const buffer = Buffer.from(await workbook.xlsx.writeBuffer());
  const reloaded = new ExcelJS.Workbook();
  await reloaded.xlsx.load(buffer);
  assert.equal(reloaded.worksheets[0].getCell("A2").value, "Synthetic Company");
  assert.equal(reloaded.worksheets[0].getCell("B2").value.hyperlink, "https://example.invalid");
  const reader = new ExcelJS.stream.xlsx.WorkbookReader(Readable.from([buffer]), {
    sharedStrings: "cache", worksheets: "emit", hyperlinks: "ignore", styles: "ignore",
  });
  const names = [];
  for await (const worksheet of reader) {
    for await (const row of worksheet) names.push(row.getCell(1).value);
  }
  assert.deepEqual(names, ["Name", "Synthetic Company"]);
});

test("compiled company upload route still imports synthetic CSV and XLSX", async () => {
  const ExcelJS = require("exceljs");
  const api = fastify();
  const inserted = [];
  const fakeDb = {
    transaction: async fn => fn({
      select: () => ({ from: () => ({ where: async () => [] }) }),
      insert: () => ({ values: async value => { inserted.push(value); } }),
    }),
  };
  // Substitute only the database adapter to guarantee no actual DB/network access.
  const dbPath = require.resolve("../dist/db/drizzle/drizzle.js");
  const previous = require.cache[dbPath];
  require.cache[dbPath] = { id: dbPath, filename: dbPath, loaded: true, exports: { db: fakeDb } };
  try {
    const { companiesRoutes } = require("../dist/src/routes/companies.js");
    api.decorate("db", fakeDb);
    api.decorateRequest("t");
    api.addHook("onRequest", async request => { request.t = key => key; });
    await api.register(require("@fastify/multipart"), { attachFieldsToBody: false });
    await api.register(companiesRoutes, { prefix: "/companies" });
    const workbook = new ExcelJS.Workbook();
    const sheet = workbook.addWorksheet("Companies");
    sheet.addRow(["Name", "Website", "Emails"]);
    sheet.addRow(["Synthetic XLSX", { text: "Website", hyperlink: "https://example.invalid/xlsx" }, "fixture@example.invalid"]);
    const files = [
      ["companies.csv", Buffer.from("Name,Website,Emails\nSynthetic CSV,https://example.invalid/csv,fixture@example.invalid\n"), "text/csv"],
      ["companies.xlsx", Buffer.from(await workbook.xlsx.writeBuffer()), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"],
    ];
    const boundary = "synthetic-jobs-fixture-boundary";
    for (const [filename, data, type] of files) {
      const payload = Buffer.concat([
        Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="file"; filename="${filename}"\r\nContent-Type: ${type}\r\n\r\n`),
        data, Buffer.from(`\r\n--${boundary}--\r\n`),
      ]);
      const result = await api.inject({
        method: "POST", url: "/companies/",
        headers: { "content-type": "multipart/form-data; boundary=" + boundary }, payload,
      });
      assert.equal(result.statusCode, 200, result.body);
      assert.equal(result.json().importedCount, 1);
    }
    assert.deepEqual(inserted.map(c => ({ name: c.name, website: c.website, emails: c.emails })), [
      { name: "Synthetic CSV", website: "https://example.invalid/csv", emails: ["fixture@example.invalid"] },
      { name: "Synthetic XLSX", website: "https://example.invalid/xlsx", emails: ["fixture@example.invalid"] },
    ]);
  } finally {
    await api.close();
    if (previous) require.cache[dbPath] = previous;
    else delete require.cache[dbPath];
  }
});
