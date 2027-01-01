import { describe, expect, it } from "vitest";
import {
  canBeCopy,
  cleanName,
  copiesUnlike,
  copyNumbers,
  formatPages,
  fromProposal,
  guessPartName,
  instrumentFolders,
  sectionFolders,
  instrumentOf,
  isChanged,
  joinWithNext,
  moveBoundary,
  nameKey,
  numberParts,
  folderNames,
  previewFiles,
  cleanTitle,
  rename,
  segmentColours,
  segmentIndexForPage,
  setCopy,
  setFolder,
  setSkip,
  skippedPages,
  splitAt,
  toRequest,
  validate,
} from "./splitModel";

const seg = (name, first, last, skip = false, folder = null) => ({ name, first, last, skip, folder });

// the mockup's score: 12 pages, a cover page and five instruments
const PROPOSAL = [
  seg("Unlabelled pages", 1, 1, true),
  seg("Flute", 2, 3),
  seg("Clarinet", 4, 5),
  seg("Trumpet", 6, 8),
  seg("French Horn", 9, 10),
  seg("Tuba", 11, 12),
];

const plain = (segments) => toRequest(segments).segments;
const spans = (segments) => segments.map((s) => [s.name, s.first, s.last]);

// every page 1..pageCount is in exactly one segment, in order
function expectCovers(segments, pageCount) {
  let next = 1;
  for (const s of segments) {
    expect(s.first).toBe(next);
    expect(s.last).toBeGreaterThanOrEqual(s.first);
    next = s.last + 1;
  }
  expect(next).toBe(pageCount + 1);
}

describe("fromProposal / toRequest", () => {
  it("adds unique ids and strips them again", () => {
    const segments = fromProposal(PROPOSAL);
    expect(new Set(segments.map((s) => s.id)).size).toBe(PROPOSAL.length);
    expect(plain(segments)).toEqual(PROPOSAL);
  });
});

describe("cleanName", () => {
  it("collapses whitespace and trims", () => {
    expect(cleanName("  Trumpet \t 1\n")).toBe("Trumpet 1");
  });
  it("keeps allowed punctuation and drops the rest", () => {
    expect(cleanName("Horn in F (2nd & 4th), Cue's #3 - opt.")).toBe("Horn in F (2nd & 4th), Cue's #3 - opt.");
    expect(cleanName('Tuba/Euph: "solo"*?<>|_\\')).toBe("TubaEuph solo");
    expect(cleanName("Flute / Piccolo")).toBe("Flute Piccolo");
  });
  it("keeps letters with accents", () => {
    expect(cleanName("Flûte")).toBe("Flûte");
  });
  it("joins accents typed as two characters, and drops ones that can't be joined", () => {
    const decomposed = "Flu" + String.fromCharCode(0x302) + "te";
    expect(cleanName(decomposed)).toBe("Fl" + String.fromCharCode(0xfb) + "te");
    expect(cleanName("x" + String.fromCharCode(0x302))).toBe("x");
  });
  it("caps the length at 80", () => {
    expect(cleanName("x".repeat(200))).toHaveLength(80);
    expect(cleanName("a".repeat(79) + " b")).toBe("a".repeat(79));
  });
  it("handles a missing name", () => {
    expect(cleanName(undefined)).toBe("");
  });
  it("nameKey ignores case and spaces at the ends", () => {
    expect(nameKey(" TRUMPET  1 ")).toBe(nameKey("trumpet 1"));
  });
});

