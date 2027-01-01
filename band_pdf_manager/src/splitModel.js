// Plain functions for editing a split on the review screen. No React, so they can be unit-tested.
//
// A split is a list of segments [{ id, name, first, last, skip, folder }] that covers pages 1..pageCount
// exactly once, in order. Every function returns a new list and leaves its input alone. folder is the Drive
// folder the librarian chose for the part, or null for the usual one (see previewFiles). copy is true for another
// copy of the part with that name: its pages are not saved again, only counted.
// Each segment after the first starts at a boundary the librarian can move (a dot in the UI).
// The rules for names match the server's (src/endpoints/splits.py and part_names.py).
import { instrumentNamed, parseName } from "./partNames";

export const NAME_MAX = 80;
export const CONDUCTOR_NAME = "Conductor"; // the server's name for conductor and full-score pages
export const TITLE_MAX = 120; // of a piece, which names its folder and every file in it

let nextId = 1;
const newId = () => `seg-${nextId++}`;

// the segments the server proposed, with an id each so React can keep track of them
export function fromProposal(segments) {
  return segments.map((s) => ({
    id: newId(), name: s.name, first: s.first, last: s.last, skip: !!s.skip, folder: s.folder ?? null,
    copy: !!s.copy,
  }));
}

// the segments PUT /jobs/<id>/split expects
export function toRequest(segments) {
  return {
    segments: segments.map(({ name, first, last, skip, folder, copy }) => ({
      name, first, last, skip, folder: folder ?? null, ...(copy && !skip && { copy: true }),
    })),
  };
}

// tidy a typed name the way the server will: collapse whitespace, drop odd characters, cap the length.
// Accents are kept when they combine with their letter (NFC), and dropped otherwise, as on the server.
// Flat and sharp signs are kept, as in "Horn in E♭".
export function cleanName(name) {
  if (typeof name !== "string") return "";
  const collapse = (s) => s.split(/\s+/).filter(Boolean).join(" ");
  const kept = collapse(name.normalize("NFC")).replace(/[^\p{L}\p{N} \-()&,.'#♭♯]/gu, "");
  return collapse(kept).slice(0, NAME_MAX).trim();
}

// tidy the name typed for a piece the way the server will. Unlike a part's name it may have any characters
export const cleanTitle = (title) => title.split(/\s+/).filter(Boolean).join(" ");

// parts whose names match ignoring case become one file; a flat or sharp sign matches b or #
// ("Horn in E♭" and "Horn in Eb" are one part)
export const nameKey = (name) => cleanName(name).toLowerCase().replace(/♭/g, "b").replace(/♯/g, "#");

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
    { id: newId(), name, first: page, last: seg.last, skip: seg.skip, folder: seg.folder ?? null },
    ...segments.slice(index + 1),
  ];
}

