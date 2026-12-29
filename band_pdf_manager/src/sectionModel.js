// Which instruments a section of the band plays, for filling in a new section from its name.
import catalog from "./endpoints/instruments.json";
import { instrumentNamed, parseName } from "./partNames";
import { nameKey } from "./splitModel";

// among a section's instruments, this gives it the full score (the server's FULL_SCORE, in concerts.py)
export const FULL_SCORE = "Full score";

// every instrument of these families, in the order of instruments.json
const family = (...names) => catalog.families
  .filter((f) => names.includes(f.name))
  .flatMap((f) => [f.name, ...(f.types ?? []).map((t) => t.name)]);

export const ALL_INSTRUMENTS = family(...catalog.families.map((f) => f.name));
const LOW_BRASS = family("Trombone", "Baritone", "Euphonium", "Tuba", "Low Brass");
const MALLETS = family("Glockenspiel", "Xylophone", "Marimba", "Vibraphone", "Chimes", "Bells", "Mallets");
const PRESETS = {
  woodwinds: family("Piccolo", "Flute", "Oboe", "English Horn", "Bassoon", "Clarinet", "Saxophone"),
  brass: [...family("Cornet", "Trumpet", "Flugelhorn", "Mellophone", "Horn", "Alto Horn"), ...LOW_BRASS],
  "low brass": LOW_BRASS,
  "double reeds": family("Oboe", "English Horn", "Bassoon"),
  mallets: MALLETS,
  percussion: [...family("Percussion", "Snare Drum", "Bass Drum", "Tenor Drums", "Timpani", "Cymbals", "Triangle",
    "Tambourine", "Wood Block", "Conga", "Bongo Drums"), ...MALLETS],
  strings: family("Violin", "Viola", "Cello", "Double Bass"),
  conductor: [FULL_SCORE, "Conductor"],
};

// the instrument a part is for, spelled as the server spells it: "French Horn 2" -> "Horn"
export function partInstrument(name) {
  const base = parseName(name).instrument;
  return instrumentNamed(base)?.name ?? base;
}

// the addresses in pasted text, as the server reads them (it reports what is not an address)
export const emailsIn = (text) =>
  [...new Set((text.toLowerCase().match(/[^\s@<>,;:"()[\]]+@[^\s@<>,;:"()[\]]+\.[^\s@<>,;:"()[\]]+/g) ?? []))];

// the instruments a section with this name most likely plays: "Clarinets" is every clarinet, "Low Brass" the
// trombones, euphoniums and tubas. [] when the name says nothing
export function suggestInstruments(sectionName) {
  const key = nameKey(sectionName);
  if (!key) return [];
  const preset = PRESETS[key] ?? PRESETS[`${key}s`] ?? PRESETS[key.replace(/s$/, "")];
  if (preset) return preset;
  const instrument = instrumentNamed(sectionName);
  if (!instrument) return [];
  const whole = family(instrument.name);
  return whole.length ? whole : [instrument.name];
}
