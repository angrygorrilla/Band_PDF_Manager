// The part-naming rules of the server (src/endpoints/part_names.py), for the review screen. Both read the
// same list of instruments, src/endpoints/instruments.json, so they name parts the same way:
//
//   <instrument> [in <key>] [<clef>] [<part number>]      eg. "Horn in E♭ 2", "Euphonium T.C.", "Bass Clarinet"
//
// The instrument is a family ("Clarinet") or a type in a family ("Bass Clarinet"): each is its own instrument
// and gets its own Drive folder. Keys and clefs tell apart parts of one instrument, which share its folder.
import catalog from "./endpoints/instruments.json";

export const KEYS = catalog.keys;
export const TREBLE_CLEF = catalog.clefs.treble;
export const BASS_CLEF = catalog.clefs.bass;
export const DEFAULT_CLEF = catalog.clefs.default;

export const INSTRUMENTS = catalog.families.flatMap((family) => {
  const clefs = !!family.clefs;
  return [
    { name: family.name, key: family.key ?? null, clefs, section: family.section, phrases: family.words },
    ...(family.types ?? []).map((type) => ({
      name: type.name,
      key: type.key ?? null,
      clefs,
      section: type.section ?? family.section,
      phrases: [...(type.words ?? []).flatMap((t) => family.words.map((w) => `${t} ${w}`)), ...(type.aliases ?? [])],
    })),
  ];
});

const escape = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

// words may be split by spaces, a hyphen or a line break; the last word may be singular or plural
function phrasePattern(phrase) {
  const words = phrase.toLowerCase().replace(/-/g, " ").split(/\s+/).filter(Boolean);
  const last = words[words.length - 1];
  const stem = /[^s]s$/.test(last) ? last.slice(0, -1) : last;
  const body = [...words.slice(0, -1).map(escape), `${escape(stem)}(?:e?s)?`].join("[\\s\\-]+");
  return `(?<![a-z])${body}(?![a-z])`;
}

const PATTERNS = INSTRUMENTS.flatMap((instrument) =>
  instrument.phrases.map((phrase) => ({ instrument, pattern: new RegExp(phrasePattern(phrase), "g") })),
);

// the instrument with this name ("bass clarinet" -> Bass Clarinet, "French Horn" -> Horn), or null
export function instrumentNamed(name) {
  const lower = (name ?? "").toLowerCase().split(/\s+/).filter(Boolean).join(" ");
  const exact = INSTRUMENTS.find((i) => i.name.toLowerCase() === lower);
  if (exact) return exact;
  const found = PATTERNS.find(({ pattern }) => new RegExp(`^(?:${pattern.source})$`).test(lower));
  return found ? found.instrument : null;
}

// ---- keys ---------------------------------------------------------------------------------------------------

const ACCIDENTAL = "(?:\\s?-?\\s?(?:flat|sharp)|\\s?(?:b|♭|#|♯))";
const KEY_TEXT = `[a-g]${ACCIDENTAL}?(?![a-z0-9])`;
// just before a name OCR often misreads the flat sign: "B> Trumpet", "B, Tenor", "E> Alto", "D'Piccolo"
const KEY_BEFORE = new RegExp(`(?<![a-z0-9'’])(?<key>[a-g](?:${ACCIDENTAL}(?![a-z0-9])|[>+,'’])?)[ \\t]*$`);

// "E♭" for "Eb", "e flat", "E>"; null if it is not a known key. A bare letter is the natural key, unless it is
// the letter of `usual`, the instrument's usual key: OCR often loses the flat ("B Cornet" is a B♭ cornet)
export function keyFromText(text, usual = null) {
  const t = text.trim().toLowerCase();
  if (!t || !"abcdefg".includes(t[0])) return null;
  const letter = t[0].toUpperCase();
  const rest = t.slice(1).replace(/^[\s-]+|[\s-]+$/g, "");
  let key;
  if (["b", "♭", "flat", ">", "+", ",", "'", "’"].includes(rest)) key = `${letter}♭`;
  else if (["#", "♯", "sharp"].includes(rest)) key = `${letter}♯`;
  else if (rest === "") key = usual && usual[0] === letter ? usual : letter;
  else return null;
  return KEYS.includes(key) ? key : null;
}

// ---- part numbers and clefs -----------------------------------------------------------------------------------

