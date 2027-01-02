// The language logic of the page, run by Node without a document: node --test "tests/web/*.test.js"
import assert from "node:assert/strict";
import test from "node:test";

// The module is loaded inside each test, so a test fails on its own when the module is missing.
const load = () => import("../../web/i18n.js");

const CODES = ["en", "es", "zh-Hans", "ar", "de", "hi", "th", "pl", "fr", "ru", "ja"];

function memoryStorage(initial = {}) {
  const values = new Map(Object.entries(initial));
  return {
    getItem: (key) => (values.has(key) ? values.get(key) : null),
    setItem: (key, value) => values.set(key, String(value)),
  };
}

test("the selector lists the eleven languages in order, each under its own name", async () => {
  const { LANGUAGES, FALLBACK_LANGUAGE, STORAGE_KEY } = await load();
  assert.deepEqual(
    LANGUAGES.map((language) => [language.code, language.name, language.dir]),
    [
      ["en", "English", "ltr"],
      ["es", "Español", "ltr"],
      ["zh-Hans", "简体中文", "ltr"],
      ["ar", "العربية", "rtl"],
      ["de", "Deutsch", "ltr"],
      ["hi", "हिन्दी", "ltr"],
      ["th", "ไทย", "ltr"],
      ["pl", "Polski", "ltr"],
      ["fr", "Fran\u00e7ais", "ltr"],
      ["ru", "\u0420\u0443\u0441\u0441\u043a\u0438\u0439", "ltr"],
      ["ja", "\u65e5\u672c\u8a9e", "ltr"],
    ],
  );
  // The tests below go through CODES, so a code left out of it would be tested by none of them.
  assert.deepEqual(
    LANGUAGES.map((language) => language.code),
    CODES,
  );
  assert.equal(FALLBACK_LANGUAGE, "en");
  assert.equal(STORAGE_KEY, "dc-twin.lang");
});

test("a tag of a browser gives the language of the page that fits it", async () => {
  const { matchLanguage } = await load();
  const cases = {
    en: "en",
    "en-GB": "en",
    "es-MX": "es",
    ES: "es",
    "de-AT": "de",
    "ar-EG": "ar",
    "hi-IN": "hi",
    "th-TH": "th",
    pl: "pl",
    "pl-PL": "pl",
    pl_PL: "pl",
    fr: "fr",
    "fr-CA": "fr",
    "fr-FR": "fr",
    fr_CA: "fr",
    ru: "ru",
    "ru-RU": "ru",
    ru_RU: "ru",
    ja: "ja",
    "ja-JP": "ja",
    ja_JP: "ja",
    "zh-Hans": "zh-Hans",
    "zh-hans-cn": "zh-Hans",
    " de ": "de",
  };
  for (const [tag, expected] of Object.entries(cases)) {
    assert.equal(matchLanguage(tag), expected, tag);
  }
});

test("any Chinese gives the simplified script", async () => {
  const { matchLanguage } = await load();
  for (const tag of ["zh", "zh-CN", "zh-TW", "zh-Hant-HK", "zh_CN", "ZH-sg"]) {
    assert.equal(matchLanguage(tag), "zh-Hans", tag);
  }
});

test("a tag that fits no language of the page gives none", async () => {
  const { matchLanguage } = await load();
  for (const tag of ["it", "pt-BR", "", "  ", "x", "english", null, undefined, 42, {}]) {
    assert.equal(matchLanguage(tag), null, String(tag));
  }
});

