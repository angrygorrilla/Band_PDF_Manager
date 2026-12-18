import { describe, expect, it } from "vitest";
import { checkFolderName, editDistance, INSTRUMENT_NAMES, slipsAllowed } from "./folderMatch";

describe("editDistance", () => {
  it("counts added, removed, changed and swapped letters", () => {
    expect(editDistance("trumpet", "trumpet")).toBe(0);
    expect(editDistance("trumpt", "trumpet")).toBe(1);
    expect(editDistance("trumpets", "trumpet")).toBe(1);
    expect(editDistance("trumpat", "trumpet")).toBe(1);
    expect(editDistance("turmpet", "trumpet")).toBe(1);
    expect(editDistance("", "abc")).toBe(3);
  });
});

describe("slipsAllowed", () => {
  it("allows more slips in longer names", () => {
    expect(slipsAllowed(3)).toBe(0);
    expect(slipsAllowed(5)).toBe(1);
    expect(slipsAllowed(8)).toBe(2);
    expect(slipsAllowed(14)).toBe(3);
  });
});

describe("checkFolderName", () => {
  it("needs a name", () => {
    expect(checkFolderName("   ")).toEqual({ kind: "empty" });
    expect(checkFolderName("%%")).toEqual({ kind: "empty" });
  });

  it("finds a folder the score already has, ignoring case, with the folder's spelling", () => {
    expect(checkFolderName(" trumpet ", ["Horn", "Trumpet"])).toEqual({ kind: "existing", name: "Trumpet" });
  });

  it("asks about a name a little different from one of the score's folders", () => {
    expect(checkFolderName("Trumpets", ["Trumpet"]))
      .toEqual({ kind: "suggest", name: "Trumpets", suggestion: "Trumpet", existing: true });
    expect(checkFolderName("Woodwnds", ["Woodwinds"]))
      .toEqual({ kind: "suggest", name: "Woodwnds", suggestion: "Woodwinds", existing: true });
  });

  it("asks about a name a little different from a common instrument", () => {
    expect(checkFolderName("Trumpt")).toEqual({ kind: "suggest", name: "Trumpt", suggestion: "Trumpet", existing: false });
    expect(checkFolderName("saxaphone").suggestion).toBe("Saxophone");
    expect(checkFolderName("Euphonum").suggestion).toBe("Euphonium");
    expect(checkFolderName("Bass Clarnet").suggestion).toBe("Bass Clarinet");
  });

  it("prefers the score's folders to instruments", () => {
    expect(checkFolderName("Trumpts", ["Trumpets"]))
      .toEqual({ kind: "suggest", name: "Trumpts", suggestion: "Trumpets", existing: true });
  });

  it("takes a section name as it is, and asks about one close to it", () => {
    expect(checkFolderName("Brass")).toEqual({ kind: "new", name: "Brass" }); // not "Bass"
    expect(checkFolderName("brass")).toEqual({ kind: "new", name: "brass" });
    expect(checkFolderName("Woodwnds")).toEqual({ kind: "suggest", name: "Woodwnds", suggestion: "Woodwinds", existing: false });
  });

  it("takes an instrument name, or another name for one, as it is", () => {
    expect(checkFolderName("Clarinets")).toEqual({ kind: "new", name: "Clarinets" });
    expect(checkFolderName("French Horn")).toEqual({ kind: "new", name: "French Horn" });
    expect(checkFolderName("Bass")).toEqual({ kind: "new", name: "Bass" });
  });

  it("makes a new folder for a name not like any other", () => {
    expect(checkFolderName("Woodwinds")).toEqual({ kind: "new", name: "Woodwinds" });
    expect(checkFolderName("Low Reeds", ["Trumpet"])).toEqual({ kind: "new", name: "Low Reeds" });
    expect(checkFolderName("Alt")).toEqual({ kind: "new", name: "Alt" }); // too short to call a slip
  });

  it("knows the instruments in instruments.json", () => {
    expect(INSTRUMENT_NAMES).toEqual(expect.arrayContaining(["Clarinet", "Bass Clarinet", "Euphonium", "Timpani"]));
  });
});