describe("moveBoundary", () => {
  const segments = fromProposal(PROPOSAL);

  it("moves a part's start down, giving pages to the part above", () => {
    const moved = moveBoundary(segments, 2, 5); // Clarinet now starts at 5
    expect(spans(moved).slice(1, 3)).toEqual([["Flute", 2, 4], ["Clarinet", 5, 5]]);
    expectCovers(moved, 12);
  });

  it("moves a part's start up, taking pages from the part above", () => {
    const moved = moveBoundary(segments, 2, 3);
    expect(spans(moved).slice(1, 3)).toEqual([["Flute", 2, 2], ["Clarinet", 3, 5]]);
  });

  it("keeps at least one page in each part", () => {
    expect(spans(moveBoundary(segments, 2, 1)).slice(1, 3)).toEqual([["Flute", 2, 2], ["Clarinet", 3, 5]]);
    expect(spans(moveBoundary(segments, 2, 99)).slice(1, 3)).toEqual([["Flute", 2, 4], ["Clarinet", 5, 5]]);
  });

  it("does nothing for the first part, a missing part, or no change", () => {
    expect(moveBoundary(segments, 0, 2)).toBe(segments);
    expect(moveBoundary(segments, 6, 2)).toBe(segments);
    expect(moveBoundary(segments, 2, 4)).toBe(segments);
  });

  it("does not change its input", () => {
    const before = JSON.stringify(segments);
    moveBoundary(segments, 2, 5);
    expect(JSON.stringify(segments)).toBe(before);
  });
});

describe("splitAt", () => {
  const segments = fromProposal(PROPOSAL);

  it("starts a new part at a page", () => {
    const split = splitAt(segments, 7, "Trumpet 2");
    expect(spans(split).slice(3, 5)).toEqual([["Trumpet", 6, 6], ["Trumpet 2", 7, 8]]);
    expect(split[4].skip).toBe(false);
    expect(split[4].id).not.toBe(split[3].id);
    expectCovers(split, 12);
  });

  it("gives the new part an empty name by default", () => {
    expect(splitAt(segments, 7)[4].name).toBe("");
  });

  it("a split of a skipped part is skipped too", () => {
    const cover = fromProposal([seg("Cover", 1, 2, true), seg("Tuba", 3, 3)]);
    expect(splitAt(cover, 2)[1].skip).toBe(true);
  });

  it("does nothing on a part's first page or outside the score", () => {
    expect(splitAt(segments, 6)).toBe(segments);
    expect(splitAt(segments, 13)).toBe(segments);
  });
});

describe("joinWithNext", () => {
  const segments = fromProposal(PROPOSAL);

  it("joins two parts, keeping the upper name", () => {
    const joined = joinWithNext(segments, 1);
    expect(spans(joined).slice(1, 2)).toEqual([["Flute", 2, 5]]);
    expect(joined).toHaveLength(5);
    expectCovers(joined, 12);
  });

  it("keeps the name of the part being saved when the other is skipped", () => {
    const joined = joinWithNext(segments, 0); // skipped cover page joins Flute
    expect(plain(joined)[0]).toEqual(seg("Flute", 1, 3));
    const flipped = joinWithNext(setSkip(segments, 2, true), 1); // Flute joins a skipped Clarinet
    expect(plain(flipped)[1]).toEqual(seg("Flute", 2, 5));
  });

  it("does nothing for the last part", () => {
    expect(joinWithNext(segments, 5)).toBe(segments);
  });
});

describe("rename / setSkip", () => {
  it("change one part only", () => {
    const segments = fromProposal(PROPOSAL);
    expect(plain(rename(segments, 1, "Piccolo"))[1].name).toBe("Piccolo");
    expect(plain(rename(segments, 1, "Piccolo"))[2].name).toBe("Clarinet");
    expect(plain(setSkip(segments, 0, false))[0].skip).toBe(false);
    expect(segments[1].name).toBe("Flute");
  });
});

