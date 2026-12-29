import { initializeApp } from "@firebase/app";
import { getAuth } from "@firebase/auth";
import { FIREBASE_API_KEY, FIREBASE_PROJECT } from "./config";

// null if the key isn't set: Firebase would throw here, and the page would stay blank
export const firebaseAuth = FIREBASE_API_KEY
  ? getAuth(initializeApp({
      apiKey: FIREBASE_API_KEY,
      projectId: FIREBASE_PROJECT,
      authDomain: `${FIREBASE_PROJECT}.firebaseapp.com`,
    }))
  : null;
