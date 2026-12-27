// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import ImportScore from "./ImportScore";
import { pickFromDrive, pickerAvailable } from "../drivePicker";

const api = { json: vi.fn() };
vi.mock("../useApi", async (original) => ({ ...(await original()), useApi: () => api }));
vi.mock("../drivePicker", () => ({ pickFromDrive: vi.fn(), pickerAvailable: vi.fn() }));

const file = (id, folder, name, names, folders, both = names || folders, more = {}) => ({
  id, name, folder, folder_id: folder && `f-${folder}`, url: `https://drive/${id}`, problem: null,
  suggestions: { names, folders, both }, ...more,
});
const scan = {
  title: "Sleigh Ride", use: { names: true, folders: true }, empty_folders: [], not_found: 0,
  files: [
    file("a", "Trumpets", "Cornet 1.pdf", "Cornet 1", "Trumpet 1"),
    file("b", "Trumpets", "2.pdf", "", "Trumpet 2"),
    file("c", "Score", "all.pdf", "", "Full score"),
    { ...file("d", "Score", "notes.txt", "", ""), problem: "Not a PDF", suggestions: null },
  ],
};
const concerts = [{ id: "c1", name: "Christmas", score_ids: ["x"] }, { id: "c2", name: "Spring", score_ids: [] }];
const part = (name) => screen.getByLabelText(`Part in ${name}`).value;
const sent = (path) => api.json.mock.calls.filter(([p]) => p === path).map(([, o]) => o.body);

let scans, props;
beforeEach(() => {
  scans = [scan];
  props = { concerts, onConcerts: vi.fn(), onAdded: vi.fn() };
  pickerAvailable.mockReturnValue(true);
  pickFromDrive.mockResolvedValue(["a", "b", "c", "d"]);
  api.json.mockReset().mockImplementation(async (path, options) => {
    if (path === "/google/picker-token") return { access_token: "t" };
    if (path === "/import/scan") return scans.length > 1 ? scans.shift() : scans[0];
    if (path === "/import") return { job_id: "new", title: options.body.title };
    if (path === "/concerts") return { id: "c3", ...options.body };
    return { id: path.split("/")[2], name: "?", ...options.body };
  });
});
afterEach(cleanup);

const choose = async () => {
  render(<ImportScore {...props} />);
  fireEvent.click(screen.getByRole("button", { name: "Add existing score from Drive" }));
  fireEvent.click(screen.getByRole("button", { name: "Choose files in Google Drive" }));
};