describe("setFolder and chosen folders", () => {
  const files = (segments) => previewFiles(segments).map((f) => [f.name, f.folder]);

  it("sets a part's folder, tidied, and null puts it back in its usual folder", () => {
    const segments = fromProposal(PROPOSAL);
    const chosen = setFolder(segments, 1, "  Wood  winds ");
    expect(chosen[1].folder).toBe("Wood winds");
    expect(segments[1].folder).toBe(null);
    expect(setFolder(chosen, 1, null)[1].folder).toBe(null);
    expect(setFolder(chosen, 1, "%%")[1].folder).toBe(null);
  });

  it("sends the chosen folder to the server", () => {
    expect(plain(setFolder(fromProposal(PROPOSAL), 2, "Woodwinds"))[2]).toEqual(seg("Clarinet", 4, 5, false, "Woodwinds"));
    expect(isChanged(setFolder(fromProposal(PROPOSAL), 2, "Woodwinds"), fromProposal(PROPOSAL))).toBe(true);
  });

  it("puts a file in the folder chosen for it, over its instrument's folder", () => {
    expect(files([seg("Flute", 1, 1, false, "Woodwinds"), seg("Trumpet 1", 2, 2), seg("Trumpet 2", 3, 3, false, "Solo")]))
      .toEqual([["Flute", "Woodwinds"], ["Trumpet 1", "Trumpet"], ["Trumpet 2", "Solo"]]);
  });

  it("joins folders whose names match ignoring case, with the first spelling, and instrument folders too", () => {
    expect(files([seg("Flute", 1, 1, false, "Woodwinds"), seg("Oboe", 2, 2, false, "woodwinds"),
      seg("Horn 1", 3, 3), seg("Horn 2", 4, 4), seg("Mellophone", 5, 5, false, "HORN")]))
      .toEqual([["Flute", "Woodwinds"], ["Oboe", "Woodwinds"], ["Horn 1", "Horn"], ["Horn 2", "Horn"],
        ["Mellophone", "Horn"]]);
  });

  it("takes the first folder chosen for a file of several parts, and ignores skipped parts", () => {
    expect(files([seg("Flute", 1, 1), seg("Flute", 2, 2, false, "A"), seg("Flute", 3, 3, false, "B"),
      seg("Oboe", 4, 4, true, "C"), seg("Oboe", 5, 5)]))
      .toEqual([["Flute", "A"], ["Oboe", null]]);
  });

  it("keeps the folder when a part is split", () => {
    expect(splitAt([seg("Flute", 1, 4, false, "Woodwinds")], 3, "")[1].folder).toBe("Woodwinds");
  });

  it("lists each folder once", () => {
    expect(folderNames(previewFiles([seg("Flute", 1, 1, false, "Woodwinds"), seg("Horn 1", 2, 2), seg("Horn 2", 3, 3),
      seg("Oboe", 4, 4, false, "woodwinds"), seg("Tuba", 5, 5)]))).toEqual(["Woodwinds", "Horn"]);
  });
});

describe("cleanTitle", () => {
  it("tidies whitespace and keeps every other character", () => {
    expect(cleanTitle("  What's  Up?\t(Op. 5/2) ")).toBe("What's Up? (Op. 5/2)");
    expect(cleanTitle("   ")).toBe("");
  });
});

describe("previewFiles", () => {
  it("puts no file in a folder when flat, and still numbers the parts", () => {
    const segments = fromProposal([{ ...seg("Flute", 1, 1), folder: "Woodwinds" }, seg("Trumpet", 2, 2), seg("Trumpet 2", 3, 3)]);
    expect(previewFiles(segments, true).map((f) => [f.name, f.folder]))
      .toEqual([["Flute", null], ["Trumpet 1", null], ["Trumpet 2", null]]);
  });

  it("lists the files that will be saved", () => {
    const files = previewFiles(fromProposal(PROPOSAL));
    expect(files.map((f) => [f.name, f.pages])).toEqual([
      ["Flute", [2, 3]],
      ["Clarinet", [4, 5]],
      ["Trumpet", [6, 7, 8]],
      ["French Horn", [9, 10]],
      ["Tuba", [11, 12]],
    ]);
  });

  it("joins parts with the same name, ignoring case, in page order", () => {
    const files = previewFiles(fromProposal([seg("Tuba", 1, 1), seg("Horn", 2, 2), seg(" TUBA ", 3, 4)]));
    expect(files).toEqual([
      { name: "Tuba", folder: null, pages: [1, 3, 4], copies: 1 },
      { name: "Horn", folder: null, pages: [2], copies: 1 },
    ]);
  });

  it("numbers every part of an instrument with several, and puts them in its folder", () => {
    const files = previewFiles(fromProposal([seg("Trumpet", 1, 1), seg("Trumpet 2", 2, 2), seg("Tuba", 3, 3)]));
    expect(files).toEqual([
      { name: "Trumpet 1", folder: "Trumpet", pages: [1], copies: 1 },
      { name: "Trumpet 2", folder: "Trumpet", pages: [2], copies: 1 },
      { name: "Tuba", folder: null, pages: [3], copies: 1 },
    ]);
  });

  it("leaves out skipped parts and parts with no name yet", () => {
    const files = previewFiles(fromProposal([seg("Cover", 1, 1, true), seg("", 2, 2), seg("Tuba", 3, 3)]));
    expect(files.map((f) => f.name)).toEqual(["Tuba"]);
  });

  it("skippedPages lists the pages not saved in any part", () => {
    expect(skippedPages(fromProposal([seg("Cover", 1, 2, true), seg("Tuba", 3, 4), seg("x", 5, 5, true)])))
      .toEqual([1, 2, 5]);
  });
});