test("the address wins over the stored choice, which wins over the browser", async () => {
  const { chooseLanguage } = await load();
  const browser = ["it-IT", "th-TH", "de"];
  assert.equal(chooseLanguage({ search: "?lang=ar", stored: "es", preferred: browser }), "ar");
  assert.equal(chooseLanguage({ search: "?x=1&lang=zh-TW", stored: "es" }), "zh-Hans");
  assert.equal(chooseLanguage({ search: "", stored: "es", preferred: browser }), "es");
  assert.equal(chooseLanguage({ search: "?lang=it", stored: "es", preferred: browser }), "es");
  assert.equal(chooseLanguage({ search: "?lang=", stored: "xx", preferred: browser }), "th");
  assert.equal(chooseLanguage({ search: "", stored: null, preferred: ["hi"] }), "hi");
  assert.equal(chooseLanguage({ search: "", stored: null, preferred: ["pl-PL", "en"] }), "pl");
  assert.equal(chooseLanguage({ search: "?lang=pl", stored: "de", preferred: browser }), "pl");
  assert.equal(chooseLanguage({ search: "", stored: null, preferred: ["fr-CA", "en"] }), "fr");
  assert.equal(chooseLanguage({ search: "", stored: null, preferred: ["ru-RU", "en"] }), "ru");
  assert.equal(chooseLanguage({ search: "", stored: null, preferred: ["ja-JP", "en"] }), "ja");
  assert.equal(chooseLanguage({ search: "?lang=fr", stored: "de", preferred: browser }), "fr");
  assert.equal(chooseLanguage({ search: "?lang=ru", stored: "de", preferred: browser }), "ru");
  assert.equal(chooseLanguage({ search: "?lang=ja", stored: "de", preferred: browser }), "ja");
});

test("English is the language when nothing else fits", async () => {
  const { chooseLanguage } = await load();
  assert.equal(chooseLanguage(), "en");
  assert.equal(chooseLanguage({ search: "?lang=it", stored: "pt", preferred: ["ko", "it"] }), "en");
  assert.equal(chooseLanguage({ search: "", stored: null, preferred: undefined }), "en");
});

test("a stored choice is read and written under the key of the product", async () => {
  const { readStoredLanguage, storeLanguage, STORAGE_KEY } = await load();
  const storage = memoryStorage();
  assert.equal(readStoredLanguage(() => storage), null);
  assert.equal(storeLanguage(() => storage, "ar"), true);
  assert.equal(storage.getItem(STORAGE_KEY), "ar");
  assert.equal(readStoredLanguage(() => storage), "ar");
  assert.equal(readStoredLanguage(() => memoryStorage({ [STORAGE_KEY]: "klingon" })), null);
});

test("a storage that fails is tolerated", async () => {
  const { readStoredLanguage, storeLanguage, chooseLanguage } = await load();
  const refused = () => {
    throw new Error("The storage is refused.");
  };
  const broken = () => ({ getItem: refused, setItem: refused });
  assert.equal(readStoredLanguage(refused), null);
  assert.equal(readStoredLanguage(broken), null);
  assert.equal(storeLanguage(refused, "de"), false);
  assert.equal(storeLanguage(broken, "de"), false);
  assert.equal(chooseLanguage({ stored: readStoredLanguage(refused), preferred: ["de"] }), "de");
});

test("a placeholder takes its value, and one without a value stays", async () => {
  const { fill, placeholdersOf, piecesOf } = await load();
  assert.equal(fill("Step {index} of {total}.", { index: 2, total: 5 }), "Step 2 of 5.");
  assert.equal(fill("{a} and {a}", { a: "x" }), "x and x");
  assert.equal(fill("{a} {b}", { a: "x" }), "x {b}");
  assert.equal(fill("{a}", { a: "{b}", b: "no" }), "{b}");
  assert.equal(fill("No placeholder"), "No placeholder");
  assert.deepEqual(placeholdersOf("{b} then {a} then {b}"), ["a", "b"]);
  assert.deepEqual(placeholdersOf("none"), []);
  assert.deepEqual(piecesOf("when {a} or {b}."), [
    { text: "when " },
    { name: "a" },
    { text: " or " },
    { name: "b" },
    { text: "." },
  ]);
  assert.deepEqual(piecesOf("{a}"), [{ name: "a" }]);
});

test("a sentence falls back to English, and then to its key", async () => {
  const { createTranslator } = await load();
  const english = { "a.title": "Title", "a.text": "Text {n}", "a.only": "Only English" };
  const spanish = { "a.title": "Título", "a.text": "" };
  const translator = createTranslator("es", spanish, english);
  assert.equal(translator.code, "es");
  assert.equal(translator.t("a.title"), "Título");
  assert.equal(translator.t("a.only"), "Only English");
  assert.equal(translator.t("a.text", { n: 3 }), "Text 3");
  assert.equal(translator.t("a.missing"), "a.missing");
  assert.equal(translator.has("a.only"), true);
  assert.equal(translator.has("a.missing"), false);
  assert.equal(translator.has("constructor"), false);
});