describe("ImportScore", () => {
  it("is not offered without a key for the picker", () => {
    pickerAvailable.mockReturnValue(false);
    render(<ImportScore {...props} />);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("shows an example of each way, and the ticks change the parts", async () => {
    await choose();
    await screen.findByLabelText("Title");
    expect(screen.getByText(/example, Cornet 1.pdf →/).textContent).toBe("For example, Cornet 1.pdf → Cornet 1");
    expect(screen.getByText(/Trumpets \/ Cornet 1.pdf →/).textContent).toContain("Trumpet 1");
    expect([part("Cornet 1.pdf"), part("2.pdf"), part("all.pdf")]).toEqual(["Cornet 1", "Trumpet 2", "Full score"]);
    fireEvent.change(screen.getByLabelText("Part in 2.pdf"), { target: { value: "Flugelhorn" } });
    fireEvent.click(screen.getByLabelText(/file names say the part/));
    expect([part("Cornet 1.pdf"), part("2.pdf")]).toEqual(["Trumpet 1", "Flugelhorn"]); // what was typed stays
    fireEvent.click(screen.getByLabelText(/folder names say/));
    expect(part("all.pdf")).toBe("");
    expect(screen.getByRole("status").textContent).toContain("2 files need a part name");
    expect(screen.getByRole("button", { name: "Add score" }).disabled).toBe(true);
    expect(screen.getByText("notes.txt: Not a PDF")).toBeTruthy();
  });

  it("adds the score, then puts it in concerts", async () => {
    await choose();
    fireEvent.change(await screen.findByLabelText("Title"), { target: { value: "Sleigh Ride!" } });
    fireEvent.click(screen.getByLabelText("Add Cornet 1.pdf"));
    fireEvent.click(screen.getByRole("button", { name: "Add score" }));
    expect(await screen.findByText("“Sleigh Ride!” is in your scores")).toBeTruthy();
    expect(sent("/import")).toEqual([{ title: "Sleigh Ride!", files: [
      { id: "b", part: "Trumpet 2", score: false }, { id: "c", part: "Full score", score: true }] }]);
    expect(props.onAdded).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByLabelText("Christmas"));
    fireEvent.change(screen.getByLabelText("Or a new concert"), { target: { value: "Summer" } });
    fireEvent.click(screen.getByRole("button", { name: "Add to concert" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(sent("/concerts/c1")).toEqual([{ score_ids: ["x", "new"] }]);
    expect(sent("/concerts")).toEqual([{ name: "Summer", score_ids: ["new"] }]);
    expect(props.onConcerts.mock.lastCall[0].map((c) => c.id)).toEqual(["c3", "c1", "c2"]);
  });

  it("typing the name of a concert that exists adds to that one", async () => {
    await choose();
    fireEvent.click(await screen.findByRole("button", { name: "Add score" }));
    fireEvent.change(await screen.findByLabelText("Or a new concert"), { target: { value: "spring" } });
    fireEvent.click(screen.getByRole("button", { name: "Add to concert" }));
    await waitFor(() => expect(sent("/concerts/c2")).toEqual([{ score_ids: ["new"] }]));
    expect(sent("/concerts")).toEqual([]);
  });

  it("says what to do when only a folder was chosen", async () => {
    scans = [{ ...scan, files: [], empty_folders: ["Sleigh Ride"] }];
    await choose();
    expect((await screen.findByRole("alert")).textContent).toContain("folder “Sleigh Ride”, but not what is in it");
    expect(screen.getByRole("button", { name: "Choose files in Google Drive" }).disabled).toBe(false);
  });

  it("asks for folder names Google keeps back, and takes more files", async () => {
    const unnamed = file("b", null, "2.pdf", "", "", "", { folder_id: "f1" });
    scans = [{ ...scan, title: "", files: [unnamed], use: { names: true, folders: false } },
             { ...scan, files: [{ ...unnamed, folder: "Trumpets", suggestions: { names: "", folders: "Trumpet 2", both: "Trumpet 2" } }] }];
    await choose();
    fireEvent.change(await screen.findByLabelText("Name of the folder holding 2.pdf"), { target: { value: "Trumpets" } });
    fireEvent.click(screen.getByRole("button", { name: "Use these names" }));
    await waitFor(() => expect(part("2.pdf")).toBe("Trumpet 2"));
    expect(sent("/import/scan")[1]).toEqual({ ids: ["a", "b", "c", "d"], folder_names: { f1: "Trumpets" } });
    expect(screen.getByLabelText("Title").value).toBe("Sleigh Ride");
    pickFromDrive.mockResolvedValue(["d", "e"]);
    fireEvent.click(screen.getByRole("button", { name: "Choose more files" }));
    await waitFor(() => expect(sent("/import/scan")[2]).toEqual({ ids: ["a", "b", "c", "d", "e"], folder_names: { f1: "Trumpets" } }));
  });

  it("stays put when the picker is closed or the server refuses", async () => {
    pickFromDrive.mockResolvedValueOnce([]);
    await choose();
    await waitFor(() => expect(screen.getByRole("button", { name: "Choose files in Google Drive" }).disabled).toBe(false));
    expect(sent("/import/scan")).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Choose files in Google Drive" }));
    const add = await screen.findByRole("button", { name: "Add score" });
    api.json.mockRejectedValueOnce(new Error("Already in the app"));
    fireEvent.click(add);
    expect((await screen.findByRole("alert")).textContent).toBe("Already in the app");
    expect(part("2.pdf")).toBe("Trumpet 2");
  });
});