// the same cases as NumberPartsTest in tests/test_splits.py, so the preview matches what is saved
describe("numberParts and instrumentFolders", () => {
  it("splits a name into instrument and number", () => {
    expect(instrumentOf("Trumpet 2")).toEqual({ instrument: "Trumpet", number: 2, numbers: [2] });
    expect(instrumentOf("Horn in F 12")).toEqual({ instrument: "Horn in F", number: 12, numbers: [12] });
    expect(instrumentOf("Tuba")).toEqual({ instrument: "Tuba", number: null, numbers: null });
    expect(instrumentOf("Suite 2019")).toEqual({ instrument: "Suite 2019", number: null, numbers: null });
    expect(instrumentOf("2")).toEqual({ instrument: "2", number: null, numbers: null });
    expect(instrumentOf("Horn 3 & 4")).toEqual({ instrument: "Horn", number: "3 & 4", numbers: [3, 4] });
    expect(instrumentOf("Clarinet Solo")).toEqual({ instrument: "Clarinet", number: "Solo", numbers: [] });
  });
  it("puts shared and solo parts in their instrument's folder", () => {
    expect(instrumentFolders(["Horn 1", "Horn 2", "Horn 3 & 4"])).toEqual(["Horn", "Horn", "Horn"]);
    expect(instrumentFolders(["Trombone 1 & 2", "Trombone 3"])).toEqual(["Trombone", "Trombone"]);
    expect(instrumentFolders(["Clarinet Solo", "Clarinet 1"])).toEqual(["Clarinet", "Clarinet"]);
  });
  it("puts parts in different keys in their instrument's folder", () => {
    expect(instrumentFolders(["Horn in F 1", "Horn in F 2", "Horn in E♭", "Tuba"])).toEqual(["Horn", "Horn", "Horn", null]);
    expect(instrumentFolders(["Horn in Eb", "Horn in F"])).toEqual(["Horn", "Horn"]);
    expect(instrumentFolders(["Eb Clarinet", "Clarinet 1"])).toEqual(["Clarinet", "Clarinet"]);
  });
  it("puts treble and bass clef parts in their instrument's folder", () => {
    expect(instrumentFolders(["Euphonium T.C.", "Euphonium B.C.", "Tuba"])).toEqual(["Euphonium", "Euphonium", null]);
  });
  it("keeps bass clarinet out of the clarinet folder", () => {
    expect(instrumentFolders(["Clarinet 1", "Clarinet 2", "Bass Clarinet"])).toEqual(["Clarinet", "Clarinet", null]);
  });
  // the same as test_a_folder_for_each_section in tests/test_splits.py
  it("puts parts in their section's folder", () => {
    const names = ["Conductor", "Piccolo", "Flute 1", "Oboe", "Bass Clarinet", "Alto Saxophone 1", "Cornet", "Trumpet 2",
      "Horn in E♭", "Trombone 1 & 2", "Euphonium T.C.", "Tuba", "Electric Bass", "Snare Drum", "Mallets",
      "Kazoo 1", "Kazoo 2"];
    expect(sectionFolders(names)).toEqual([
      null, "Flutes", "Flutes", "Double Reeds", "Clarinets", "Saxophones", "Trumpets", "Trumpets", "Horns",
      "Low Brass", "Low Brass", "Low Brass", "Rhythm Section", "Percussion", "Mallets", "Kazoo", "Kazoo"]);
    const segments = [seg("Flute", 1, 1, false, "low brass"), seg("Trumpet 1", 2, 2), seg("Tuba", 3, 3)];
    expect(previewFiles(segments, false, true).map((f) => f.folder)).toEqual(["low brass", "Trumpets", "low brass"]);
    expect(previewFiles(segments, true, true).map((f) => f.folder)).toEqual([null, null, null]);
  });
  it("numbers parts in another key or clef on their own", () => {
    expect(numberParts(["Horn in F", "Horn in F 2", "Horn in E♭"])).toEqual(["Horn in F 1", "Horn in F 2", "Horn in E♭"]);
    expect(numberParts(["Euphonium T.C.", "Euphonium B.C."])).toEqual(["Euphonium T.C.", "Euphonium B.C."]);
  });
  it("counts shared and solo parts as numbered", () => {
    expect(numberParts(["Horn 1 & 2", "Horn"])).toEqual(["Horn 1 & 2", "Horn 3"]);
    expect(numberParts(["Clarinet Solo", "Clarinet"])).toEqual(["Clarinet Solo", "Clarinet 1"]);
  });
  it("keeps flat signs, which match b", () => {
    expect(cleanName("Horn in E♭")).toBe("Horn in E♭");
    expect(nameKey("Horn in E♭")).toBe(nameKey("horn in Eb"));
    const files = previewFiles(fromProposal([seg("Horn in E♭", 1, 1), seg("Horn in Eb", 2, 2)]));
    expect(files).toEqual([{ name: "Horn in E♭", folder: null, pages: [1, 2], copies: 1 }]);
  });
  it("leaves single parts alone", () => {
    expect(numberParts(["Flute", "Tuba", "Horn 2"])).toEqual(["Flute", "Tuba", "Horn 2"]);
  });
  it("gives the part without a number the lowest free one", () => {
    expect(numberParts(["Trumpet", "Trumpet 2"])).toEqual(["Trumpet 1", "Trumpet 2"]);
    expect(numberParts(["Trumpet 1", "Trumpet", "Trumpet 3"])).toEqual(["Trumpet 1", "Trumpet 2", "Trumpet 3"]);
    expect(numberParts(["Horn 1", "Horn 2", "Horn"])).toEqual(["Horn 1", "Horn 2", "Horn 3"]);
  });
  it("matches instruments ignoring case, and only whole names", () => {
    expect(numberParts(["clarinet", "Clarinet 2"])).toEqual(["clarinet 1", "Clarinet 2"]);
    expect(numberParts(["Clarinet", "Bass Clarinet 2"])).toEqual(["Clarinet", "Bass Clarinet 2"]);
  });
  it("makes folders only for instruments with several parts", () => {
    expect(instrumentFolders(["Trumpet 1", "Flute", "trumpet 2", "Horn 2"])).toEqual(["Trumpet", null, "Trumpet", null]);
    expect(instrumentFolders([])).toEqual([]);
  });
});

