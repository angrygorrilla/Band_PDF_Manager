// Plain functions for editing a split on the review screen. No React, so they can be unit-tested.
//
// A split is a list of segments [{ id, name, first, last, skip }] that covers pages 1..pageCount
// exactly once, in order. Every function returns a new list and leaves its input alone.
// Each segment after the first starts at a boundary the librarian can move (a dot in the UI).
// The rules for names match the server's (src/endpoints/splits.py).

export const NAME_MAX = 80;

let nextId = 1;
const newId = () => `seg-${nextId++}`;

// the segments the server proposed, with an id each so React can keep track of them
export function fromProposal(segments) {
  return segments.map((s) => ({ id: newId(), name: s.name, first: s.first, last: s.last, skip: !!s.skip }));
}

// what PUT /jobs/<id>/split expects
export function toRequest(segments) {
  return { segments: segments.map(({ name, first, last, skip }) => ({ name, first, last, skip })) };
}

// tidy a typed name the way the server will: collapse whitespace, drop odd characters, cap the length.
// Accents are kept when they combine with their letter (NFC), and dropped otherwise, as on the server.
export function cleanName(name) {
  if (typeof name !== "string") return "";
  const collapse = (s) => s.split(/\s+/).filter(Boolean).join(" ");
  const kept = collapse(name.normalize("NFC")).replace(/[^\p{L}\p{N} \-()&,.'#]/gu, "");
  return collapse(kept).slice(0, NAME_MAX).trim();
}

// parts whose names match ignoring case become one file
export const nameKey = (name) => cleanName(name).toLowerCase();

export function segmentIndexForPage(segments, page) {
  return segments.findIndex((s) => s.first <= page && page <= s.last);
}

// move the start of segment `index` (index >= 1) to page `first`; the segment above gives or takes pages.
// Both segments keep at least one page, so the move is clamped.
export function moveBoundary(segments, index, first) {
  if (index < 1 || index >= segments.length) return segments;
  const above = segments[index - 1];
  const seg = segments[index];
  const clamped = Math.min(Math.max(first, above.first + 1), seg.last);
  if (clamped === seg.first) return segments;
  const next = [...segments];
  next[index - 1] = { ...above, last: clamped - 1 };
  next[index] = { ...seg, first: clamped };
  return next;
}

// start a new part at `page`. The part it was in keeps the pages before it.
// The new part is called `name` (empty if not given) and is saved unless the old part was skipped.
export function splitAt(segments, page, name = "") {
  const index = segmentIndexForPage(segments, page);
  if (index < 0 || segments[index].first === page) return segments;
  const seg = segments[index];
  return [
    ...segments.slice(0, index),
    { ...seg, last: page - 1 },
    { id: newId(), name, first: page, last: seg.last, skip: seg.skip },
    ...segments.slice(index + 1),
  ];
}

// join part `index` with the part below it. The joined part takes the name of the one that is
// being saved; if both or neither are, the upper part's name wins.
export function joinWithNext(segments, index) {
  if (index < 0 || index >= segments.length - 1) return segments;
  const upper = segments[index];
  const lower = segments[index + 1];
  const keep = upper.skip && !lower.skip ? lower : upper;
  return [
    ...segments.slice(0, index),
    { ...keep, first: upper.first, last: lower.last },
    ...segments.slice(index + 2),
  ];
}

export function rename(segments, index, name) {
  return segments.map((s, i) => (i === index ? { ...s, name } : s));
}

export function setSkip(segments, index, skip) {
  return segments.map((s, i) => (i === index ? { ...s, skip } : s));
}

// "Trumpet 2" -> { instrument: "Trumpet", number: 2 }; number is null when the name doesn't end in one
export function instrumentOf(name) {
  const match = name.match(/^(.*\S)\s+([0-9]{1,2})$/);
  return match ? { instrument: match[1], number: Number(match[2]) } : { instrument: name, number: null };
}

// when an instrument has more than one part, every part gets a number: ["Trumpet", "Trumpet 2"] ->
// ["Trumpet 1", "Trumpet 2"]. The part without one gets the lowest number its instrument's other parts
// don't use. names are distinct file names; instruments match ignoring case. Same as the server.
export function numberParts(names) {
  const numbers = new Map();
  for (const name of names) {
    const { instrument, number } = instrumentOf(name);
    const key = instrument.toLowerCase();
    numbers.set(key, [...(numbers.get(key) ?? []), number]);
  }
  return names.map((name) => {
    const { instrument, number } = instrumentOf(name);
    const used = numbers.get(instrument.toLowerCase());
    if (number !== null || used.length < 2) return name;
    let n = 1;
    while (used.includes(n)) n++;
    return `${instrument} ${n}`;
  });
}

// the Drive folder each file goes in: its instrument's name when the instrument has more than one part,
// else null. ["Trumpet 1", "Trumpet 2", "Flute"] -> ["Trumpet", "Trumpet", null]. Same as the server.
export function instrumentFolders(names) {
  const bases = names.map((name) => instrumentOf(name).instrument);
  const counts = new Map();
  const spelling = new Map();
  for (const base of bases) {
    const key = base.toLowerCase();
    counts.set(key, (counts.get(key) ?? 0) + 1);
    if (!spelling.has(key)) spelling.set(key, base);
  }
  return bases.map((base) => (counts.get(base.toLowerCase()) > 1 ? spelling.get(base.toLowerCase()) : null));
}

// the files that will be saved: [{ name, folder, pages: [1-based] }], in the order their name first
// appears. Skipped parts are left out, parts with the same name are joined, the parts of an instrument
// with several are all numbered, and folder is the instrument folder they go in (or null), as on the server.
export function previewFiles(segments) {
  const files = new Map();
  for (const s of segments) {
    if (s.skip) continue;
    const name = cleanName(s.name);
    if (!name) continue;
    const key = name.toLowerCase();
    if (!files.has(key)) files.set(key, { name, pages: [] });
    for (let p = s.first; p <= s.last; p++) files.get(key).pages.push(p);
  }
  const list = [...files.values()];
  const names = numberParts(list.map((f) => f.name));
  const folders = instrumentFolders(names);
  return list.map((f, i) => ({ name: names[i], folder: folders[i], pages: f.pages.sort((a, b) => a - b) }));
}

export function skippedPages(segments) {
  return segments.filter((s) => s.skip).flatMap((s) => range(s.first, s.last));
}

// "<Title> - <Name>.pdf", the name the part gets in Google Drive
export const driveFileName = (title, name) => `${title} - ${name}.pdf`;

// problems that stop a save: [{ segment: index or null, message }]
export function validate(segments) {
  const problems = [];
  segments.forEach((s, i) => {
    if (!s.skip && !cleanName(s.name)) {
      problems.push({ segment: i, message: "Give this part a name, or choose not to save its pages." });
    }
  });
  if (segments.length && segments.every((s) => s.skip)) {
    problems.push({ segment: null, message: "Choose at least one part to save." });
  }
  return problems;
}

// true if the split differs from `original` in anything that would be saved
export function isChanged(segments, original) {
  return JSON.stringify(toRequest(segments)) !== JSON.stringify(toRequest(original));
}

export const PART_COLOURS = ["#2563eb", "#c2410c", "#047857", "#7c3aed", "#be185d", "#0e7490", "#a16207", "#4d7c0f"];

// a colour per segment: parts with the same name share one, because they become one file.
// Skipped segments get null (the UI draws them as a dashed grey line).
export function segmentColours(segments) {
  const byName = new Map();
  return segments.map((s) => {
    if (s.skip) return null;
    const key = nameKey(s.name);
    if (!byName.has(key)) byName.set(key, PART_COLOURS[byName.size % PART_COLOURS.length]);
    return byName.get(key);
  });
}

function range(first, last) {
  return Array.from({ length: last - first + 1 }, (_, i) => first + i);
}

// "page 4", "pages 2–3", "pages 1–3, 6"
export function formatPages(pages) {
  if (!pages.length) return "no pages";
  const runs = [];
  for (const p of pages) {
    const run = runs[runs.length - 1];
    if (run && p === run[1] + 1) run[1] = p;
    else runs.push([p, p]);
  }
  const text = runs.map(([a, b]) => (a === b ? `${a}` : `${a}–${b}`)).join(", ");
  return `${pages.length === 1 ? "page" : "pages"} ${text}`;
}

// The part-number rules of the server (part_number in pdf_page_titles.py), for naming a part the
// librarian starts by hand.
const KEY = "[a-g](?:b|#|♭|♯)?";
const ORD = "(?:[1-4il]\\s?(?:st|nd|rd|th|d)\\.?|first|second|third|fourth)";
// before the name: "1st Bb Clarinet", "3d Trombone", "Solo Clarinet", "Solo or 1st Clarinet", "1st & 2d Trombones"
const NUMBER_BEFORE = new RegExp(
  `(?<![a-z0-9])(?:(?<solo>solo(?:\\s+or\\s*1\\w*)?)|(?<a>${ORD})(?:\\s*(?:&|and|/)\\s*(?<b>${ORD}))?)\\s+(?:${KEY}\\s+)?$`,
);
// after the name and any key: "Trumpet in Bb 2", "Horn2", "Trombone II", "Horn in F 3 & 4";
// in "Trumpet 1 - 2" the 2 after the dash is a page number; "optional" or "opt." may come before
// the number: "Electric Bass (optional) 1"
const NUMBER_AFTER = new RegExp(
  `^\\s*(?:in\\s+${KEY}\\s*)?(?:[(\\[]?\\s*opt(?:ional)?\\.?\\s*[)\\]]?\\s*)?(\\d{1,2}|iv|i{1,3})\\b` +
    `(?:\\s*(?:&|and)\\s*(\\d{1,2})\\b)?`,
);
const ROMAN = { i: "1", ii: "2", iii: "3", iv: "4" };
const ORDINAL_WORDS = { first: "1", second: "2", third: "3", fourth: "4" };
// 0 is not a part number. A 9 after the name is taken for the bass clef ("Trombone 9:"), unless the
// score already has 8 numbered parts of that instrument before it
const BASS_CLEF = "9";
export const PARTS_BEFORE_A_NINTH = 8;

const ordinal = (text) => {
  const t = text.replace(/[. ]/g, "");
  return ORDINAL_WORDS[t] ?? ("il".includes(t[0]) ? "1" : t[0]);
};
const shared = (first, second) => (second && second !== first ? `${first} & ${second}` : first);

// the part number OCR read for `instrument` on one line: "2", "1 & 2", "Solo", or null
function partNumberIn(instrument, line, partsBefore) {
  const NOT_PART_NUMBERS = partsBefore >= PARTS_BEFORE_A_NINTH ? ["0"] : ["0", BASS_CLEF];
  const lower = line.toLowerCase();
  const word = instrument.toLowerCase();
  // singular and plural both match, as on the server: "Cymbal" for "Cymbals", "Basses" for "Bass"
  const stem = /[^s]s$/.test(word) ? word.slice(0, -1) : word;
  const escaped = stem.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  for (const match of lower.matchAll(new RegExp(`(?<!\\p{L})${escaped}(?:e?s)?(?!\\p{L})`, "gu"))) {
    const before = lower.slice(0, match.index).match(NUMBER_BEFORE);
    if (before) {
      const { solo, a, b } = before.groups;
      return solo ? "Solo" : shared(ordinal(a), b && ordinal(b));
    }
    const after = lower.slice(match.index + match[0].length).match(NUMBER_AFTER);
    if (after) {
      const value = ROMAN[after[1]] ?? String(Number(after[1])); // "01" -> "1"
      if (!NOT_PART_NUMBERS.includes(value)) {
        const second = after[2] && String(Number(after[2]));
        return shared(value, NOT_PART_NUMBERS.includes(second) ? null : second);
      }
    }
  }
  return null;
}

// a name for a part from what OCR read on its first page, eg. "Trumpet in Bb 2" -> "Trumpet 2",
// "1st Bb Clarinet" -> "Clarinet 1". `instrument` is the name the server proposed (eg. "Trumpet");
// returns it unchanged if no number is found. partsBefore: how many numbered parts of this instrument
// come before the page (a 9 counts as a part number only after 8 of them).
export function guessPartName(instrument, ocrLines = [], partsBefore = 0) {
  if (!instrument) return instrument;
  for (const line of ocrLines) {
    const number = partNumberIn(instrument, line, partsBefore);
    if (number) return `${instrument} ${number}`;
  }
  return instrument;
}
