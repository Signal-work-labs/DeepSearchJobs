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
