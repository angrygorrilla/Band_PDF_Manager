// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import ReviewSplit, { ROW_HEIGHT } from "./ReviewSplit";

// jsdom has no PointerEvent; a MouseEvent with a pointerId is enough here
if (typeof window.PointerEvent === "undefined") {
  window.PointerEvent = class PointerEvent extends MouseEvent {
    constructor(type, init = {}) {
      super(type, init);
      this.pointerId = init.pointerId;
    }
  };
}

const api = { json: vi.fn(), blob: vi.fn() };
vi.mock("../useApi", () => ({ useApi: () => api }));

const SPLIT = {
  job: { id: "job1", title: "Hands of Mercy", status: "review", expires_at: "2026-12-20T00:00:00+00:00" },
  page_count: 6,
  proposed_split: {
    page_count: 6,
    segments: [
      { name: "Unlabelled pages", first: 1, last: 1, skip: true },
      { name: "Flute", first: 2, last: 3, skip: false },
      { name: "Trumpet", first: 4, last: 6, skip: false },
    ],
  },
  ocr_text_per_page: [[], ["Flute"], [], ["Trumpet in Bb 1"], [], ["Trumpet in Bb 2"]],
};

function renderReview(props = {}) {
  const handlers = { onClose: vi.fn(), onSaved: vi.fn(), onCancelled: vi.fn(), ...props };
  render(<ReviewSplit jobId="job1" {...handlers} />);
  return handlers;
}

const files = () => within(screen.getByRole("region", { name: "Files that will be saved" }))
  .getAllByRole("listitem").map((li) => li.textContent);
const saveButton = () => screen.getByRole("button", { name: /^Save .* to Google Drive$/ });

