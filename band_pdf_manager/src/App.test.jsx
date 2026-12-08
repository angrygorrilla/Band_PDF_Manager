// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, within } from "@testing-library/react";
import App from "./App";

const auth = vi.hoisted(() => ({ isAuthenticated: false, isLoading: false, user: null }));
const loginWithRedirect = vi.fn();
vi.mock("@auth0/auth0-react", () => ({
  useAuth0: () => ({ ...auth, loginWithRedirect, logout: vi.fn(), getAccessTokenSilently: vi.fn() }),
}));
// the answer to "may this login use the app?" (GET /me)
const me = vi.hoisted(() => ({ result: () => Promise.resolve({ email: "a@example.com" }) }));
vi.mock("./useApi", async (importOriginal) => {
  const { ApiError } = await importOriginal();
  const api = { json: () => me.result() };
  return { ApiError, useApi: () => api };
});
// the logged-in tools talk to the API; their own tests cover that
vi.mock("./components/ConnectDriveButton", () => ({ default: () => <p>drive button</p> }));
vi.mock("./components/SingleFileUploader", () => ({ default: () => <p>uploader</p> }));
vi.mock("./components/FileList", () => ({ default: () => <p>file list</p> }));

describe("App", () => {
  afterEach(() => {
    cleanup();
    Object.assign(auth, { isAuthenticated: false, isLoading: false, user: null });
    me.result = () => Promise.resolve({ email: "a@example.com" });
  });

  it("explains the app before logging in", () => {
    render(<App />);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toMatch(/Split a band score into parts/);
    expect(screen.getByRole("button", { name: "Log in to get started" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Log in" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Log out" })).toBeNull();
    const steps = within(screen.getByRole("region", { name: "How it works" })).getAllByRole("listitem");
    expect(steps.map((li) => li.querySelector("strong").textContent)).toEqual([
      "Connect Google Drive", "Upload a full score", "Let it read the pages", "Check the parts", "Find them in Drive",
    ]);
    const tree = screen.getByRole("list", { name: /Folders and files the app creates/ });
    expect(tree.textContent).toMatch(/Band PDF Manager/);
    expect(tree.textContent).toMatch(/Humoreske - Clarinet\.pdf/);
    expect(screen.getByRole("link", { name: "Privacy policy" }).getAttribute("href")).toBe("/privacy.html");
    expect(screen.getByRole("link", { name: "What's next" }).getAttribute("href")).toBe("/roadmap.html");
    expect(screen.queryByText("uploader")).toBeNull();
  });

  it("shows the tools once logged in, with the help folded away", async () => {
    Object.assign(auth, { isAuthenticated: true, user: { name: "A Librarian", picture: "https://x/p.png" } });
    render(<App />);
    expect(await screen.findByText("uploader")).toBeTruthy();
    expect(screen.getByText("A Librarian")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Log out" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Log in/ })).toBeNull();
    expect(screen.getByRole("region", { name: /^1 ?Google Drive$/ }).textContent).toMatch(/drive button/);
    expect(screen.getByRole("region", { name: /^2 ?Upload a full score$/ }).textContent).toMatch(/uploader/);
    expect(screen.getByText("file list")).toBeTruthy();
    expect(screen.getByText(/How it works, and what it puts in your Drive/).closest("details").open).toBe(false);
  });

  it("explains when the login isn't on the allow list, and hides the tools", async () => {
    const { ApiError } = await import("./useApi");
    me.result = () => Promise.reject(new ApiError(403, {
      code: "not_allowed", description: "This account isn't on the list of people who can use Band PDF Manager." }));
    Object.assign(auth, { isAuthenticated: true, user: { name: "Someone", email: "someone@example.com" } });
    render(<App />);
    expect(await screen.findByRole("heading", { name: "This app is invite-only for now" })).toBeTruthy();
    expect(screen.getByText(/isn't on the list/)).toBeTruthy();
    expect(screen.getByText(/logged in as someone@example\.com/)).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Log out" }).length).toBeGreaterThan(0);
    expect(screen.queryByText("uploader")).toBeNull();
    expect(screen.queryByText("file list")).toBeNull();
  });

  it("asks to verify the email address when Auth0 hasn't", async () => {
    const { ApiError } = await import("./useApi");
    me.result = () => Promise.reject(new ApiError(403, {
      code: "email_not_verified", description: "Your email address isn't verified yet. Verify it, then log in again." }));
    Object.assign(auth, { isAuthenticated: true, user: { name: "Someone" } });
    render(<App />);
    expect(await screen.findByRole("heading", { name: "Verify your email address" })).toBeTruthy();
    expect(screen.queryByText("uploader")).toBeNull();
  });

  it("still shows the tools when the check fails for another reason", async () => {
    const { ApiError } = await import("./useApi");
    me.result = () => Promise.reject(new ApiError(503, {}));
    Object.assign(auth, { isAuthenticated: true, user: { name: "A Librarian" } });
    render(<App />);
    expect(await screen.findByText("uploader")).toBeTruthy();
  });

  it("shows nothing but a loading line while Auth0 starts", () => {
    auth.isLoading = true;
    render(<App />);
    expect(screen.getByText("Loading…")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Log/ })).toBeNull();
  });
});
