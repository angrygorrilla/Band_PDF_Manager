import { describe, expect, it } from "vitest";
import { partLabel } from "./partLabel";

describe("partLabel", () => {
  it("drops the score's name and .pdf", () => {
    expect(partLabel("Humoreske - Horn 1.pdf", "Humoreske")).toBe("Horn 1");
  });
  it("keeps a name that doesn't start with the score's", () => {
    expect(partLabel("Something else.pdf", "Humoreske")).toBe("Something else");
    expect(partLabel("Humoreske Tuba.pdf", "Humoreske")).toBe("Humoreske Tuba");
  });
  it("handles a score name with a dash in it", () => {
    expect(partLabel("Tune - Live - Tuba.pdf", "Tune - Live")).toBe("Tuba");
  });
});