// the same rules as in tests/test_copies.py, so the preview matches what is saved
describe("copies of a part", () => {
  const copy = (name, first, last) => ({ ...seg(name, first, last), copy: true });
  const files = (segments) => previewFiles(segments).map((f) => [f.name, f.pages, f.copies]);
  const SCORE = fromProposal([seg("Flute", 1, 2), copy("Flute", 3, 4), copy("flute", 5, 6), seg("Tuba", 7, 7)]);

  it("saves one and counts the rest", () => {
    expect(files(SCORE)).toEqual([["Flute", [1, 2], 3], ["Tuba", [7], 1]]);
    expect(copyNumbers(SCORE)).toEqual([null, 2, 3, null]);
    expect(plain(SCORE).map((s) => s.copy)).toEqual([undefined, true, true, undefined]);
  });

  it("counts a part saved from two places once for each copy", () => {
    expect(files(fromProposal([seg("Tuba", 1, 1), copy("Tuba", 2, 2), seg("Tuba", 3, 3), copy("Tuba", 4, 4)])))
      .toEqual([["Tuba", [1, 3], 2]]);
  });

  it("makes the first copy the part when no other is left, so nothing is lost", () => {
    expect(files(rename(SCORE, 0, "Oboe"))).toEqual([["Oboe", [1, 2], 1], ["Flute", [3, 4], 2], ["Tuba", [7], 1]]);
    expect(copyNumbers(setSkip(SCORE, 0, true))).toEqual([null, null, 2, null]);
  });

  it("marks and unmarks a copy by hand; one with no name takes the name above it", () => {
    const split = splitAt(fromProposal([seg("Flute", 1, 4), seg("Tuba", 5, 5)]), 3);
    expect([0, 1, 2].map((i) => canBeCopy(split, i))).toEqual([false, true, false]);
    expect(canBeCopy(SCORE, 0)).toBe(false); // the one that is saved
    expect(files(setCopy(split, 1, true))).toEqual([["Flute", [1, 2], 2], ["Tuba", [5], 1]]);
    expect(files(setCopy(SCORE, 1, false))[0]).toEqual(["Flute", [1, 2, 3, 4], 2]);
  });

  it("never loses a saved part by joining it with a copy", () => {
    expect(files(joinWithNext(SCORE, 2))).toEqual([["Flute", [1, 2], 2], ["Tuba", [5, 6, 7], 1]]);
  });

  it("compares the counts with the publisher's list", () => {
    const listed = { page: 2, counts: { Flute: 4, Tuba: 1, Oboe: 2 } };
    expect(copiesUnlike(listed, previewFiles(SCORE))).toEqual([{ name: "Flute", listed: 4, found: 3 }]);
    expect(copiesUnlike(null, previewFiles(SCORE))).toEqual([]);
  });
});

