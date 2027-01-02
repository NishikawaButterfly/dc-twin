// The language files of the page, compared with the English one: node --test "tests/web/*.test.js"
//
// web/locales/en.json is the source. Each other language has a file with the same entries.
// An entry for a count is written once for each plural form of the language, as "key#form",
// and has exactly the forms that Intl.PluralRules names for that language.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { SAME_AS_ENGLISH } from "./same-as-english.js";

const LOCALES = new URL("../../web/locales/", import.meta.url);
const CODES = ["en", "es", "zh-Hans", "ar", "de", "hi", "th", "pl", "fr", "ru", "ja"];
const FORMS = ["zero", "one", "two", "few", "many", "other"];
const KEY = /^[a-z][a-z0-9_]*(\.[A-Za-z0-9_-]+)+(#[a-z]+)?$/;
const PLACEHOLDER = /\{([A-Za-z][A-Za-z0-9]*)\}/g;
// The forms in which a language can write the number as a word, and so leave {count} out.
const COUNT_AS_WORD = ["zero", "one", "two"];
// The abbreviation UPS written as a word. An ID such as ups-a does not match.
const UPS_AS_A_WORD = /\bUps\b/;

function read(code) {
  return JSON.parse(readFileSync(new URL(`${code}.json`, LOCALES), "utf8"));
}

function placeholders(value) {
  return [...new Set([...value.matchAll(PLACEHOLDER)].map((match) => match[1]))].sort();
}

function baseOf(key) {
  return key.split("#")[0];
}

function formOf(key) {
  return key.includes("#") ? key.split("#")[1] : null;
}

function plainKeys(messages) {
  return Object.keys(messages).filter((key) => formOf(key) === null).sort();
}

function pluralBases(messages) {
  return [...new Set(Object.keys(messages).filter((key) => formOf(key) !== null).map(baseOf))].sort();
}

function formsOf(messages, base) {
  return Object.keys(messages)
    .filter((key) => formOf(key) !== null && baseOf(key) === base)
    .map(formOf)
    .sort();
}

for (const code of CODES) {
  test(`${code}: the file is a flat list of sentences, none of them empty`, () => {
    const messages = read(code);
    assert.equal(Object.prototype.toString.call(messages), "[object Object]");
    for (const [key, value] of Object.entries(messages)) {
      assert.match(key, KEY, key);
      assert.equal(typeof value, "string", key);
      assert.notEqual(value.trim(), "", `${key} is empty`);
      assert.equal(value, value.trim(), `${key} has a space at an end`);
    }
  });

  test(`${code}: a sentence is text, without markup and without a broken placeholder`, () => {
    for (const [key, value] of Object.entries(read(code))) {
      assert.doesNotMatch(value, /<\/?[A-Za-z]|&[a-z]+;|&#/, key);
      assert.equal(value.replace(PLACEHOLDER, "").search(/[{}]/), -1, `${key} has a stray brace`);
    }
  });

  test(`${code}: the entries are the English ones`, () => {
    const english = read("en");
    const messages = read(code);
    assert.deepEqual(plainKeys(messages), plainKeys(english));
    assert.deepEqual(pluralBases(messages), pluralBases(english));
  });

  test(`${code}: an entry for a count has the plural forms of the language`, () => {
    const messages = read(code);
    const expected = new Intl.PluralRules(code).resolvedOptions().pluralCategories.slice().sort();
    for (const form of expected) {
      assert.ok(FORMS.includes(form), form);
    }
    for (const base of pluralBases(messages)) {
      assert.deepEqual(formsOf(messages, base), expected, base);
    }
  });

  test(`${code}: the placeholders are the English ones`, () => {
    const english = read("en");
    const messages = read(code);
    for (const key of plainKeys(english)) {
      assert.deepEqual(placeholders(messages[key] ?? ""), placeholders(english[key]), key);
    }
    for (const base of pluralBases(english)) {
      const expected = placeholders(english[`${base}#other`]);
      for (const form of formsOf(messages, base)) {
        const given = placeholders(messages[`${base}#${form}`]);
        const wanted = COUNT_AS_WORD.includes(form)
          ? expected.filter((name) => name !== "count" || given.includes("count"))
          : expected;
        assert.deepEqual(given, wanted, `${base}#${form}`);
      }
    }
  });

  if (code === "en") {
    continue;
  }

  test(`${code}: no sentence is left in English, except the listed ones`, () => {
    const english = read("en");
    const messages = read(code);
    const listed = new Set([...SAME_AS_ENGLISH.all, ...SAME_AS_ENGLISH[code]]);
    const left = Object.keys(messages).filter((key) => {
      const source = english[key] ?? english[`${baseOf(key)}#other`];
      return messages[key] === source && !listed.has(key) && !listed.has(baseOf(key));
    });
    assert.deepEqual(left, []);
  });

  test(`${code}: the list of entries that may read as in English names entries of the file`, () => {
    const english = read("en");
    for (const key of [...SAME_AS_ENGLISH.all, ...SAME_AS_ENGLISH[code]]) {
      assert.ok(
        Object.keys(english).some((name) => name === key || baseOf(name) === key),
        key,
      );
    }
  });
}

// A whole number of millions takes the form "many" in Spanish and in French. A sentence that
// writes the count in digits reads there as it does for any other number.
for (const code of ["es", "fr"]) {
  test(`${code}: a sentence for a whole number of millions reads as the one for other numbers`, () => {
    const messages = read(code);
    const bases = pluralBases(messages);
    assert.ok(bases.length > 0);
    for (const base of bases) {
      assert.equal(messages[`${base}#many`], messages[`${base}#other`], base);
    }
  });
}

test("en: no sentence writes the abbreviation UPS as a word", () => {
  for (const right of ["UPS depleted", "The battery of ups-a is empty", "Upstream"]) {
    assert.doesNotMatch(right, UPS_AS_A_WORD);
  }
  const wrong = Object.entries(read("en"))
    .filter(([, value]) => UPS_AS_A_WORD.test(value))
    .map(([key]) => key);
  assert.deepEqual(wrong, []);
});

test("the English text of a code is the code in words, with UPS in capitals", () => {
  const english = read("en");
  const names = { two_n: "2N", n_plus_one: "N+1", n: "N" };
  const codes = Object.keys(english).filter((key) => key.startsWith("code."));
  assert.ok(codes.length > 0);
  for (const key of codes) {
    const code = key.slice("code.".length);
    const spaced = code.replace(/[_-]+/g, " ");
    const words = names[code] ?? `${spaced.charAt(0).toUpperCase()}${spaced.slice(1)}`;
    assert.equal(english[key], words.replace(UPS_AS_A_WORD, "UPS"), key);
  }
});

test("the list of entries that may read as in English has the eleven languages", () => {
  assert.deepEqual(Object.keys(SAME_AS_ENGLISH).sort(), ["all", ...CODES.filter((c) => c !== "en")].sort());
});
