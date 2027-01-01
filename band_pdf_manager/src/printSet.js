// Puts several PDFs together as one, in order, for printing in one go.
// files: [{name, blob}]. newSheet: start each on a new sheet of paper when printed double-sided, by adding a blank
// page after any with an odd number of pages. Returns {blob, pages}
export async function joinPdfs(files, { newSheet = false } = {}) {
  const { PDFDocument } = await import("pdf-lib"); // large, and needed only here
  const all = await PDFDocument.create();
  for (const [i, { name, blob }] of files.entries()) {
    let pages;
    try {
      const source = await PDFDocument.load(await blob.arrayBuffer());
      pages = await all.copyPages(source, source.getPageIndices());
    } catch (e) {
      console.error("Could not read a PDF", e);
      throw new Error(`“${name}” can't be put together with the others. Untick it, and download it by itself.`);
    }
    pages.forEach((page) => all.addPage(page));
    if (newSheet && pages.length % 2 === 1 && i < files.length - 1) {
      all.addPage([pages.at(-1).getWidth(), pages.at(-1).getHeight()]);
    }
  }
  return { blob: new Blob([await all.save()], { type: "application/pdf" }), pages: all.getPageCount() };
}

// run get(item) for each item, a few at once; returns the results in the items' order. Stops at the first failure
export async function getAll(items, get, { atOnce = 4, onProgress } = {}) {
  const results = new Array(items.length);
  let next = 0;
  let done = 0;
  let failed = false;
  const worker = async () => {
    while (next < items.length && !failed) {
      const i = next++;
      try {
        results[i] = await get(items[i]);
      } catch (e) {
        failed = true;
        throw e;
      }
      onProgress?.(++done);
    }
  };
  await Promise.all(Array.from({ length: Math.min(atOnce, items.length) }, worker));
  return results;
}

// a name any computer accepts for a file
export const fileName = (name) => `${name.replace(/[\\/:*?"<>|]+/g, " ").replace(/\s+/g, " ").trim().slice(0, 120) || "Parts"}.pdf`;

export function saveAs(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}
