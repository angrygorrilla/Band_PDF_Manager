import { useCallback, useEffect, useMemo, useState } from "react";
import { GoogleAuthProvider, onAuthStateChanged, signInWithPopup, signOut } from "@firebase/auth";
import { startErrorReports } from "./errorReports";
import { firebaseAuth } from "./firebase";
import { AuthContext } from "./useAuth";

// closing Google's window, or opening it twice, is not an error worth showing
const CHANGED_THEIR_MIND = ["auth/popup-closed-by-user", "auth/cancelled-popup-request", "auth/user-cancelled"];
const MESSAGES = {
  "auth/popup-blocked": "Your browser blocked Google's login window. Allow pop-ups for this site, then try again.",
  "auth/network-request-failed": "Google couldn't be reached. Check your connection, then try again.",
  "auth/unauthorized-domain": "Logging in isn't set up for this web address.",
};

// Logs people in with their Google account, through Firebase Authentication. Components read it with useAuth.
const AuthProvider = ({ children }) => {
  const [account, setAccount] = useState(null); // Firebase's user
  const [isLoading, setIsLoading] = useState(firebaseAuth !== null);
  const [error, setError] = useState(null);

  useEffect(() => {
    if (!firebaseAuth) return;
    return onAuthStateChanged(firebaseAuth, (user) => {
      setAccount(user);
      setIsLoading(false);
    });
  }, []);

  const login = useCallback(async () => {
    setError(null);
    if (!firebaseAuth) {
      setError({ code: "not_configured", message: "VITE_FIREBASE_API_KEY is not set (see .env.example)." });
      return;
    }
    const google = new GoogleAuthProvider();
    // always ask which account, or someone refused with one account could never try another
    google.setCustomParameters({ prompt: "select_account" });
    try {
      await signInWithPopup(firebaseAuth, google);
    } catch (e) {
      if (CHANGED_THEIR_MIND.includes(e.code)) return;
      console.error("Login failed", e);
      setError({ code: e.code, message: MESSAGES[e.code] ?? e.message });
    }
  }, []);

  const logout = useCallback(async () => {
    setError(null);
    await signOut(firebaseAuth);
  }, []);

  const refuse = useCallback(async (message) => {
    setError({ code: "not_invited", message });
    await signOut(firebaseAuth);
  }, []);

  const getToken = useCallback(async () => {
    const user = firebaseAuth?.currentUser;
    if (!user) throw new Error("You have been logged out. Log in again.");
    return user.getIdToken();
  }, []);

  useEffect(() => startErrorReports(getToken), [getToken]);

  const value = useMemo(() => ({
    isLoading,
    isAuthenticated: account !== null,
    user: account && { id: account.uid, name: account.displayName, email: account.email, picture: account.photoURL },
    error, login, logout, refuse, getToken,
  }), [isLoading, account, error, login, logout, refuse, getToken]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export default AuthProvider;
