// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import Users from "./Users";

const api = vi.hoisted(() => ({ json: vi.fn() }));
vi.mock("../useApi", () => ({ useApi: () => api }));

const person = (email, role, more) => ({ id: `id-${email}`, email, role, added_by: null, is_you: false,
  added_at: "2026-12-29T20:00:00+00:00", ...more });
const roles = [
  { name: "admin", description: "Everything", permissions: ["use_app", "manage_users"] },
  { name: "user", description: "Use the app", permissions: ["use_app"] },
];
const rowOf = (email) => screen.getByLabelText(`Role of ${email}`).closest("tr");
const emails = () => screen.getAllByLabelText(/^Role of/).map((s) => s.getAttribute("aria-label").slice(8));

describe("Users", () => {
  beforeEach(() => {
    api.json.mockReset().mockImplementation(async (path, { method, body } = {}) => {
      if (!method) return { users: [person("boss@example.com", "admin", { is_you: true }), person("pat@example.com", "user")], roles };
      if (method === "POST") return person(body.email, body.role, { added_by: "boss@example.com" });
      if (method === "PATCH") return person("pat@example.com", body.role);
      return { deleted: true };
    });
  });
  afterEach(cleanup);

  it("lists everyone, and doesn't let you change yourself", async () => {
    render(<Users onClose={vi.fn()} />);
    expect(await screen.findByText(/boss@example.com \(you\)/)).toBeTruthy();
    expect(screen.getByLabelText("Role of boss@example.com").disabled).toBe(true);
    expect(within(rowOf("boss@example.com")).queryByRole("button")).toBeNull();
    expect(screen.getByLabelText("Role of pat@example.com").disabled).toBe(false);
  });

  it("adds someone as a user, and says to send them the link", async () => {
    render(<Users onClose={vi.fn()} />);
    fireEvent.change(await screen.findByLabelText("Google account email"), { target: { value: "new@example.com" } });
    fireEvent.click(screen.getByRole("button", { name: "Add user" }));
    expect((await screen.findByRole("status")).textContent).toMatch(/new@example.com can now log in/);
    expect(api.json).toHaveBeenCalledWith("/users", { method: "POST", body: { email: "new@example.com", role: "user" } });
    expect(emails()).toEqual(["boss@example.com", "new@example.com", "pat@example.com"]);
    expect(screen.getByLabelText("Google account email").value).toBe("");
  });

  it("keeps what was typed when someone can't be added", async () => {
    render(<Users onClose={vi.fn()} />);
    fireEvent.change(await screen.findByLabelText("Google account email"), { target: { value: "pat@example.com" } });
    api.json.mockRejectedValueOnce(new Error("pat@example.com has been added already."));
    fireEvent.click(screen.getByRole("button", { name: "Add user" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/added already/);
    expect(screen.getByLabelText("Google account email").value).toBe("pat@example.com");
  });

  it("changes a role, and keeps the old one if that fails", async () => {
    render(<Users onClose={vi.fn()} />);
    fireEvent.change(await screen.findByLabelText("Role of pat@example.com"), { target: { value: "admin" } });
    await vi.waitFor(() => expect(screen.getByLabelText("Role of pat@example.com").value).toBe("admin"));
    expect(api.json).toHaveBeenCalledWith("/users/id-pat@example.com", { method: "PATCH", body: { role: "admin" } });
    api.json.mockRejectedValueOnce(new Error("no"));
    fireEvent.change(screen.getByLabelText("Role of pat@example.com"), { target: { value: "user" } });
    expect((await screen.findByRole("alert")).textContent).toMatch(/wasn't changed/);
    expect(screen.getByLabelText("Role of pat@example.com").value).toBe("admin");
  });

  it("asks before removing someone", async () => {
    render(<Users onClose={vi.fn()} />);
    fireEvent.click(await screen.findByRole("button", { name: "Remove pat@example.com" }));
    expect(api.json).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    await vi.waitFor(() => expect(emails()).toEqual(["boss@example.com"]));
    expect(api.json).toHaveBeenCalledWith("/users/id-pat@example.com", { method: "DELETE" });
  });
});