beforeEach(() => {
  api.json.mockImplementation(async (path, options = {}) => {
    if (path === "/jobs/job1/split" && !options.method) return structuredClone(SPLIT);
    if (path === "/jobs/job1/split" && options.method === "PUT") return { id: "job1", status: "splitting" };
    if (path === "/jobs/job1" && options.method === "DELETE") return { id: "job1", status: "cancelled" };
    throw new Error(`unexpected call ${options.method ?? "GET"} ${path}`);
  });
  api.blob.mockResolvedValue(new Blob(["png"], { type: "image/png" }));
  URL.createObjectURL = vi.fn(() => "blob:page");
  URL.revokeObjectURL = vi.fn();
  vi.spyOn(window, "confirm").mockReturnValue(true);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("ReviewSplit", () => {
  it("shows the proposal and the files it will save", async () => {
    renderReview();
    expect(await screen.findByRole("heading", { name: "Hands of Mercy" })).toBeTruthy();
    expect(screen.getByText(/6 pages\. The scan found 2 instruments/)).toBeTruthy();
    expect(files()).toEqual(["Hands of Mercy - Flute.pdfpages 2–3", "Hands of Mercy - Trumpet.pdfpages 4–6"]);
    expect(screen.getByText(/Not saved: page 1\./)).toBeTruthy();
    expect(saveButton().textContent).toBe("Save 2 parts to Google Drive");
    expect(screen.getByRole("button", { name: "Undo my changes" }).disabled).toBe(true);
  });

  it("says when a numbered part seems to be missing, and still lets it be saved", async () => {
    renderReview();
    const name = await screen.findByLabelText("Name of part 3");
    expect(screen.queryByRole("status")).toBeNull();
    fireEvent.change(name, { target: { value: "Trumpet 2" } });
    expect(screen.getByRole("status").textContent).toMatch(/^No Trumpet 1 found/);
    expect(saveButton().disabled).toBe(false);
  });

  it("loads page images with the token and shows them", async () => {
    renderReview();
    await screen.findByRole("heading", { name: "Hands of Mercy" });
    await waitFor(() => expect(screen.getAllByRole("img")).toHaveLength(6));
    expect(api.blob).toHaveBeenCalledWith("/jobs/job1/pages/1.png");
    expect(screen.getByRole("img", { name: "Page 3" }).getAttribute("src")).toBe("blob:page");
  });

  it("moves where a part starts with the arrow keys", async () => {
    renderReview();
    const dot = await screen.findByRole("slider", { name: "Start of Trumpet" });
    expect(dot.getAttribute("aria-valuenow")).toBe("4");
    fireEvent.keyDown(dot, { key: "ArrowUp" });
    expect(screen.getByRole("slider", { name: "Start of Trumpet" }).getAttribute("aria-valuenow")).toBe("3");
    expect(files()).toEqual(["Hands of Mercy - Flute.pdfpage 2", "Hands of Mercy - Trumpet.pdfpages 3–6"]);
    // a part keeps at least one page
    fireEvent.keyDown(dot, { key: "ArrowUp" });
    expect(dot.getAttribute("aria-valuenow")).toBe("3");
  });

  it("moves where a part starts by dragging its dot", async () => {
    renderReview();
    const dot = await screen.findByRole("slider", { name: "Start of Flute" });
    const content = dot.closest(".pages");
    content.getBoundingClientRect = () => ({ top: 0, bottom: 6 * ROW_HEIGHT, left: 0, right: 500 });
    content.parentElement.getBoundingClientRect = () => ({ top: -1000, bottom: 5000, left: 0, right: 500 });
    fireEvent.pointerDown(dot, { button: 0, pointerId: 1, clientY: ROW_HEIGHT + 36 });
    fireEvent.pointerMove(dot, { pointerId: 1, clientY: 2 * ROW_HEIGHT + 40 }); // over page 3
    fireEvent.pointerUp(dot, { pointerId: 1 });
    expect(dot.getAttribute("aria-valuenow")).toBe("3");
    // moving after the pointer is released does nothing
    fireEvent.pointerMove(dot, { pointerId: 1, clientY: 0 });
    expect(dot.getAttribute("aria-valuenow")).toBe("3");
    expect(screen.getByText(/Not saved: pages 1–2\./)).toBeTruthy();
  });

  it("starts a new part at a page, guessing its number from the scan", async () => {
    renderReview();
    await screen.findByRole("heading", { name: "Hands of Mercy" });
    const buttons = screen.getAllByRole("button", { name: "Start a new part here" });
    // pages 3, 5 and 6 are not the first page of a part
    expect(buttons).toHaveLength(3);
    fireEvent.click(buttons[2]); // page 6, where the scan read "Trumpet in Bb 2"
    expect(screen.getByLabelText("Name of part 4").value).toBe("Trumpet 2");
    // the part it came from is numbered from its own first page, where the scan read "Trumpet in Bb 1"
    expect(screen.getByLabelText("Name of part 3").value).toBe("Trumpet 1");
    expect(files()).toEqual([
      "Hands of Mercy - Flute.pdfpages 2–3",
      "Trumpet › Hands of Mercy - Trumpet 1.pdfpages 4–5",
      "Trumpet › Hands of Mercy - Trumpet 2.pdfpage 6",
    ]);
  });

  it("calls a new part Conductor at a page the scan read as a full score", async () => {
    api.json.mockImplementation(async () => ({ ...structuredClone(SPLIT), conductor_pages: [6] }));
    renderReview();
    await screen.findByRole("heading", { name: "Hands of Mercy" });
    fireEvent.click(screen.getAllByRole("button", { name: "Start a new part here" })[2]); // page 6
    expect(screen.getByLabelText("Name of part 4").value).toBe("Conductor");
    expect(screen.getByLabelText("Name of part 3").value).toBe("Trumpet"); // not numbered: it is the only trumpet part
  });

  it("splits a part in two from its card", async () => {
    renderReview();
    await screen.findByRole("heading", { name: "Hands of Mercy" });
    const trumpet = screen.getByLabelText("Name of part 3").closest(".part"); // Trumpet, pages 4-6
    fireEvent.click(within(trumpet).getByRole("button", { name: "Split this part in two" }));
    // split at page 6; the scan read "Trumpet in Bb 2" there
    expect(files()).toEqual([
      "Hands of Mercy - Flute.pdfpages 2–3",
      "Trumpet › Hands of Mercy - Trumpet 1.pdfpages 4–5",
      "Trumpet › Hands of Mercy - Trumpet 2.pdfpage 6",
    ]);
    // the new part is selected; it has one page, so it can't be split again
    const second = screen.getByLabelText("Name of part 4").closest(".part");
    expect(second.classList.contains("selected")).toBe(true);
    expect(within(second).queryByRole("button", { name: "Split this part in two" })).toBeNull();
  });

  it("needs a name before saving, and joins parts with the same name", async () => {
    renderReview();
    await screen.findByRole("heading", { name: "Hands of Mercy" });
    fireEvent.click(screen.getAllByRole("button", { name: "Start a new part here" })[0]); // page 3, no number
    const name = screen.getByLabelText("Name of part 3");
    expect(name.value).toBe("");
    expect(saveButton().disabled).toBe(true);
    expect(screen.getByText("Give this part a name, or choose not to save its pages.")).toBeTruthy();

    fireEvent.change(name, { target: { value: "flute" } });
    expect(saveButton().disabled).toBe(false);
    expect(files()[0]).toBe("Hands of Mercy - Flute.pdfpages 2–3");
  });

  it("saves the edited split", async () => {
    const { onSaved } = renderReview();
    await screen.findByRole("heading", { name: "Hands of Mercy" });
    fireEvent.change(screen.getByLabelText("Name of part 3"), { target: { value: "Trumpet 1" } });
    fireEvent.click(screen.getByRole("button", { name: "Save these pages" }));
    fireEvent.click(saveButton());
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith({ id: "job1", status: "splitting" }));
    expect(api.json).toHaveBeenCalledWith("/jobs/job1/split", {
      method: "PUT",
      body: {
        segments: [
          { name: "Unlabelled pages", first: 1, last: 1, skip: false, folder: null },
          { name: "Flute", first: 2, last: 3, skip: false, folder: null },
          { name: "Trumpet 1", first: 4, last: 6, skip: false, folder: null },
        ],
        flat: false,
      },
    });
  });

  const saved = () => api.json.mock.calls.find(([, options]) => options?.method === "PUT")[1].body;

  it("renames the piece, and every file with it", async () => {
    renderReview();
    const name = await screen.findByLabelText("Name of the piece");
    expect(name.value).toBe("Hands of Mercy");
    fireEvent.change(name, { target: { value: "" } });
    expect(screen.getByRole("alert").textContent).toBe("Give the piece a name.");
    expect(saveButton().disabled).toBe(true);

    fireEvent.change(name, { target: { value: " Sing,  Sing! " } });
    expect(screen.getByRole("heading", { name: "Sing, Sing!" })).toBeTruthy();
    expect(files()).toEqual(["Sing, Sing! - Flute.pdfpages 2–3", "Sing, Sing! - Trumpet.pdfpages 4–6"]);
    fireEvent.click(saveButton());
    await waitFor(() => expect(saved().title).toBe("Sing, Sing!"));
  });

  it("saves one of each part's copies, and says where the parts list differs", async () => {
    const split = structuredClone(SPLIT);
    split.proposed_split.segments = [
      { name: "Flute", first: 1, last: 2, skip: false }, { name: "Flute", first: 3, last: 4, skip: false, copy: true },
      { name: "Tuba", first: 5, last: 6, skip: false },
    ];
    split.proposed_split.listed = { page: 1, counts: { Flute: 3, Tuba: 1 } };
    api.json.mockResolvedValueOnce(split);
    renderReview();
    const card = (await screen.findByLabelText("Name of part 2")).closest(".part");
    expect(card.textContent).toContain("copy 2 of this part, not saved again");
    expect(within(card).queryByRole("button", { name: "Add to a folder" })).toBeNull();
    expect(files()).toEqual(["Hands of Mercy - Flute.pdfpages 1–2 · 2 copies", "Hands of Mercy - Tuba.pdfpages 5–6"]);
    expect(screen.getByRole("status").textContent).toContain("page 1 gives other numbers of copies: Flute (3 listed, 2 found)");

    fireEvent.click(within(card).getByRole("button", { name: "Not a copy" }));
    expect(files()[0]).toBe("Hands of Mercy - Flute.pdfpages 1–4");
    expect(screen.getByRole("status").textContent).toContain("only one of each was found");
    fireEvent.click(within(card).getByRole("button", { name: "This is another copy" }));
    fireEvent.click(saveButton());
    await waitFor(() => expect(saved().segments.map((s) => !!s.copy)).toEqual([false, true, false]));
  });

  it("puts each section's parts in a folder, unless they are all in one", async () => {
    const split = structuredClone(SPLIT);
    split.proposed_split.sections = true;
    api.json.mockImplementation(async () => split);
    renderReview();
    await screen.findByRole("heading", { name: "Hands of Mercy" });
    expect(files()).toEqual(["Flutes › Hands of Mercy - Flute.pdfpages 2–3", "Trumpets › Hands of Mercy - Trumpet.pdfpages 4–6"]);
    expect(screen.getByText(/Each section of the band gets a folder/)).toBeTruthy();
    fireEvent.click(screen.getByLabelText("Put every file in one folder"));
    expect(files()).toEqual(["Hands of Mercy - Flute.pdfpages 2–3", "Hands of Mercy - Trumpet.pdfpages 4–6"]);
  });

  it("puts every file in one folder", async () => {
    renderReview();
    fireEvent.change(await screen.findByLabelText("Name of part 2"), { target: { value: "Trumpet 1" } });
    fireEvent.change(screen.getByLabelText("Name of part 3"), { target: { value: "Trumpet 2" } });
    expect(files()[0]).toBe("Trumpet › Hands of Mercy - Trumpet 1.pdfpages 2–3");
    fireEvent.click(screen.getByLabelText("Put every file in one folder"));
    expect(files()[0]).toBe("Hands of Mercy - Trumpet 1.pdfpages 2–3");
    expect(screen.queryByRole("button", { name: "Add to a folder" })).toBeNull();
    fireEvent.click(saveButton());
    await waitFor(() => expect(saved().flat).toBe(true));
    expect(saved()).not.toHaveProperty("title"); // it was not renamed
  });

  it("undoes a new name and the one folder too", async () => {
    renderReview();
    const name = await screen.findByLabelText("Name of the piece");
    fireEvent.change(name, { target: { value: "Carol" } });
    fireEvent.click(screen.getByLabelText("Put every file in one folder"));
    fireEvent.click(screen.getByRole("button", { name: "Undo my changes" }));
    expect([name.value, screen.getByLabelText("Put every file in one folder").checked]).toEqual(["Hands of Mercy", false]);
    expect(screen.getByRole("button", { name: "Undo my changes" }).disabled).toBe(true);
  });

  describe("Add to a folder", () => {
    const card = (n) => screen.getByLabelText(`Name of part ${n}`).closest(".part");
    const addToFolder = (n, name) => {
      fireEvent.click(within(card(n)).getByRole("button", { name: "Add to a folder" }));
      fireEvent.change(within(card(n)).getByLabelText("Folder name"), { target: { value: name } });
      fireEvent.click(within(card(n)).getByRole("button", { name: "Add" }));
    };

    it("puts a part in a new folder, and back in its usual one", async () => {
      renderReview();
      await screen.findByRole("heading", { name: "Hands of Mercy" });
      addToFolder(2, "Woodwinds");
      expect(screen.queryByRole("alertdialog")).toBeNull();
      expect(files()[0]).toBe("Woodwinds › Hands of Mercy - Flute.pdfpages 2–3");
      expect(within(card(2)).getByText("Woodwinds")).toBeTruthy();

      fireEvent.click(within(card(2)).getByRole("button", { name: "Use the usual folder" }));
      expect(files()[0]).toBe("Hands of Mercy - Flute.pdfpages 2–3");
      expect(within(card(2)).getByRole("button", { name: "Add to a folder" })).toBeTruthy();
    });

    it("adds a part to a folder the score already has, whatever the case", async () => {
      renderReview();
      await screen.findByRole("heading", { name: "Hands of Mercy" });
      addToFolder(2, "Woodwinds");
      addToFolder(3, "woodwinds");
      expect(files()).toEqual([
        "Woodwinds › Hands of Mercy - Flute.pdfpages 2–3",
        "Woodwinds › Hands of Mercy - Trumpet.pdfpages 4–6",
      ]);
    });

    it("asks 'Did you mean' for a name close to a folder: its button takes the folder", async () => {
      renderReview();
      await screen.findByRole("heading", { name: "Hands of Mercy" });
      addToFolder(2, "Woodwinds");
      addToFolder(3, "Woodwnds");
      const dialog = screen.getByRole("alertdialog", { name: "Did you mean “Woodwinds”?" });
      expect(dialog.textContent).toContain("already has a folder");
      expect(within(dialog).getAllByRole("button").map((b) => b.textContent)).toEqual(["Woodwinds", "Woodwnds", "Cancel"]);
      fireEvent.click(within(dialog).getByRole("button", { name: "Woodwinds" }));
      expect(screen.queryByRole("alertdialog")).toBeNull();
      expect(files()[1]).toBe("Woodwinds › Hands of Mercy - Trumpet.pdfpages 4–6");
    });

    it("asks for a name close to an instrument: the typed name's button keeps it", async () => {
      renderReview();
      await screen.findByRole("heading", { name: "Hands of Mercy" });
      addToFolder(2, "Flutte");
      const dialog = screen.getByRole("alertdialog", { name: "Did you mean “Flute”?" });
      expect(dialog.textContent).toContain("common name for a band folder");
      fireEvent.click(within(dialog).getByRole("button", { name: "Flutte" }));
      expect(files()[0]).toBe("Flutte › Hands of Mercy - Flute.pdfpages 2–3");
    });

    it("goes back to the name box on Cancel, keeping what was typed, and saves nothing", async () => {
      renderReview();
      await screen.findByRole("heading", { name: "Hands of Mercy" });
      addToFolder(2, "Flutte");
      fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Cancel" }));
      expect(screen.queryByRole("alertdialog")).toBeNull();
      expect(within(card(2)).getByLabelText("Folder name").value).toBe("Flutte");
      expect(files()[0]).toBe("Hands of Mercy - Flute.pdfpages 2–3");
      fireEvent.click(within(card(2)).getByRole("button", { name: "Cancel" }));
      expect(within(card(2)).queryByLabelText("Folder name")).toBeNull();
    });

    it("needs a folder name", async () => {
      renderReview();
      await screen.findByRole("heading", { name: "Hands of Mercy" });
      addToFolder(2, "  ");
      expect(within(card(2)).getByRole("alert").textContent).toBe("Type a name for the folder.");
    });

    it("sends the chosen folder when saving", async () => {
      const { onSaved } = renderReview();
      await screen.findByRole("heading", { name: "Hands of Mercy" });
      addToFolder(3, "Brass");
      fireEvent.click(saveButton());
      await waitFor(() => expect(onSaved).toHaveBeenCalled());
      expect(api.json.mock.calls.find(([, o]) => o?.method === "PUT")[1].body.segments[2])
        .toEqual({ name: "Trumpet", first: 4, last: 6, skip: false, folder: "Brass" });
    });
  });

  it("says when the split came from bookmarks, and can have the pages scanned instead", async () => {
    const json = api.json.getMockImplementation();
    api.json.mockImplementation(async (path, options) => {
      if (path === "/jobs/job1/scan") return { id: "job1", status: "queued" };
      if (options) return json(path, options);
      return { ...SPLIT, ocr_text_per_page: [[], [], [], [], [], []],
               proposed_split: { ...SPLIT.proposed_split, source: "bookmarks" } };
    });
    const { onSaved } = renderReview();
    expect(await screen.findByText(/The PDF's bookmarks name 2 instruments/)).toBeTruthy();
    expect(screen.queryByText(/No instrument name found/i)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Scan the pages instead" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledWith({ id: "job1", status: "queued" }));
    expect(api.json).toHaveBeenCalledWith("/jobs/job1/scan", { method: "POST" });
  });

  it("speaks of changes, not an upload, for a saved score opened again", async () => {
    api.json.mockImplementation(async () => ({
      ...SPLIT, job: { ...SPLIT.job, replaces: "job0" }, proposed_split: { ...SPLIT.proposed_split, source: "saved" },
    }));
    renderReview();
    expect(await screen.findByText(/You saved 2 instruments.*Nothing changes in Google Drive.*, these changes are dropped/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Scan the pages again" })).toBeTruthy();
    expect(screen.getByText(/Parts you don't change keep their files/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel these changes" }));
    expect(window.confirm).toHaveBeenCalledWith(expect.stringMatching(/The saved score stays as it is/));
  });

  it("shows each part's card on its first page, and moves it with the part's start", async () => {
    renderReview();
    await screen.findByRole("heading", { name: "Hands of Mercy" });
    const row = (n) => screen.getByLabelText(`Name of part ${n}`).closest(".page-row");
    expect(within(row(2)).getByText("Page 2", { selector: "strong" })).toBeTruthy();
    expect(within(row(3)).getByText("Page 4", { selector: "strong" })).toBeTruthy();
    // the other pages say which part they are in, and offer to start one
    expect(document.querySelectorAll(".page-row .part")).toHaveLength(3);
    expect(screen.getAllByRole("button", { name: "Start a new part here" })).toHaveLength(3);

    fireEvent.keyDown(screen.getByRole("slider", { name: "Start of Trumpet" }), { key: "ArrowDown" });
    expect(within(row(3)).getByText("Page 5", { selector: "strong" })).toBeTruthy();
    // the files stay on the right, outside the pages
    expect(screen.getByRole("region", { name: "Files that will be saved" }).closest(".score-pages")).toBeNull();
  });

  it("shows the server's problems next to the part", async () => {
    api.json.mockImplementation(async (path, options = {}) => {
      if (!options.method) return structuredClone(SPLIT);
      const error = new Error("The split has problems. Fix them and save again.");
      error.code = "invalid_split";
      error.body = { problems: [{ segment: 1, message: "Pages 2–3 are not in any part." }] };
      throw error;
    });
    const { onSaved } = renderReview();
    await screen.findByRole("heading", { name: "Hands of Mercy" });
    fireEvent.click(saveButton());
    expect(await screen.findByText("Pages 2–3 are not in any part.")).toBeTruthy();
    expect(screen.getByLabelText("Name of part 2").getAttribute("aria-invalid")).toBe("true");
    expect(onSaved).not.toHaveBeenCalled();
  });

  it("joins parts and undoes changes", async () => {
    renderReview();
    await screen.findByRole("heading", { name: "Hands of Mercy" });
    fireEvent.click(screen.getByRole("button", { name: "Join with part below" }));
    expect(screen.getAllByLabelText(/^Name of part/)).toHaveLength(2);
    expect(screen.getByLabelText("Name of part 1").value).toBe("Flute");
    expect(files()[0]).toBe("Hands of Mercy - Flute.pdfpages 1–3");

    fireEvent.click(screen.getByRole("button", { name: "Undo my changes" }));
    expect(screen.getAllByLabelText(/^Name of part/)).toHaveLength(3);
    expect(screen.getByRole("button", { name: "Undo my changes" }).disabled).toBe(true);
  });

  it("selects the joined part after joining with the part above", async () => {
    renderReview();
    await screen.findByRole("heading", { name: "Hands of Mercy" });
    fireEvent.click(screen.getAllByRole("button", { name: "Join with part above" })[1]); // Trumpet joins Flute
    const cards = [...document.querySelectorAll(".part")];
    expect(cards).toHaveLength(2);
    expect(cards[1].classList.contains("selected")).toBe(true);
    expect(screen.getByLabelText("Name of part 2").value).toBe("Flute");
  });

  it("counts numbered parts of one instrument once", async () => {
    const numbered = structuredClone(SPLIT);
    numbered.proposed_split.segments = [
      { name: "Trumpet 1", first: 1, last: 3, skip: false },
      { name: "Trumpet 2", first: 4, last: 6, skip: false },
    ];
    api.json.mockResolvedValueOnce(numbered);
    renderReview();
    expect(await screen.findByText(/The scan found 1 instrument\./)).toBeTruthy();
  });

  it("lets a page image that failed be loaded again", async () => {
    api.blob.mockRejectedValueOnce(new Error("network down"));
    renderReview();
    const retry = await screen.findByRole("button", { name: "Try again" });
    fireEvent.click(retry);
    await waitFor(() => expect(screen.getAllByRole("img")).toHaveLength(6));
    expect(api.blob.mock.calls.filter(([path]) => path === "/jobs/job1/pages/1.png")).toHaveLength(2);
  });

  it("cancels the upload after asking", async () => {
    const { onCancelled } = renderReview();
    await screen.findByRole("heading", { name: "Hands of Mercy" });
    window.confirm.mockReturnValueOnce(false);
    fireEvent.click(screen.getByRole("button", { name: "Cancel this upload" }));
    expect(api.json).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Cancel this upload" }));
    await waitFor(() => expect(onCancelled).toHaveBeenCalledWith({ id: "job1", status: "cancelled" }));
  });

  it("asks before leaving with unsaved changes", async () => {
    const { onClose } = renderReview();
    await screen.findByRole("heading", { name: "Hands of Mercy" });
    fireEvent.click(screen.getByRole("button", { name: "← Back to my scores" }));
    expect(window.confirm).not.toHaveBeenCalled();
    expect(onClose).toHaveBeenCalledTimes(1);

    fireEvent.change(screen.getByLabelText("Name of part 2"), { target: { value: "Piccolo" } });
    window.confirm.mockReturnValueOnce(false);
    fireEvent.click(screen.getByRole("button", { name: "← Back to my scores" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("shows why the split can't be loaded", async () => {
    api.json.mockRejectedValue(new Error("This upload is not waiting to be checked."));
    const { onClose } = renderReview();
    expect(await screen.findByRole("alert")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Back to my scores" }));
    expect(onClose).toHaveBeenCalled();
  });

  it("opens a page over the whole screen when it is clicked or tapped", async () => {
    renderReview();
    fireEvent.click(await screen.findByRole("button", { name: "Page 3" }));
    const viewer = screen.getByRole("dialog", { name: "Page 3" });
    expect(within(viewer).getByRole("img", { name: "Page 3, full screen" }).getAttribute("src")).toBe("blob:page");
    fireEvent.click(within(viewer).getByRole("button", { name: "Zoom in" }));
    expect(within(viewer).getByRole("button", { name: "Zoom out" })).toBeTruthy();
    fireEvent.click(within(viewer).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Page 3" }));
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  describe("on a phone", () => {
    beforeEach(() => {
      window.matchMedia = () => ({ matches: true, addEventListener() {}, removeEventListener() {} });
    });
    afterEach(() => {
      delete window.matchMedia;
    });

    it("puts a part's first page in its card, and shows every page once", async () => {
      renderReview();
      await waitFor(() => expect(screen.getAllByRole("img")).toHaveLength(6));
      const flute = screen.getByLabelText("Name of part 2").closest(".part"); // pages 2-3
      expect(within(flute).getByRole("img", { name: "Page 2" })).toBeTruthy();
      expect(screen.getByRole("img", { name: "Page 3" }).closest(".part")).toBeNull();
    });

    it("moves where a part starts by dragging its dot, past rows of different heights", async () => {
      // cards 300px tall, other rows their smallest (116px)
      vi.stubGlobal("ResizeObserver", class {
        constructor(callback) { this.callback = callback; }
        observe(el) {
          Object.defineProperty(el, "offsetHeight", { value: el.querySelector(".part") ? 284 : 50, configurable: true });
          this.callback();
        }
        disconnect() {}
      });
      try {
        renderReview();
        const dot = await screen.findByRole("slider", { name: "Start of Flute" });
        dot.closest(".pages").getBoundingClientRect = () => ({ top: 0 });
        window.innerHeight = 5000;
        // page 1's row is 0-300 and page 2's 300-600, so the dots of pages 2 and 3 are at 336 and 636
        fireEvent.pointerDown(dot, { button: 0, pointerId: 1, clientY: 336 });
        fireEvent.pointerMove(dot, { pointerId: 1, clientY: 480 });
        expect(dot.getAttribute("aria-valuenow")).toBe("2");
        fireEvent.pointerMove(dot, { pointerId: 1, clientY: 490 });
        expect(dot.getAttribute("aria-valuenow")).toBe("3");
        fireEvent.pointerUp(dot, { pointerId: 1 });
      } finally {
        vi.unstubAllGlobals();
      }
    });
  });
});
