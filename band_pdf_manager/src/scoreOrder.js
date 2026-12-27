// Score order: the order instruments are printed in a band score, which is the order of instruments.json.
import { INSTRUMENTS, parseName } from "./partNames";
import { partInstrument } from "./sectionModel";
import { instrumentOf, nameKey } from "./splitModel";

const POSITION = new Map(INSTRUMENTS.map((i, position) => [nameKey(i.name), position]));
const FIRST = ["full score", "conductor"]; // before every instrument

function position(name) {
  const key = nameKey(partInstrument(name));
  const first = FIRST.indexOf(key);
  // an instrument the app doesn't know goes after those it does
  return first >= 0 ? first - FIRST.length : POSITION.get(key) ?? INSTRUMENTS.length;
}

// "Solo" before 1, and a part with no number before both
const numberRank = (name) => {
  const { number, numbers } = instrumentOf(name);
  if (number === null) return -1;
  return numbers.length ? numbers[0] : 0;
};

// for sorting part names: ["Tuba", "Trumpet 10", "Trumpet 2", "Flute"] -> Flute, Trumpet 2, Trumpet 10, Tuba.
// An instrument's parts in one key or clef stay together: Horn in E♭ 1, Horn in E♭ 2, Horn in F 1
export function compareParts(a, b) {
  const [pa, pb] = [parseName(a), parseName(b)];
  return position(a) - position(b)
    || partInstrument(a).localeCompare(partInstrument(b))
    || (pa.key ?? "").localeCompare(pb.key ?? "")
    || (pa.clef ?? "").localeCompare(pb.clef ?? "")
    || numberRank(a) - numberRank(b)
    || a.localeCompare(b);
}

// the numbered parts a score seems to lack: ["Trumpet 1", "Trumpet 3"] -> ["Trumpet 2"], ["Horn 2"] -> ["Horn 1"].
// Parts of an instrument in different keys or clefs count together, as their numbers often run on
export function missingParts(names) {
  const instruments = new Map();
  for (const name of names) {
    const instrument = partInstrument(name);
    const key = nameKey(instrument);
    if (!instruments.has(key)) instruments.set(key, { instrument, numbers: new Set() });
    for (const n of instrumentOf(name).numbers ?? []) instruments.get(key).numbers.add(n);
  }
  return [...instruments.values()].flatMap(({ instrument, numbers }) => {
    const highest = Math.max(0, ...numbers);
    return Array.from({ length: highest }, (_, i) => i + 1)
      .filter((n) => !numbers.has(n))
      .map((n) => `${instrument} ${n}`);
  });
}