// join part `index` with the part below it. The joined part takes the name of the one that is
// being saved (rather than skipped, or another copy); if both or neither are, the upper part's name wins.
export function joinWithNext(segments, index) {
  if (index < 0 || index >= segments.length - 1) return segments;
  const upper = segments[index];
  const lower = segments[index + 1];
  const saved = (s) => (s.skip ? 0 : s.copy ? 1 : 2);
  const keep = saved(lower) > saved(upper) ? lower : upper;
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

// mark part `index` as another copy of the part with its name, or not. One with no name yet is a copy of the part above
export function setCopy(segments, index, copy) {
  const above = segments.slice(0, index).findLast((s) => !s.skip && cleanName(s.name));
  return segments.map((s, i) => (i === index ? { ...s, copy, name: cleanName(s.name) ? s.name : above?.name ?? s.name } : s));
}

// whether part `index` could be another copy: it has the name of another part that is saved, or no name yet and a
// part above it
export function canBeCopy(segments, index) {
  const { name, skip } = segments[index];
  if (skip) return false;
  const key = nameKey(name);
  return segments.some((s, i) => !s.skip && nameKey(s.name)
    && (key ? i !== index && !s.copy && nameKey(s.name) === key : i < index));
}

// every part needs one copy that is saved: where all those with a name are copies, the first is the part. So a
// part is never lost by renaming the one it was a copy of. Same as the server
export function settleCopies(segments) {
  const settled = new Set(segments.filter((s) => !s.skip && !s.copy).map((s) => nameKey(s.name)));
  return segments.map((s) => {
    if (!s.copy || s.skip || settled.has(nameKey(s.name))) return s;
    settled.add(nameKey(s.name));
    return { ...s, copy: false };
  });
}

// which copy each part is: 2 for the first one after the part that is saved, then 3; null for one that is not a copy
export function copyNumbers(segments) {
  const seen = new Map();
  return settleCopies(segments).map((s) => {
    if (!s.copy || s.skip) return null;
    const key = nameKey(s.name);
    seen.set(key, (seen.get(key) ?? 1) + 1);
    return seen.get(key);
  });
}

// where the publisher's list of parts (the proposal's `listed`) and the files differ on how many copies there are:
// [{ name, listed, found }]
export function copiesUnlike(listed, files) {
  const counts = new Map(Object.entries(listed?.counts ?? {}).map(([name, count]) => [nameKey(name), count]));
  return files.map((f) => ({ name: f.name, listed: counts.get(nameKey(f.name)), found: f.copies }))
    .filter((f) => f.listed && f.listed !== f.found);
}

// put part `index` in the Drive folder `folder`; null puts it back in its usual folder
export function setFolder(segments, index, folder) {
  const cleaned = folder === null ? null : cleanName(folder) || null;
  return segments.map((s, i) => (i === index ? { ...s, folder: cleaned } : s));
}

// the name without its part number: "Trumpet 2" -> { instrument: "Trumpet", number: 2, numbers: [2] },
// "Horn in F 3 & 4" -> { instrument: "Horn in F", number: "3 & 4", numbers: [3, 4] },
// "Clarinet Solo" -> { instrument: "Clarinet", number: "Solo", numbers: [] }.
// number is null (and numbers too) when the name doesn't end in a part number. Same as the server.
export function instrumentOf(name) {
  const match = name.match(/^(.*?\S)\s+([0-9]{1,2}(?:\s*&\s*[0-9]{1,2})?|[Ss]olo)$/);
  if (!match) return { instrument: name, number: null, numbers: null };
  const numbers = (match[2].match(/[0-9]+/g) ?? []).map(Number);
  const number = /^[0-9]+$/.test(match[2]) ? Number(match[2]) : match[2];
  return { instrument: match[1], number, numbers };
}

// the instrument a part belongs to, which names its Drive folder: the name without part number, key or
// clef. "Horn in E♭ 2" -> "Horn", "Euphonium T.C." -> "Euphonium", "Trombone 1 & 2" -> "Trombone"
export const folderInstrument = (name) => parseName(name).instrument;

// when an instrument has more than one part, every part gets a number: ["Trumpet", "Trumpet 2"] ->
// ["Trumpet 1", "Trumpet 2"]. The part without one gets the lowest number its instrument's other parts
// don't use. Parts in another key or clef are numbered on their own ("Horn in E♭" beside "Horn in F 1").
// names are distinct file names; instruments match ignoring case. Same as the server.
export function numberParts(names) {
  const numbers = new Map();
  for (const name of names) {
    const { instrument, numbers: used } = instrumentOf(name);
    const key = nameKey(instrument);
    numbers.set(key, [...(numbers.get(key) ?? []), used]);
  }
  return names.map((name) => {
    const { instrument, numbers: used } = instrumentOf(name);
    const parts = numbers.get(nameKey(instrument));
    if (used !== null || parts.length < 2) return name;
    const taken = parts.flatMap((p) => p ?? []);
    let n = 1;
    while (taken.includes(n)) n++;
    return `${instrument} ${n}`;
  });
}

// the Drive folder each file goes in: its instrument's name when the instrument has more than one part,
// else null. ["Trumpet 1", "Trumpet 2", "Flute"] -> ["Trumpet", "Trumpet", null]; parts in different keys
// or clefs share their instrument's folder: ["Horn in F", "Horn in E♭"] -> ["Horn", "Horn"]. Same as the server.
export function instrumentFolders(names) {
  const bases = names.map(folderInstrument);
  const counts = new Map();
  const spelling = new Map();
  for (const base of bases) {
    const key = nameKey(base);
    counts.set(key, (counts.get(key) ?? 0) + 1);
    if (!spelling.has(key)) spelling.set(key, base);
  }
  return bases.map((base) => (counts.get(nameKey(base)) > 1 ? spelling.get(nameKey(base)) : null));
}

// the Drive folder each file goes in: the section of the band that plays it, as instruments.json says.
// ["Trumpet 1", "Cornet", "Tuba"] -> ["Trumpets", "Trumpets", "Low Brass"]. A part that isn't an instrument the app
// knows ("Conductor") has no section: it goes where instrumentFolders says. Same as the server.
export function sectionFolders(names) {
  const other = instrumentFolders(names);
  return names.map((name, i) => instrumentNamed(folderInstrument(name))?.section ?? other[i]);
}

// the files that will be saved: [{ name, folder, pages: [1-based], copies }], in the order their name first
// appears. copies is how many the score has; one is saved. Skipped parts are left out, parts with the same name are joined, and the parts of an instrument
// with several are all numbered. folder is the Drive folder the file goes in, or null: the one the librarian
// chose for its part (the first chosen, for a file of several parts), else its section's folder (see sectionFolders),
// or without sections, for a score saved before there were any, its instrument's (see instrumentFolders). Folders whose names match ignoring case are one, with the first spelling.
// flat is for a split saved with no folders: folder is null for every file, whatever was chosen.
// As on the server (splits.drive_folders).
export function previewFiles(segments, flat = false, sections = false) {
  const files = new Map();
  const extra = new Map(); // how many segments are copies, by name
  for (const s of settleCopies(segments)) {
    if (s.skip) continue;
    const name = cleanName(s.name);
    if (!name) continue;
    const key = nameKey(name);
    if (s.copy) {
      extra.set(key, (extra.get(key) ?? 0) + 1);
      continue;
    }
    if (!files.has(key)) files.set(key, { name, pages: [], chosen: null, places: 0 });
    const file = files.get(key);
    file.places++;
    if (!file.chosen && s.folder) file.chosen = cleanName(s.folder) || null;
    for (let p = s.first; p <= s.last; p++) file.pages.push(p);
  }
  const list = [...files.values()];
  const names = numberParts(list.map((f) => f.name));
  const usual = sections ? sectionFolders(names) : instrumentFolders(names);
  const folders = usual.map((auto, i) => (flat ? null : list[i].chosen || auto));
  const spelling = new Map();
  for (const folder of folders) if (folder && !spelling.has(nameKey(folder))) spelling.set(nameKey(folder), folder);
  return list.map((f, i) => ({
    name: names[i],
    copies: 1 + Math.ceil((extra.get(nameKey(f.name)) ?? 0) / f.places), // a file from two places is in two in each copy
    folder: folders[i] ? spelling.get(nameKey(folders[i])) : null,
    pages: f.pages.sort((a, b) => a - b),
  }));
}

// the names of the folders files will be saved in, in order, each once
export const folderNames = (files) => [...new Set(files.map((f) => f.folder).filter(Boolean))];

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

// naming a part the librarian starts by hand uses the same rules as the server: see partNames.js
export { guessPartName, PARTS_BEFORE_A_NINTH } from "./partNames";
