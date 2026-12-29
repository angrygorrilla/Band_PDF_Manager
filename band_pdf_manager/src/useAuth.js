import { createContext, useContext } from "react";

// Who is logged in, from AuthProvider:
//   isLoading        true until Firebase has checked for a login kept from an earlier visit
//   isAuthenticated, user: {id, name, email, picture}
//   error            why the last login failed: {code, message}, with code "not_invited" if the API refused them
//   login(), logout()
//   getToken()       the token for API calls, renewed when it is about to run out
//   refuse(message)  log out someone the API says may not use the app, and show why
export const AuthContext = createContext(null);

export const useAuth = () => useContext(AuthContext);