test("a language that the page does not have is English", async () => {
  const { createTranslator, directionOf, numberLocale } = await load();
  const translator = createTranslator("it", {}, { "a.title": "Title" });
  assert.equal(translator.code, "en");
  assert.equal(translator.dir, "ltr");
  assert.equal(translator.t("a.title"), "Title");
  assert.equal(directionOf("it"), "ltr");
  assert.equal(numberLocale("it"), "en-US-u-nu-latn");
});

test("only Arabic is written from right to left", async () => {
  const { createTranslator, directionOf } = await load();
  for (const code of CODES) {
    const expected = code === "ar" ? "rtl" : "ltr";
    assert.equal(directionOf(code), expected, code);
    assert.equal(createTranslator(code, {}, {}).dir, expected, code);
  }
});

test("a count takes the plural form of the language", async () => {
  const { createTranslator } = await load();
  const english = { "n.records#one": "{count} record", "n.records#other": "{count} records" };
  const en = createTranslator("en", english, english);
  assert.equal(en.plural("n.records", 1), "1 record");
  assert.equal(en.plural("n.records", 0), "0 records");
  assert.equal(en.plural("n.records", 2), "2 records");
  // The count is grouped as the other numbers of the language are.
  assert.equal(en.plural("n.records", 1200), "1,200 records");
  const german = createTranslator("de", { "n.records#other": "{count} Eintr\u00e4ge" }, english);
  assert.equal(german.plural("n.records", 1200), "1.200 Eintr\u00e4ge");
  const hindi = createTranslator("hi", { "n.records#other": "{count}" }, english);
  assert.equal(hindi.plural("n.records", 1250000), "12,50,000");

  const arabic = Object.fromEntries(
    ["zero", "one", "two", "few", "many", "other"].map((form) => [`n.records#${form}`, form]),
  );
  const ar = createTranslator("ar", arabic, english);
  const forms = { 0: "zero", 1: "one", 2: "two", 3: "few", 10: "few", 11: "many", 99: "many", 100: "other" };
  for (const [count, form] of Object.entries(forms)) {
    assert.equal(ar.plural("n.records", Number(count)), form, count);
  }

  const chinese = createTranslator("zh-Hans", { "n.records#other": "{count} 条记录" }, english);
  assert.equal(chinese.plural("n.records", 1), "1 条记录");
});

test("a count in Polish takes one of its four plural forms", async () => {
  const { createTranslator, pluralCategoriesOf } = await load();
  assert.deepEqual(pluralCategoriesOf("pl").slice().sort(), ["few", "many", "one", "other"]);
  const english = { "n.records#one": "one in English", "n.records#other": "other in English" };
  const polish = Object.fromEntries(
    ["one", "few", "many", "other"].map((form) => [`n.records#${form}`, form]),
  );
  const pl = createTranslator("pl", polish, english);
  assert.equal(pl.code, "pl");
  const forms = [
    [0, "many"],
    [1, "one"],
    [2, "few"],
    [5, "many"],
    [12, "many"],
    [22, "few"],
    [25, "many"],
    [1.5, "other"],
  ];
  for (const [count, form] of forms) {
    assert.equal(pl.plural("n.records", count), form, String(count));
  }
});

// The form that a language takes for each count, with the name of the form as its sentence.
async function formsTaken(code, forms, counts) {
  const { createTranslator, pluralCategoriesOf } = await load();
  assert.deepEqual(pluralCategoriesOf(code).slice().sort(), forms.slice().sort());
  const english = { "n.records#one": "one in English", "n.records#other": "other in English" };
  const sentences = Object.fromEntries(forms.map((form) => [`n.records#${form}`, form]));
  const translator = createTranslator(code, sentences, english);
  assert.equal(translator.code, code);
  return counts.map((count) => [count, translator.plural("n.records", count)]);
}

test("a count in French takes one of its three plural forms", async () => {
  // Zero and a number below two take "one", and a whole number of millions takes "many".
  const forms = [
    [0, "one"],
    [1, "one"],
    [1.5, "one"],
    [2, "other"],
    [5, "other"],
    [21, "other"],
    [1000000, "many"],
  ];
  const taken = await formsTaken("fr", ["one", "many", "other"], forms.map(([count]) => count));
  assert.deepEqual(taken, forms);
});

