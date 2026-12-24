import { describe, expect, it } from "vitest";
import { partInstrument, suggestInstruments } from "./sectionModel";

describe("suggestInstruments", () => {
  it("fills in a section from its name", () => {
    expect(suggestInstruments("Trumpets")).toEqual(["Trumpet", "Piccolo Trumpet"]);
    expect(suggestInstruments("clarinets")).toContain("Bass Clarinet");
    expect(suggestInstruments("Low Brass")).toEqual(expect.arrayContaining(["Trombone", "Euphonium", "Tuba"]));
    expect(suggestInstruments("Low Brass")).not.toContain("Trumpet");
    expect(suggestInstruments("French Horns")).toEqual(["Horn"]);
    expect(suggestInstruments("Bass Clarinet")).toEqual(["Bass Clarinet"]);
    expect(suggestInstruments("Conductors")).toContain("Full score");
  });

  it("suggests nothing for a name it doesn't know", () => {
    expect(suggestInstruments("The Tuesday lot")).toEqual([]);
    expect(suggestInstruments("")).toEqual([]);
  });
});

describe("partInstrument", () => {
  it("drops the number, key and clef, and other spellings", () => {
    expect(["Trumpet 2", "Horn in E♭ 1", "French Horn 2", "Euphonium T.C.", "Kazoo 3"].map(partInstrument))
      .toEqual(["Trumpet", "Horn", "Horn", "Euphonium", "Kazoo"]);
  });
});