// after the name and any key: "Trumpet in Bb 2", "Horn2", "Trombone II", "Horn in F 3 & 4"; in
// "Trumpet 1 - 2" the 2 after the dash is a page number; "optional" or "opt." may come before the number
const AFTER = new RegExp(
  `^[ \\t]*(?:[(\\[]?[ \\t]*in[ \\t]+(?<key>${KEY_TEXT})[ \\t]*[)\\]]?[ \\t]*)?` +
    "(?:[(\\[]?[ \\t]*(?:[tb]\\.[ \\t]?c\\b\\.?|tc|bc|treble(?:[ \\t]+clef)?|bass[ \\t]+clef)[ \\t]*[)\\]]?[ \\t]*)?" +
    "(?:[(\\[]?[ \\t]*opt(?:ional)?\\.?[ \\t]*[)\\]]?[ \\t]*)?" +
    "(?:(?<a>\\d{1,2}|iv|i{1,3})\\b(?:[ \\t]*(?:&|and)[ \\t]*(?<b>\\d{1,2})\\b)?)?",
);
const ROMAN = { i: "1", ii: "2", iii: "3", iv: "4" };
const ORD = "(?:[1-4il]\\s?(?:st|nd|rd|th|d)\\.?|first|second|third|fourth)";
// before the name: "1st Bb Clarinet", "3d Trombone", "Solo Clarinet", "Solo or 1st Clarinet", "1st & 2d Trombones"
const BEFORE = new RegExp(
  `(?<![a-z0-9])(?:(?<solo>solo(?:\\s+or\\s*1\\w*)?)|(?<a>${ORD})(?:\\s*(?:&|and|/)\\s*(?<b>${ORD}))?)` +
    `\\s+(?:(?<key>[a-g](?:${ACCIDENTAL}(?![a-z0-9])|[>+,'’])?)[ \\t]*)?$`,
);
const ORDINAL_WORDS = { first: "1", second: "2", third: "3", fourth: "4" };
// 0 is not a part number. A 9 after the name is the bass clef ("Trombone 9:"), unless the score already
// has 8 numbered parts of that instrument before it
const BASS_CLEF_DIGIT = "9";
export const PARTS_BEFORE_A_NINTH = 8;

const TREBLE = /(?<![a-z])(?:t\.\s?c\b\.?|tc|treble(?:\s+clef)?)(?![a-z])/;
const BASS = /(?<![a-z])(?:b\.\s?c\b\.?|bc|bass\s+clef)(?![a-z])/;
const TREBLE_SIGN = /^[ \t.]*&[ \t]*$/; // the treble clef sign read as "&": "BARITONE &"
const CLEF_WORDS = /(?<![a-z])(?:bass|treble)\s+clef(?![a-z])/g;

const ordinal = (text) => {
  const t = text.replace(/[. ]/g, "");
  return ORDINAL_WORDS[t] ?? ("il".includes(t[0]) ? "1" : t[0]);
};
const shared = (first, second) => (second && second !== first ? `${first} & ${second}` : first);

// where each instrument is named in `text` (lower case): when names overlap ("bass clarinet" holds
// "clarinet") only the longest counts
function mentions(text, patterns) {
  const searched = text.replace(CLEF_WORDS, (m) => " ".repeat(m.length));
  const found = patterns.flatMap(({ instrument, pattern }) =>
    [...searched.matchAll(pattern)].map((m) => ({ instrument, start: m.index, end: m.index + m[0].length })));
  return found
    .filter((m) => !found.some((o) => o.start <= m.start && m.end <= o.end && o.end - o.start > m.end - m.start))
    .sort((a, b) => a.start - b.start);
}

function readMention(text, { instrument, start, end }, notNumbers) {
  let key = null;
  let number = null;
  let clef = null;
  const lineStart = text.lastIndexOf("\n", start - 1) + 1;
  const lineEnd = text.indexOf("\n", end) < 0 ? text.length : text.indexOf("\n", end);
  const before = text.slice(0, start).match(BEFORE);
  if (before) {
    const { solo, a, b } = before.groups;
    number = solo ? "Solo" : shared(ordinal(a), b && ordinal(b));
    if (before.groups.key) key = keyFromText(before.groups.key, instrument.key);
  }
  if (key === null) {
    const prefix = text.slice(lineStart, start).match(KEY_BEFORE);
    if (prefix) key = keyFromText(prefix.groups.key, instrument.key);
  }
  const rest = text.slice(end, lineEnd);
  const after = rest.match(AFTER);
  if (after.groups.key) key = keyFromText(after.groups.key, instrument.key);
  if (after.groups.a) {
    const value = ROMAN[after.groups.a] ?? String(Number(after.groups.a)); // "01" -> "1"
    if (value === BASS_CLEF_DIGIT && notNumbers.includes(value)) clef = BASS_CLEF;
    if (number === null && !notNumbers.includes(value)) {
      const second = after.groups.b && String(Number(after.groups.b));
      number = shared(value, notNumbers.includes(second) ? null : second);
    }
  }
  const nextLine = text.slice(lineEnd + 1).split("\n")[0];
  if (TREBLE.test(rest) || (TREBLE_SIGN.test(rest) && !/^\s*or\b/.test(nextLine))) clef = TREBLE_CLEF;
  else if (BASS.test(rest)) clef = BASS_CLEF;
  return { key, clef, number };
}

