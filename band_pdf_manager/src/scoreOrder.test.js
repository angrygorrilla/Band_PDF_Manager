import { describe, expect, it } from "vitest";
import { compareParts, missingParts } from "./scoreOrder";

describe("compareParts", () => {
  it("puts parts in score order", () => {
    const parts = ["Tuba", "Kazoo", "Trumpet 10", "Percussion", "Trumpet 2", "French Horn 1", "Bass Clarinet", "Clarinet 1",
      "Flute", "Clarinet Solo", "Conductor", "Accordion"];
    expect(parts.sort(compareParts)).toEqual(["Conductor", "Flute", "Clarinet Solo", "Clarinet 1", "Bass Clarinet",
      "Trumpet 2", "Trumpet 10", "French Horn 1", "Tuba", "Percussion", "Accordion", "Kazoo"]);
  });

  it("keeps an instrument's keys and clefs together", () => {
    expect(["Horn in F 2", "Horn in E♭ 2", "Horn in F 1", "Horn in E♭ 1"].sort(compareParts))
      .toEqual(["Horn in E♭ 1", "Horn in E♭ 2", "Horn in F 1", "Horn in F 2"]);
  });
});

describe("missingParts", () => {
  it("finds gaps in an instrument's numbers", () => {
    expect(missingParts(["Trumpet 1", "Trumpet 3", "Flute", "Horn 2"])).toEqual(["Trumpet 2", "Horn 1"]);
  });

  it("finds none when shared parts, keys or solos fill them", () => {
    expect(missingParts(["Trombone 1 & 2", "Trombone 3", "Clarinet Solo", "Clarinet 1", "Tuba"])).toEqual([]);
    expect(missingParts(["Horn in F 1", "Horn in F 2", "Horn in E♭ 3"])).toEqual([]);
  });
});