test("a count in Russian takes one of its four plural forms", async () => {
  // A fraction takes "other".
  const forms = [
    [0, "many"],
    [1, "one"],
    [2, "few"],
    [5, "many"],
    [11, "many"],
    [21, "one"],
    [22, "few"],
    [25, "many"],
    [1.5, "other"],
  ];
  const taken = await formsTaken("ru", ["one", "few", "many", "other"], forms.map(([count]) => count));
  assert.deepEqual(taken, forms);
});

test("a count in Japanese takes the one form that the language has", async () => {
  const counts = [0, 1, 2, 5, 21, 1.5];
  const taken = await formsTaken("ja", ["other"], counts);
  assert.deepEqual(taken, counts.map((count) => [count, "other"]));
});

test("a missing plural form falls back to other, and then to English", async () => {
  const { createTranslator } = await load();
  const english = { "n.records#one": "{count} record", "n.records#other": "{count} records" };
  const partial = createTranslator("ar", { "n.records#other": "أخرى {count}" }, english);
  assert.equal(partial.plural("n.records", 2), "أخرى \u20682\u2069");
  const empty = createTranslator("ar", {}, english);
  assert.equal(empty.plural("n.records", 1), "\u20681\u2069 record");
  assert.equal(empty.plural("n.records", 2), "\u20682\u2069 records");
  assert.equal(empty.plural("n.missing", 2), "n.missing");
});

test("a value in a sentence that reads from right to left keeps its own direction", async () => {
  const { createTranslator, fill, isolated } = await load();
  const english = { done: "{scenario} produced {count} segments.", "n#other": "{count} of {name}" };
  // English is written as before, byte for byte.
  const en = createTranslator("en", english, english);
  assert.equal(en.t("done", { scenario: "Path B", count: 600 }), "Path B produced 600 segments.");
  assert.equal(fill("{a} and {b}", { a: "x", b: 2 }), "x and 2");
  // A value with a letter of a right-to-left script is isolated in every language.
  assert.equal(en.t("done", { scenario: "\u0645\u0633\u0627\u0631 B", count: 600 }),
    "\u2068\u0645\u0633\u0627\u0631 B\u2069 produced 600 segments.");
  assert.equal(isolated("\u05d0"), "\u2068\u05d0\u2069");
  assert.equal(isolated("B"), "B");
  assert.equal(isolated("", true), "");
  // In Arabic every value is isolated, a number and a Latin name too.
  const ar = createTranslator("ar", { done: "\u00ab{scenario}\u00bb {count}", "n#other": "{count} {name}" }, english);
  assert.equal(ar.t("done", { scenario: "Path B", count: 600 }), "\u00ab\u2068Path B\u2069\u00bb \u2068600\u2069");
  assert.equal(ar.plural("n", 1200, { name: "B" }), "\u20681,200\u2069 \u2068B\u2069");
  // A placeholder without a value stays as it is written, without marks.
  assert.equal(ar.t("done", { count: 1 }), "\u00ab{scenario}\u00bb \u20681\u2069");
});

test("each language has plural forms that the browser knows", async () => {
  const { pluralCategoriesOf, PLURAL_CATEGORIES } = await load();
  for (const code of CODES) {
    const categories = pluralCategoriesOf(code);
    assert.ok(categories.includes("other"), code);
    for (const category of categories) {
      assert.ok(PLURAL_CATEGORIES.includes(category), `${code} ${category}`);
    }
  }
  assert.equal(pluralCategoriesOf("ar").length, 6);
});

