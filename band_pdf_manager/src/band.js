// The band the page is about: {id, name, role, permissions, drive: {yours, email}}, as the API's /bands gives it.
// useApi names it in every request made below the provider. The API checks each permission again; here they only
// decide what is shown.
import { createContext, useContext } from "react";

// without a provider (in a component's own tests) nothing is hidden
const OWN = {
  id: null, name: "My band", role: "admin", drive: { yours: true, email: "" },
  permissions: ["view_own_parts", "view_parts", "manage_scores", "manage_concerts", "manage_members"],
};
export const BandContext = createContext(OWN);
export const useBand = () => useContext(BandContext);

export const may = (band, permission) => band.permissions.includes(permission);
// "your Drive", or whose it is
export const whoseDrive = (band) => (band.drive.yours ? "your Drive" : `${band.drive.email}'s Drive`);

// the band that was open last in this browser. Storage can be missing or refuse (private windows)
const KEY = "band";
export const lastBand = () => {
  try {
    return localStorage.getItem(KEY);
  } catch {
    return null;
  }
};
export const rememberBand = (id) => {
  try {
    localStorage.setItem(KEY, id);
  } catch {
    // the first band opens next time
  }
};
