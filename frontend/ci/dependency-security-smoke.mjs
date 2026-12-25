import assert from "node:assert/strict";
import test from "node:test";
import { readFile } from "node:fs/promises";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import i18next from "i18next";
import { I18nextProvider, initReactI18next, useTranslation } from "react-i18next";
import HttpBackend from "i18next-http-backend";

test("React translation bridge renders real locale resources and fallback", async () => {
  const resources = {};
  for (const lng of ["en", "fr", "it", "es", "de", "ar"]) {
    const translation = JSON.parse(await readFile(new URL(`../src/i18n/locales/${lng}.json`, import.meta.url), "utf8"));
    resources[lng] = { translation };
  }
  const instance = i18next.createInstance();
  await instance.use(initReactI18next).init({ resources, fallbackLng: "en", lng: "en", load: "languageOnly", interpolation: { escapeValue: false } });
  function Label() {
    return React.createElement("span", null, useTranslation().t("companies"));
  }
  const render = () => renderToStaticMarkup(React.createElement(I18nextProvider, { i18n: instance }, React.createElement(Label)));
  assert.equal(render(), "<span>Companies</span>");
  await instance.changeLanguage("fr");
  assert.equal(render(), `<span>${resources.fr.translation.companies}</span>`);
  await instance.changeLanguage("unknown");
  assert.equal(render(), "<span>Companies</span>");
  // This declared backend is not wired into the app's bundled JSON resource
  // flow, but its patched version remains importable.
  assert.equal(typeof HttpBackend, "function");
});
