import { PDFDocument } from "pdf-lib";
import { describe, expect, it, vi } from "vitest";
import { fileName, getAll, joinPdfs } from "./printSet";

// a PDF whose pages have these widths, so they can be told apart
const pdf = async (name, ...widths) => {
  const doc = await PDFDocument.create();
  widths.forEach((w) => doc.addPage([w, 500]));
  return { name, blob: new Blob([await doc.save()]) };
};
const widths = async ({ blob }) => (await PDFDocument.load(await blob.arrayBuffer())).getPages().map((p) => p.getWidth());

describe("joinPdfs", () => {
  it("keeps every page, in order", async () => {
    const joined = await joinPdfs([await pdf("A", 100), await pdf("B", 200, 210), await pdf("C", 300)]);
    expect(await widths(joined)).toEqual([100, 200, 210, 300]);
    expect(joined.pages).toBe(4);
  });

  it("adds a blank page after an odd number of pages, but not at the end", async () => {
    const files = [await pdf("A", 100), await pdf("B", 200, 210), await pdf("C", 300)];
    expect(await widths(await joinPdfs(files, { newSheet: true }))).toEqual([100, 100, 200, 210, 300]);
  });

  it("names the file that can't be read", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    await expect(joinPdfs([await pdf("A", 100), { name: "Carol", blob: new Blob(["no"]) }])).rejects.toThrow(/“Carol” can't/);
  });
});

describe("getAll", () => {
  it("gets a few at once, keeps the order, and says how far it has got", async () => {
    let now = 0;
    let most = 0;
    const progress = [];
    const got = await getAll([5, 1, 4, 2, 3], async (n) => {
      most = Math.max(most, ++now);
      await new Promise((done) => setTimeout(done, n));
      now--;
      return n * 10;
    }, { atOnce: 2, onProgress: (n) => progress.push(n) });
    expect([got, most, progress]).toEqual([[50, 10, 40, 20, 30], 2, [1, 2, 3, 4, 5]]);
  });

  it("stops asking once one fails", async () => {
    const get = vi.fn(async (n) => {
      if (n === 1) throw new Error("no");
      await new Promise((done) => setTimeout(done, 5));
    });
    await expect(getAll([1, 2, 3, 4, 5], get, { atOnce: 2 })).rejects.toThrow("no");
    await new Promise((done) => setTimeout(done, 20));
    expect(get).toHaveBeenCalledTimes(2);
  });
});

it("makes names that any computer accepts", () => {
  expect(fileName('What? A "Carol" / Part: 1')).toBe("What A Carol Part 1.pdf");
  expect(fileName("??")).toBe("Parts.pdf");
});