describe("validate", () => {
  it("accepts the proposal", () => {
    expect(validate(fromProposal(PROPOSAL))).toEqual([]);
  });
  it("needs a name for every part that is saved", () => {
    const segments = rename(fromProposal(PROPOSAL), 2, "  ?? ");
    expect(validate(segments)).toEqual([
      { segment: 2, message: "Give this part a name, or choose not to save its pages." },
    ]);
    expect(validate(setSkip(segments, 2, true))).toEqual([]);
  });
  it("needs at least one part saved", () => {
    expect(validate(fromProposal([seg("Cover", 1, 3, true)]))).toEqual([
      { segment: null, message: "Choose at least one part to save." },
    ]);
  });
});

describe("isChanged", () => {
  it("compares what would be saved, not ids", () => {
    const original = fromProposal(PROPOSAL);
    expect(isChanged(fromProposal(PROPOSAL), original)).toBe(false);
    expect(isChanged(rename(original, 1, "Piccolo"), original)).toBe(true);
    expect(isChanged(moveBoundary(original, 2, 5), original)).toBe(true);
  });
});

describe("segmentColours", () => {
  it("gives parts with the same name the same colour, and skipped parts none", () => {
    const colours = segmentColours(fromProposal([
      seg("Cover", 1, 1, true), seg("Tuba", 2, 2), seg("Horn", 3, 3), seg("tuba", 4, 4),
    ]));
    expect(colours[0]).toBeNull();
    expect(colours[1]).toBe(colours[3]);
    expect(colours[1]).not.toBe(colours[2]);
  });
});

describe("segmentIndexForPage", () => {
  it("finds the part a page is in", () => {
    const segments = fromProposal(PROPOSAL);
    expect(segmentIndexForPage(segments, 1)).toBe(0);
    expect(segmentIndexForPage(segments, 8)).toBe(3);
    expect(segmentIndexForPage(segments, 13)).toBe(-1);
  });
});

