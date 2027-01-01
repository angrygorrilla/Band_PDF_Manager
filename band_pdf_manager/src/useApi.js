import { useContext, useMemo } from "react";
import { BandContext } from "./band";
import { API_BASE } from "./config";
import { reportApiFailure } from "./errorReports";
import { useAuth } from "./useAuth";

// An error from the API, with the server's code, message and (for an invalid split) problems
export class ApiError extends Error {
  constructor(status, body) {
    super(body.description || `Request failed (${status})`);
    this.status = status;
    this.code = body.code;
    this.body = body;
  }
}

// Calls to the Flask API with the user's login token, about the band the page is showing (band.js).
// json(path, options) returns the parsed body (a plain object body is sent as JSON); blob(path) returns the response body as a Blob
// (for page images, which <img src> can't fetch because it can't send the token).
export function useApi() {
  const { getToken, refuse } = useAuth();
  const bandId = useContext(BandContext).id;
  return useMemo(() => {
    const bandHeader = bandId ? { "X-Band": bandId } : {};
    const request = async (path, options = {}) => {
      const token = await getToken();
      const res = await fetch(`${API_BASE}${path}`, {
        ...options,
        headers: { ...options.headers, ...bandHeader, Authorization: `Bearer ${token}` },
      }).catch((error) => {
        reportApiFailure(error, { method: options.method, path });
        throw error;
      });
      if (!res.ok) {
        const error = new ApiError(res.status, await res.json().catch(() => ({})));
        // their Google account is fine, but it isn't on the API's list of who may use the app
        if (error.code === "not_invited") refuse(error.message);
        reportApiFailure(error, { method: options.method, path, status: res.status, code: error.code });
        throw error;
      }
      return res;
    };
    return {
      json: async (path, options = {}) => {
        const { body } = options;
        const isJson = body && !(body instanceof FormData) && typeof body !== "string";
        const res = await request(path, {
          ...options,
          ...(isJson && { body: JSON.stringify(body), headers: { ...options.headers, "Content-Type": "application/json" } }),
        });
        return res.json().catch(() => ({}));
      },
      blob: async (path) => (await request(path)).blob(),
      // the login and band headers, for requests made without fetch (a file sent with progress)
      authHeader: async () => ({ ...bandHeader, Authorization: `Bearer ${await getToken()}` }),
    };
  }, [getToken, refuse, bandId]);
}
