// Frontend configuration. Override in band_pdf_manager/.env.local (see .env.example).
export const API_BASE = import.meta.env.VITE_API_BASE ?? "http://127.0.0.1:5002";

export const AUTH0_DOMAIN = import.meta.env.VITE_AUTH0_DOMAIN || "dev-j3w5kkcgno5ahh5s.us.auth0.com";
export const AUTH0_CLIENT_ID = import.meta.env.VITE_AUTH0_CLIENT_ID || "YwcVOEnJAUc9DaNgzIPFHWlfto0wSVbC";
export const AUTH0_AUDIENCE = `https://${AUTH0_DOMAIN}/api/v2/`;
export const AUTH0_TOKEN_PARAMS = {
  authorizationParams: {
    audience: AUTH0_AUDIENCE,
    scope: "read:current_user",
  },
};

// OAuth client ID of the Google Cloud "Web application" client
export const GOOGLE_CLIENT_ID = import.meta.env.VITE_GOOGLE_CLIENT_ID ?? "";