// what OCR lines say about a part of `instrument`: { key, clef, number }, each null if not given.
// partsBefore: how many numbered parts of this instrument come before (a 9 is a part only after 8 of them)
export function readPart(instrument, lines = [], partsBefore = 0) {
  const notNumbers = partsBefore >= PARTS_BEFORE_A_NINTH ? ["0"] : ["0", BASS_CLEF_DIGIT];
  const text = lines.join("\n").toLowerCase();
  const known = INSTRUMENTS.includes(instrument);
  const patterns = known
    ? PATTERNS
    : [{ instrument, pattern: new RegExp(phrasePattern(instrument.name), "g") }];
  const found = { key: null, clef: null, number: null };
  for (const m of mentions(text, patterns).filter((m) => m.instrument === instrument)) {
    const read = readMention(text, m, notNumbers);
    for (const field of Object.keys(found)) if (found[field] === null) found[field] = read[field];
  }
  if (!instrument.clefs) found.clef = null;
  if (!instrument.key) found.key = null;
  return found;
}

// ---- names --------------------------------------------------------------------------------------------------

// a part name as the app writes it, or as a librarian types it: "Horn in E♭ 2", "Euphonium T.C.",
// "Trombone 1 & 2", "Clarinet Solo", "Eb Clarinet"
const NAME = new RegExp(
  "^(?:(?<lead>[a-g](?:\\s?-?\\s?(?:flat|sharp)|b|♭|#|♯))\\s+)?(?<instrument>.*?\\S)" +
    `(?:\\s+in\\s+(?<key>${KEY_TEXT}))?` +
    "(?:\\s+\\(?(?<clef>[tb]\\.\\s?c\\.?)\\)?)?" +
    "(?:\\s+(?<number>[0-9]{1,2}(?:\\s*&\\s*[0-9]{1,2})?|solo))?$",
  "i",
);

// { instrument, key, clef, number } of a part name. instrument is the name without key, clef and part
// number, so all parts of one instrument share it: it names their Drive folder. Same as the server.
export function parseName(name) {
  const match = name.split(/\s+/).filter(Boolean).join(" ").match(NAME);
  if (!match) return { instrument: name, key: null, clef: null, number: null };
  const { lead, instrument, key, clef, number } = match.groups;
  return {
    instrument,
    key: key || lead ? keyFromText(key || lead) : null,
    clef: clef ? (/^t/i.test(clef) ? TREBLE_CLEF : BASS_CLEF) : null,
    number: number ?? null,
  };
}

// a name for a part from what OCR read on its first page, eg. "Trumpet in Bb 2" -> "Trumpet 2",
// "1st Bb Clarinet" -> "Clarinet 1", "Horn in Eb" -> "Horn in E♭", "Euphonium (T.C.)" -> "Euphonium T.C.".
// `base` is the name of the part it was split from, without its number (eg. "Trumpet", "Horn in F").
// A key is named if it is not the instrument's usual one, or if `base` names one; a clef likewise.
// Returns `base` unchanged if OCR gives nothing new. partsBefore: how many numbered parts of this instrument
// come before the page (a 9 counts as a part number only after 8 of them).
export function guessPartName(base, ocrLines = [], partsBefore = 0) {
  if (!base) return base;
  const parsed = parseName(base);
  const instrument = instrumentNamed(parsed.instrument) ?? { name: parsed.instrument, key: null, clefs: false };
  const read = readPart(instrument, ocrLines ?? [], partsBefore);
  if (!read.key && !read.clef && !read.number) return base;
  const key = read.key ?? parsed.key;
  const clef = read.clef ?? parsed.clef;
  let name = parsed.instrument;
  if (instrument.key && key && (parsed.key || key !== instrument.key)) name += ` in ${key}`;
  if (instrument.clefs && clef && (parsed.clef || clef !== DEFAULT_CLEF)) name += ` ${clef}`;
  return read.number ? `${name} ${read.number}` : name;
}
