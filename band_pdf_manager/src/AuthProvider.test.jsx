// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import AuthProvider from "./AuthProvider";
import { useApi } from "./useApi";
import { useAuth } from "./useAuth";

// Firebase, as far as the app uses it: who is logged in, and telling the page when that changes
const firebase = vi.hoisted(() => ({ auth: { currentUser: null }, listener: null, signInWithPopup: null }));
const become = (user) => {
  firebase.auth.currentUser = user;
  firebase.listener?.(user);
};
vi.mock("./firebase", () => ({ get firebaseAuth() { return firebase.auth; } }));
vi.mock("@firebase/auth", () => ({
  GoogleAuthProvider: class { setCustomParameters(p) { this.parameters = p; } },
  onAuthStateChanged: (_, listener) => {
    firebase.listener = listener;
    return () => { firebase.listener = null; };
  },
  signInWithPopup: (...args) => firebase.signInWithPopup(...args),
  signOut: async () => become(null),
}));

const alice = { uid: "u1", displayName: "Alice", email: "alice@example.com", photoURL: null, getIdToken: async () => "tok" };

const Page = () => {
  const { isLoading, isAuthenticated, user, error, login, logout } = useAuth();
  const api = useApi();
  return (
    <>
      <p>{isLoading ? "loading" : isAuthenticated ? `in as ${user.name}` : "out"}</p>
      <p role="alert">{error && `${error.code}: ${error.message}`}</p>
      <button onClick={login}>log in</button>
      <button onClick={logout}>log out</button>
      <button onClick={() => api.json("/files").catch(() => {})}>call</button>
    </>
  );
};
const press = (name) => act(async () => { fireEvent.click(screen.getByRole("button", { name })); });
const alert = () => screen.getByRole("alert").textContent;

beforeEach(() => {
  firebase.auth = { currentUser: null };
  firebase.signInWithPopup = vi.fn(async () => become(alice));
  vi.spyOn(console, "error").mockImplementation(() => {});
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("AuthProvider", () => {
  it("waits for Firebase, then logs in with a Google account of their choice, and out", async () => {
    render(<AuthProvider><Page /></AuthProvider>);
    expect(screen.getByText("loading")).toBeTruthy();
    act(() => become(null));
    expect(screen.getByText("out")).toBeTruthy();
    await press("log in");
    expect(screen.getByText("in as Alice")).toBeTruthy();
    expect(firebase.signInWithPopup.mock.calls[0][1].parameters).toEqual({ prompt: "select_account" });
    await press("log out");
    expect(screen.getByText("out")).toBeTruthy();
    expect(alert()).toBe("");
  });

  it("sends the login token to the API", async () => {
    const fetch = vi.fn(async () => new Response("[]", { status: 200 }));
    vi.stubGlobal("fetch", fetch);
    render(<AuthProvider><Page /></AuthProvider>);
    act(() => become(alice));
    await press("call");
    expect(fetch.mock.calls[0][1].headers.Authorization).toBe("Bearer tok");
  });

  it("logs out someone the API says isn't invited, and says why", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(
      JSON.stringify({ code: "not_invited", description: "alice@example.com isn't on the list" }), { status: 403 })));
    render(<AuthProvider><Page /></AuthProvider>);
    act(() => become(alice));
    await press("call");
    expect(screen.getByText("out")).toBeTruthy();
    expect(alert()).toBe("not_invited: alice@example.com isn't on the list");
    // trying again clears it
    await press("log in");
    expect(alert()).toBe("");
  });

  it("keeps someone logged in after any other refusal", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ code: "forbidden" }), { status: 403 })));
    render(<AuthProvider><Page /></AuthProvider>);
    act(() => become(alice));
    await press("call");
    expect(screen.getByText("in as Alice")).toBeTruthy();
  });

  it("says when the browser blocked Google's window, but not when it was just closed", async () => {
    render(<AuthProvider><Page /></AuthProvider>);
    act(() => become(null));
    firebase.signInWithPopup.mockRejectedValueOnce(Object.assign(new Error("x"), { code: "auth/popup-blocked" }));
    await press("log in");
    expect(alert()).toMatch(/Allow pop-ups/);
    firebase.signInWithPopup.mockRejectedValueOnce(Object.assign(new Error("x"), { code: "auth/popup-closed-by-user" }));
    await press("log in");
    expect(alert()).toBe("");
  });

  it("shows the page, and what is missing, without an API key", async () => {
    firebase.auth = null;
    render(<AuthProvider><Page /></AuthProvider>);
    expect(screen.getByText("out")).toBeTruthy();
    await press("log in");
    expect(alert()).toMatch(/VITE_FIREBASE_API_KEY is not set/);
  });
});
