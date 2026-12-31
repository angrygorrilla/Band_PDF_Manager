// Frontend configuration. Override in band_pdf_manager/.env.local (see .env.example).
export const API_BASE = import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:5002";

// The Firebase project people log in to, and its web API key. The key is not secret: it only names the project
export const FIREBASE_PROJECT = import.meta.env.VITE_FIREBASE_PROJECT || "band-pdf-manager";
export const FIREBASE_API_KEY = import.meta.env.VITE_FIREBASE_API_KEY ?? "";

// "dev" or "test" on those sites, which say so at the top of every page. deploy.py sets it
export const ENVIRONMENT = import.meta.env.VITE_ENVIRONMENT ?? "";

// OAuth client ID of the Google Cloud "Web application" client
export const GOOGLE_CLIENT_ID = import.meta.env.VITE_GOOGLE_CLIENT_ID ?? "";

// API key for Google's file picker; without it, adding scores that are already in Drive is not offered
export const GOOGLE_API_KEY = import.meta.env.VITE_GOOGLE_API_KEY ?? "";
// the number of the Google Cloud project, which client IDs start with. The picker grants access to this project
export const GOOGLE_APP_ID = GOOGLE_CLIENT_ID.split("-")[0];