describe("formatPages", () => {
  it("writes page runs", () => {
    expect(formatPages([4])).toBe("page 4");
    expect(formatPages([2, 3])).toBe("pages 2–3");
    expect(formatPages([1, 2, 3, 6, 8, 9])).toBe("pages 1–3, 6, 8–9");
    expect(formatPages([])).toBe("no pages");
  });
});

describe("guessPartName", () => {
  it("finds a part number after the instrument and key", () => {
    expect(guessPartName("Trumpet", ["Trumpet in Bb 2"])).toBe("Trumpet 2");
    expect(guessPartName("Trumpet", ["TRUMPET IN B♭ 3"])).toBe("Trumpet 3");
    expect(guessPartName("French Horn", ["French Horn in F 1"])).toBe("French Horn 1"); // a name the server knows
    expect(guessPartName("Clarinet", ["Clarinet 2"])).toBe("Clarinet 2");
    expect(guessPartName("Trombone", ["Trombone II"])).toBe("Trombone 2");
    expect(guessPartName("Horn", ["Horn2"])).toBe("Horn 2");
  });
  it("finds the number after a singular or plural name", () => {
    expect(guessPartName("Cymbals", ["Cymbal 1"])).toBe("Cymbals 1");
    expect(guessPartName("Mallets", ["Mallet Percussion 2"])).toBe("Mallets 2");
    expect(guessPartName("Mallets", ["Mallets II"])).toBe("Mallets 2");
    expect(guessPartName("Bass", ["Basses 2"])).toBe("Bass 2");
  });
  it("finds the number after optional or opt.", () => {
    expect(guessPartName("Electric Bass", ["Electric Bass (optional) 1"])).toBe("Electric Bass 1");
    expect(guessPartName("Bass", ["Bass opt. 2"])).toBe("Bass 2");
    expect(guessPartName("Electric Bass", ["Electric Bass (optional)"])).toBe("Electric Bass");
  });
  it("does not find the name inside a longer word", () => {
    expect(guessPartName("Bass", ["Contrabass 2"])).toBe("Bass");
    expect(guessPartName("Horn", ["Flugelhorn 2", "Horn 3"])).toBe("Horn 3");
  });
  it("writes numbers without leading zeros, and 0 is not a part number", () => {
    expect(guessPartName("Clarinet", ["Bb Clarinet 01"])).toBe("Clarinet 1");
    expect(guessPartName("Horn", ["Horn 0"])).toBe("Horn");
  });
  it("ignores a page number after a dash", () => {
    expect(guessPartName("Trumpet", ["Trumpet in Bb 1 - 2"])).toBe("Trumpet 1");
    expect(guessPartName("Tuba", ["Tuba - 2"])).toBe("Tuba");
  });
  it("keeps the name when there is no number", () => {
    expect(guessPartName("Tuba", ["Tuba"])).toBe("Tuba");
    expect(guessPartName("Flute", ["Clarinet 2"])).toBe("Flute");
    expect(guessPartName("Flute")).toBe("Flute");
    expect(guessPartName("", ["Tuba 2"])).toBe("");
  });
  // the same cases as PartNumberTest in tests/test_pdf_page_titles.py
  it("ignores a bass clef read as 9, unless 8 numbered parts came before", () => {
    expect(guessPartName("Tuba", ["Tuba 9"])).toBe("Tuba");
    expect(guessPartName("Trombone", ["3rd Trombone 9:"])).toBe("Trombone 3");
    expect(guessPartName("Trombone", ["Trombone 9:"], 7)).toBe("Trombone");
    expect(guessPartName("Trombone", ["Trombone 9:"], 8)).toBe("Trombone 9");
    expect(guessPartName("Horn", ["Horn 8 & 9"], 7)).toBe("Horn 8");
  });
  it("finds a number written before the name", () => {
    expect(guessPartName("Clarinet", ["1st Bb CLARINET"])).toBe("Clarinet 1");
    expect(guessPartName("Clarinet", ["2d Bb CLARINET"])).toBe("Clarinet 2");
    expect(guessPartName("Trombone", ["3d TROMBONE"])).toBe("Trombone 3");
    expect(guessPartName("Cornet", ["Ist Bb Cornet"])).toBe("Cornet 1");
    expect(guessPartName("Cornet", ["Second Cornet"])).toBe("Cornet 2");
    expect(guessPartName("Clarinet", ["SOLO Bb CLARINET"])).toBe("Clarinet Solo");
    expect(guessPartName("Clarinet", ["Solo or1 Bb Clarinet"])).toBe("Clarinet Solo");
  });
  it("names shared parts", () => {
    expect(guessPartName("Trombone", ["1st & 2d TROMBONES"])).toBe("Trombone 1 & 2");
    expect(guessPartName("Horn", ["Horn in F 3 & 4"])).toBe("Horn 3 & 4");
  });
  it("ignores numbers inside words", () => {
    expect(guessPartName("Cornet", ["21st Cornet"])).toBe("Cornet");
    expect(guessPartName("Horn", ["Flugelhorn 2"])).toBe("Horn");
  });
  // the same rules as KeysTest, ClefsTest and FamiliesAndTypesTest in tests/test_pdf_page_titles.py
  it("tells bass clarinet from clarinet", () => {
    expect(guessPartName("Clarinet", ["Bass Clarinet 2", "Clarinet 3"])).toBe("Clarinet 3");
    expect(guessPartName("Clarinet", ["Bass Clarinet 2"])).toBe("Clarinet");
    expect(guessPartName("Bass Clarinet", ["Bass Clarinet in Bb 2"])).toBe("Bass Clarinet 2");
  });
  it("names a key that is not the instrument's usual one", () => {
    expect(guessPartName("Horn", ["Horn in Eb"])).toBe("Horn in E♭");
    expect(guessPartName("Horn", ["E flat Horn 2"])).toBe("Horn in E♭ 2");
    expect(guessPartName("Horn", ["Horn in F 2"])).toBe("Horn 2");
    expect(guessPartName("Trumpet", ["B> Trumpet 2"])).toBe("Trumpet 2");
    expect(guessPartName("Cornet", ["Solo B Cornet"])).toBe("Cornet Solo");
  });
  it("keeps naming the key when the part it was split from does", () => {
    expect(guessPartName("Horn in E♭", ["Horn in F 2"])).toBe("Horn in F 2");
    expect(guessPartName("Horn in E♭", ["Horn 2"])).toBe("Horn in E♭ 2");
    expect(guessPartName("Horn in E♭", ["Allegro"])).toBe("Horn in E♭");
  });
  it("names the clef of euphonium parts in treble clef", () => {
    expect(guessPartName("Euphonium", ["Euphonium T.C."])).toBe("Euphonium T.C.");
    expect(guessPartName("Euphonium", ["Euphonium (Treble Clef) 2"])).toBe("Euphonium T.C. 2");
    expect(guessPartName("Euphonium", ["EUPHONIUM &"])).toBe("Euphonium T.C.");
    expect(guessPartName("Euphonium", ["Euphonium B.C."])).toBe("Euphonium");
    expect(guessPartName("Euphonium T.C.", ["Euphonium B.C."])).toBe("Euphonium B.C.");
    expect(guessPartName("Euphonium T.C.", ["Euphonium 9:"])).toBe("Euphonium B.C.");
    expect(guessPartName("Horn", ["Horn T.C."])).toBe("Horn");
  });
  it("finds names the server knows by another name", () => {
    expect(guessPartName("Horn", ["French Horn in F 1"])).toBe("Horn 1");
    expect(guessPartName("Alto Saxophone", ["E> Alto", "Saxophone"])).toBe("Alto Saxophone");
    expect(guessPartName("Alto Saxophone", ["1st Eb Alto Sax"])).toBe("Alto Saxophone 1");
  });
});
