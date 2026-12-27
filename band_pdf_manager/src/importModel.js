import { FULL_SCORE } from "./sectionModel";
import { nameKey } from "./splitModel";

export const isFullScore = (part) => nameKey(part) === nameKey(FULL_SCORE);

// The part a file is, going by its name, its folder, or both, as the librarian ticked
export const suggested = (file, use) => {
  if (!file.suggestions) return "";
  if (use.names && use.folders) return file.suggestions.both;
  return (use.names && file.suggestions.names) || (use.folders && file.suggestions.folders) || "";
};

// One file to show how a way of naming parts reads: {from, part}, or null if it finds none.
// A numbered part shows the most.
export const example = (files, way) => {
  const read = files.filter((f) => f.suggestions?.[way] && !isFullScore(f.suggestions[way]));
  const file = read.find((f) => /\d/.test(f.suggestions[way])) ?? read[0];
  return file ? { from: way === "folders" ? `${file.folder} / ${file.name}` : file.name, part: file.suggestions[way] } : null;
};

// Folders whose names Google did not give us, with the files in each. Only worth asking about when at least half of
// the files in one have names that don't say their part.
export const unnamedFolders = (files, asked) => {
  const folders = new Map();
  for (const f of files) {
    if (!f.problem && f.folder_id && (!f.folder || f.folder_id in asked)) {
      folders.set(f.folder_id, [...(folders.get(f.folder_id) ?? []), f]);
    }
  }
  return [...folders]
    .filter(([, inside]) => inside.filter((f) => !f.suggestions?.names).length * 2 >= inside.length)
    .map(([id, inside]) => ({ id, names: inside.map((f) => f.name) }));
};

// What stops the score being added, or null. rows: [{file, part, chosen}]
export const importProblem = (title, rows) => {
  const chosen = rows.filter((r) => r.chosen);
  if (!title.trim()) return "Give the score a title.";
  if (chosen.length === 0) return "Tick at least one file.";
  const blank = chosen.filter((r) => !r.part.trim()).length;
  if (blank > 0) return `${blank === 1 ? "1 file needs" : `${blank} files need`} a part name. Type one, or untick the file.`;
  if (chosen.filter((r) => isFullScore(r.part)).length > 1) return "Only one file can be the full score.";
  return null;
};

// Part names given to more than one file
export const repeated = (rows) => {
  const seen = new Map();
  for (const { part, chosen } of rows) if (chosen && part.trim()) seen.set(nameKey(part), [...(seen.get(nameKey(part)) ?? []), part]);
  return [...seen.values()].filter((names) => names.length > 1).map((names) => names[0]);
};
