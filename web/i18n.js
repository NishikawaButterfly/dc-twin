// The language logic of the page, without the document: the page and the unit tests load it.

export const FALLBACK_LANGUAGE = "en";
export const STORAGE_KEY = "dc-twin.lang";

// The order of the selector. Each name is written in its own language.
export const LANGUAGES = Object.freeze([
  Object.freeze({ code: "en", name: "English", dir: "ltr" }),
  Object.freeze({ code: "es", name: "Español", dir: "ltr" }),
  Object.freeze({ code: "zh-Hans", name: "简体中文", dir: "ltr" }),
  Object.freeze({ code: "ar", name: "العربية", dir: "rtl" }),
  Object.freeze({ code: "de", name: "Deutsch", dir: "ltr" }),
  Object.freeze({ code: "hi", name: "हिन्दी", dir: "ltr" }),
  Object.freeze({ code: "th", name: "ไทย", dir: "ltr" }),
  Object.freeze({ code: "pl", name: "Polski", dir: "ltr" }),
  Object.freeze({ code: "fr", name: "Français", dir: "ltr" }),
  Object.freeze({ code: "ru", name: "Русский", dir: "ltr" }),
  Object.freeze({ code: "ja", name: "日本語", dir: "ltr" }),
]);

export const PLURAL_CATEGORIES = Object.freeze(["zero", "one", "two", "few", "many", "other"]);

const PLACEHOLDER = /\{([A-Za-z][A-Za-z0-9]*)\}/g;

export function isLanguage(code) {
  return LANGUAGES.some((language) => language.code === code);
}

export function directionOf(code) {
  return LANGUAGES.find((language) => language.code === code)?.dir ?? "ltr";
}

// The language of the page for a tag such as "es-MX", or null. Any Chinese gives zh-Hans.
export function matchLanguage(tag) {
  if (typeof tag !== "string") {
    return null;
  }
  const wanted = tag.trim().replace(/_/g, "-").toLowerCase();
  if (!wanted) {
    return null;
  }
  const exact = LANGUAGES.find((language) => language.code.toLowerCase() === wanted);
  if (exact) {
    return exact.code;
  }
  const primary = wanted.split("-")[0];
  if (primary === "zh") {
    return "zh-Hans";
  }
  return LANGUAGES.find((language) => language.code.toLowerCase() === primary)?.code ?? null;
}

// The address first, then the stored choice, then the languages of the browser, then English.
export function chooseLanguage({ search = "", stored = null, preferred = [] } = {}) {
  let fromAddress = null;
  try {
    fromAddress = new URLSearchParams(search).get("lang");
  } catch {
    fromAddress = null;
  }
  const candidates = [fromAddress, stored, ...(Array.isArray(preferred) ? preferred : [])];
  for (const candidate of candidates) {
    const match = matchLanguage(candidate);
    if (match) {
      return match;
    }
  }
  return FALLBACK_LANGUAGE;
}

// A browser can refuse the storage itself, so both functions take a function that returns it.
export function readStoredLanguage(storageOf) {
  try {
    return matchLanguage(storageOf().getItem(STORAGE_KEY));
  } catch {
    return null;
  }
}

export function storeLanguage(storageOf, code) {
  try {
    storageOf().setItem(STORAGE_KEY, code);
    return true;
  } catch {
    return false;
  }
}

// Latin digits in every language, and the separators of the language.
export function numberLocale(code) {
  const language = isLanguage(code) ? code : FALLBACK_LANGUAGE;
  return `${language === "en" ? "en-US" : language}-u-nu-latn`;
}

export function placeholdersOf(template) {
  const names = new Set();
  for (const match of String(template).matchAll(PLACEHOLDER)) {
    names.add(match[1]);
  }
  return [...names].sort();
}

// A value that stands in a sentence keeps its own direction. Without the two marks, a name that
// ends with a Latin letter and a number after it are drawn as one run in a sentence that reads
// from right to left, and the number moves into the name. A value is isolated when the page
// reads from right to left, or when the value itself has a letter of such a script.
const ISOLATE = "\u2068";
const END_OF_ISOLATE = "\u2069";
const RIGHT_TO_LEFT_LETTER = /[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFC\u{10800}-\u{10FFF}\u{1E800}-\u{1EFFF}]/u;

export function isolated(value, always = false) {
  const text = String(value);
  if (text === "" || !(always || RIGHT_TO_LEFT_LETTER.test(text))) {
    return text;
  }
  return `${ISOLATE}${text}${END_OF_ISOLATE}`;
}

// A placeholder without a value stays as it is written.
export function fill(template, values = {}, { isolate = false } = {}) {
  return String(template).replace(PLACEHOLDER, (whole, name) =>
    Object.hasOwn(values, name) ? isolated(values[name], isolate) : whole,
  );
}

// The text and the placeholders of a template in their order, for a sentence that holds elements.
// Each value has an element of its own there, and the element isolates it: bdi, or dir on a code.
export function piecesOf(template) {
  const pieces = [];
  let end = 0;
  for (const match of String(template).matchAll(PLACEHOLDER)) {
    if (match.index > end) {
      pieces.push({ text: template.slice(end, match.index) });
    }
    pieces.push({ name: match[1] });
    end = match.index + match[0].length;
  }
  if (end < template.length) {
    pieces.push({ text: template.slice(end) });
  }
  return pieces;
}

export function pluralCategoriesOf(code) {
  return new Intl.PluralRules(code).resolvedOptions().pluralCategories;
}

// The English text of a code that has no entry: "single_path" reads "Single path".
export function humanizeCode(code) {
  const spaced = String(code).replace(/[_-]+/g, " ").replace(/\s+/g, " ");
  return `${spaced.charAt(0).toUpperCase()}${spaced.slice(1)}`;
}

function entry(messages, key) {
  if (messages && Object.hasOwn(messages, key)) {
    const value = messages[key];
    if (typeof value === "string" && value !== "") {
      return value;
    }
  }
  return null;
}

// A sentence comes from the language, then from the fallback, then is its own key.
export function createTranslator(code, messages = {}, fallback = {}) {
  const language = isLanguage(code) ? code : FALLBACK_LANGUAGE;
  const rules = new Intl.PluralRules(language);
  const fallbackRules = new Intl.PluralRules(FALLBACK_LANGUAGE);
  const formats = new Map();
  const isolate = directionOf(language) === "rtl";

  function template(key) {
    return entry(messages, key) ?? entry(fallback, key);
  }

  function has(key) {
    return template(key) !== null;
  }

  function t(key, values) {
    const found = template(key);
    return found === null ? key : fill(found, values, { isolate });
  }

  // The form of the sentence for a count, with "other" where the language has no form for it.
  // The count is written as every other number of the page: grouped as the language does.
  function plural(key, count, values = {}) {
    const found =
      entry(messages, `${key}#${rules.select(count)}`) ??
      entry(messages, `${key}#other`) ??
      entry(fallback, `${key}#${fallbackRules.select(count)}`) ??
      entry(fallback, `${key}#other`);
    return found === null ? key : fill(found, { count: number(count), ...values }, { isolate });
  }

  function number(value, options = {}) {
    const name = JSON.stringify(options);
    if (!formats.has(name)) {
      formats.set(name, new Intl.NumberFormat(numberLocale(language), options));
    }
    return formats.get(name).format(value);
  }

  return Object.freeze({ code: language, dir: directionOf(language), has, t, plural, number });
}
