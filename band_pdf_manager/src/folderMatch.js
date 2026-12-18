// Checking a folder name the librarian types on the review screen, for "Did you mean …?".
//
// A name that matches a folder the score already has (ignoring case) is that folder. A name only a little
// different from one of those folders, or from a common instrument or section name ("Trumpt", "Woodwnds"), is likely
// a typing slip, so the screen asks before using it. Anything else makes a new folder.
import { cleanName, nameKey } from "./splitModel";
import { INSTRUMENTS, instrumentNamed } from "./partNames";

// the common instrument names: every family and type in instruments.json ("Clarinet", "Bass Clarinet")
export const INSTRUMENT_NAMES = [...new Set(INSTRUMENTS.map((i) => i.name))];

// folders bands often group parts in. Each is a name in its own right ("Brass" is not a slip for "Bass"),
// and a name close to one is asked about like one close to an instrument
export const SECTION_NAMES = ["Woodwinds", "Brass", "Saxophones", "Reeds", "Strings", "Rhythm Section", "Mallets"];
const COMMON_NAMES = [...SECTION_NAMES, ...INSTRUMENT_NAMES];

// how many letters must be added, removed, changed or swapped to turn a into b (optimal string alignment)
export function editDistance(a, b) {
  const d = Array.from({ length: a.length + 1 }, (_, i) => [i, ...Array(b.length).fill(0)]);
  for (let j = 1; j <= b.length; j++) d[0][j] = j;
  for (let i = 1; i <= a.length; i++) {
    for (let j = 1; j <= b.length; j++) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost);
      if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) {
        d[i][j] = Math.min(d[i][j], d[i - 2][j - 2] + 1);
      }
    }
  }
  return d[a.length][b.length];
}

// how different a name of this length may be and still count as a slip: none for short names ("Alto" is not
// "Alt"), one letter up to 6 letters, two from 7, three from 12
export function slipsAllowed(length) {
  if (length < 4) return 0;
  if (length <= 6) return 1;
  if (length < 12) return 2;
  return 3;
}

// what to do with the folder name `typed`, given the folders the score already has:
//   { kind: "empty" }                          nothing usable was typed
//   { kind: "existing", name }                 it is that folder (name is the folder's own spelling)
//   { kind: "suggest", name, suggestion, existing }
//                                              ask "Did you mean <suggestion>?"; existing says whether the
//                                              suggestion is one of the score's folders (else a common name)
//   { kind: "new", name }                      a new folder
export function checkFolderName(typed, folders = []) {
  const name = cleanName(typed);
  if (!name) return { kind: "empty" };
  const key = nameKey(name);
  const same = folders.find((f) => nameKey(f) === key);
  if (same) return { kind: "existing", name: same };

  const allowed = slipsAllowed(key.length);
  const closest = (candidates) => {
    let best = null;
    for (const candidate of candidates) {
      const distance = editDistance(key, nameKey(candidate));
      if (distance <= allowed && (!best || distance < best.distance)) best = { candidate, distance };
    }
    return best?.candidate ?? null;
  };
  // the score's own folders first: "Trumpets" beside a "Trumpet" folder is most likely that folder
  const folder = closest(folders);
  if (folder) return { kind: "suggest", name, suggestion: folder, existing: true };
  // a section name, an instrument name, or another name for one ("French Horn", "Clarinets"), is not a slip
  if (SECTION_NAMES.some((section) => nameKey(section) === key) || instrumentNamed(name)) return { kind: "new", name };
  const common = closest(COMMON_NAMES);
  if (common) return { kind: "suggest", name, suggestion: common, existing: false };
  return { kind: "new", name };
}