test("numbers have Latin digits in every language", async () => {
  const { createTranslator, numberLocale } = await load();
  for (const code of CODES) {
    assert.match(numberLocale(code), /-u-nu-latn$/, code);
    const written = createTranslator(code, {}, {}).number(1234567.891, { maximumFractionDigits: 2 });
    assert.match(written, /^[0-9][0-9.,\u00a0\u202f' ]*[0-9]$/, `${code} ${written}`);
    assert.equal(written.replace(/[^0-9]/g, ""), "123456789", `${code} ${written}`);
  }
  // Without the extension these regions write other digits, so the extension is what holds.
  for (const region of ["ar-EG", "hi-IN-u-nu-deva", "th-TH-u-nu-thai"]) {
    assert.doesNotMatch(new Intl.NumberFormat(region).format(123), /[0-9]/, region);
  }
});

test("a percentage is written as the language writes it, with Latin digits", async () => {
  const { createTranslator } = await load();
  const options = { style: "percent", maximumFractionDigits: 2 };
  const written = (code, value) => createTranslator(code, {}, {}).number(value, options);
  assert.equal(written("en", 0.9467), "94.67%");
  assert.equal(written("en", 1), "100%");
  assert.equal(written("de", 0.9467), "94,67\u00a0%");
  assert.equal(written("es", 0.9467), "94,67\u00a0%");
  assert.equal(written("es", 1), "100\u00a0%");
  assert.match(written("ar", 0.9467), /^94\.67[\u200e\u200f\u061c]?%[\u200e\u200f\u061c]?$/);
  assert.equal(written("ja", 0.9467), "94.67%");
  assert.equal(written("ja", 1), "100%");
});

test("a letter of a right-to-left script outside the basic plane isolates its value", async () => {
  const { createTranslator } = await load();
  const translator = createTranslator("en", { "a.name": "Name {name}." }, {});
  assert.equal(translator.t("a.name", { name: "B" }), "Name B.");
  assert.equal(translator.t("a.name", { name: "\u{10900}" }), "Name \u2068\u{10900}\u2069.");
  assert.equal(translator.t("a.name", { name: "\u{1E900}" }), "Name \u2068\u{1E900}\u2069.");
});

test("the separators of a number follow the language", async () => {
  const { createTranslator } = await load();
  const options = { maximumFractionDigits: 2, minimumFractionDigits: 0 };
  const written = (code) => createTranslator(code, {}, {}).number(1234567.891, options);
  assert.equal(written("en"), "1,234,567.89");
  assert.equal(written("de"), "1.234.567,89");
  assert.equal(written("es"), "1.234.567,89");
  assert.equal(written("hi"), "12,34,567.89");
  assert.equal(written("ar"), "1,234,567.89");
  assert.equal(written("th"), "1,234,567.89");
  assert.equal(written("zh-Hans"), "1,234,567.89");
  assert.equal(written("ja"), "1,234,567.89");
});

test("a number and a percentage in Polish follow the standard data of the language", async () => {
  const { createTranslator, numberLocale } = await load();
  assert.equal(numberLocale("pl"), "pl-u-nu-latn");
  // The separators come from the data of the language, so that no space is typed here.
  const parts = new Intl.NumberFormat("pl-u-nu-latn").formatToParts(1234567.891);
  const group = parts.find((part) => part.type === "group").value;
  const decimal = parts.find((part) => part.type === "decimal").value;
  assert.equal(decimal, ",");
  assert.match(group, /^[\u00a0\u202f]$/);
  const polish = createTranslator("pl", {}, {});
  const options = { maximumFractionDigits: 2 };
  assert.equal(polish.number(1234567.891, options), `1${group}234${group}567${decimal}89`);
  // Polish does not group a number of four digits.
  assert.equal(polish.number(1234.5, options), `1234${decimal}5`);
  assert.equal(polish.number(12345.6, options), `12${group}345${decimal}6`);
  const percent = { style: "percent", maximumFractionDigits: 2 };
  assert.equal(polish.number(0.9467, percent), `94${decimal}67%`);
  assert.equal(polish.number(1, percent), "100%");
  // A count in a sentence is grouped in the same way.
  const counted = createTranslator("pl", { "n.records#many": "{count} wpis\u00f3w" }, {});
  assert.equal(counted.plural("n.records", 1234567), `1${group}234${group}567 wpis\u00f3w`);
});

// The separators of a language as its standard data gives them, so that no space is typed here:
// the one between the groups, the decimal one, and what stands before the sign of a percentage.
function separatorsOf(code) {
  const part = (parts, type) => parts.find((found) => found.type === type)?.value;
  const number = new Intl.NumberFormat(`${code}-u-nu-latn`).formatToParts(1234567.891);
  const share = new Intl.NumberFormat(`${code}-u-nu-latn`, { style: "percent" }).formatToParts(0.5);
  return {
    group: part(number, "group"),
    decimal: part(number, "decimal"),
    beforeSign: part(share, "literal"),
  };
}

test("a number and a percentage in French follow the standard data of the language", async () => {
  const { createTranslator, numberLocale } = await load();
  assert.equal(numberLocale("fr"), "fr-u-nu-latn");
  const { group, decimal, beforeSign } = separatorsOf("fr");
  assert.equal(decimal, ",");
  // A space that does not break, narrow or not, between the groups and before the sign.
  assert.match(group, /^[\u00a0\u202f]$/);
  assert.match(beforeSign, /^[\u00a0\u202f]$/);
  const french = createTranslator("fr", {}, {});
  const options = { maximumFractionDigits: 2 };
  assert.equal(french.number(1234567.891, options), `1${group}234${group}567${decimal}89`);
  // French groups a number of four digits.
  assert.equal(french.number(1234.5, options), `1${group}234${decimal}5`);
  const percent = { style: "percent", maximumFractionDigits: 2 };
  assert.equal(french.number(0.9467, percent), `94${decimal}67${beforeSign}%`);
  assert.equal(french.number(1, percent), `100${beforeSign}%`);
  // A count in a sentence is grouped in the same way.
  const counted = createTranslator("fr", { "n.records#many": "{count} entr\u00e9es" }, {});
  assert.equal(counted.plural("n.records", 1000000), `1${group}000${group}000 entr\u00e9es`);
});

test("a number and a percentage in Russian follow the standard data of the language", async () => {
  const { createTranslator, numberLocale } = await load();
  assert.equal(numberLocale("ru"), "ru-u-nu-latn");
  const { group, decimal, beforeSign } = separatorsOf("ru");
  assert.equal(decimal, ",");
  assert.match(group, /^[\u00a0\u202f]$/);
  assert.match(beforeSign, /^[\u00a0\u202f]$/);
  const russian = createTranslator("ru", {}, {});
  const options = { maximumFractionDigits: 2 };
  assert.equal(russian.number(1234567.891, options), `1${group}234${group}567${decimal}89`);
  // Russian groups a number of four digits.
  assert.equal(russian.number(1234.5, options), `1${group}234${decimal}5`);
  const percent = { style: "percent", maximumFractionDigits: 2 };
  assert.equal(russian.number(0.9467, percent), `94${decimal}67${beforeSign}%`);
  assert.equal(russian.number(1, percent), `100${beforeSign}%`);
  // A count in a sentence is grouped in the same way.
  const sentence = "{count} \u0437\u0430\u043f\u0438\u0441\u0435\u0439";
  const counted = createTranslator("ru", { "n.records#many": sentence }, {});
  assert.equal(
    counted.plural("n.records", 1234567),
    `1${group}234${group}567 \u0437\u0430\u043f\u0438\u0441\u0435\u0439`,
  );
});

test("a number and a percentage in Japanese are written as in English", async () => {
  const { createTranslator, numberLocale } = await load();
  assert.equal(numberLocale("ja"), "ja-u-nu-latn");
  assert.deepEqual(separatorsOf("ja"), { group: ",", decimal: ".", beforeSign: undefined });
  const japanese = createTranslator("ja", {}, {});
  const options = { maximumFractionDigits: 2 };
  assert.equal(japanese.number(1234567.891, options), "1,234,567.89");
  assert.equal(japanese.number(1234.5, options), "1,234.5");
  const percent = { style: "percent", maximumFractionDigits: 2 };
  assert.equal(japanese.number(0.9467, percent), "94.67%");
  assert.equal(japanese.number(1, percent), "100%");
  // A count in a sentence is grouped in the same way, and no space stands before the counter.
  const counted = createTranslator("ja", { "n.records#other": "{count}\u4ef6" }, {});
  assert.equal(counted.plural("n.records", 1234567), "1,234,567\u4ef6");
});

test("a code without an entry reads as its words", async () => {
  const { humanizeCode } = await load();
  assert.equal(humanizeCode("single_path"), "Single path");
  assert.equal(humanizeCode("generator-start_failure"), "Generator start failure");
  assert.equal(humanizeCode("critical"), "Critical");
});
