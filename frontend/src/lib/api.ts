import { forgetGuestToken, guestToken } from "@/lib/guest";

/**
 * Dynamic API Base URL configuration.
 * When VITE_API_URL is configured (e.g. on Vercel pointing to Render/Railway),
 * requests go directly to the deployed backend.
 * In local dev without VITE_API_URL, requests default to '/api' which Vite proxies to localhost:8000.
 */
const RAW_BASE = import.meta.env.VITE_API_URL || "/api";
export const API_BASE_URL = RAW_BASE.replace(/\/+$/, "");

export function apiUrl(endpoint: string): string {
  const cleanEndpoint = endpoint.startsWith("/") ? endpoint : `/${endpoint}`;
  // If base is already '/api' and endpoint starts with '/api', avoid duplicate '/api/api'
  if (API_BASE_URL === "/api" && cleanEndpoint.startsWith("/api/")) {
    return cleanEndpoint;
  }
  return `${API_BASE_URL}${cleanEndpoint}`;
}

type TokenGetter = (fresh: boolean) => Promise<string | null>;
let tokenGetter: TokenGetter | null = null;

/** Set who asks for sign-in tokens, or null when nobody is signed in. */
export function setTokenGetter(getter: TokenGetter | null): void {
  tokenGetter = getter;
}

let onGuestExpired: (() => void) | null = null;

/** Set what happens when the visitor's trial has expired. Any request can find that out. */
export function setGuestExpiredHandler(handler: (() => void) | null): void {
  onGuestExpired = handler;
}

/** An error the server explained. The code says when the page must do more than show the message. */
export class ApiError extends Error {
  constructor(message: string, readonly code?: string) {
    super(message);
  }
}

/** Read the server's explanation. Validation errors send a list instead of a message, so they get the fallback. */
export async function errorFrom(response: Response, fallback: string): Promise<ApiError> {
  const body = await response.json().catch(() => null);
  return new ApiError(typeof body?.detail === "string" ? body.detail : fallback, body?.code);
}

/**
 * fetch for the backend, with the user's sign-in token. Tokens last about a minute, so every request asks
 * Clerk for one. If the server refuses it, the request is sent once more with a new token.
 * When nobody is signed in, it sends the visitor's trial token instead, if there is one.
 */
export async function apiFetch(endpoint: string, init: RequestInit = {}): Promise<Response> {
  const getToken = tokenGetter; // the same user for both attempts
  const guest = getToken ? null : guestToken();

  const send = async (fresh: boolean) => {
    const headers = new Headers(init.headers);
    const token = await getToken?.(fresh);
    if (token) headers.set("Authorization", `Bearer ${token}`);
    if (guest) headers.set("X-Guest-Token", guest);
    return fetch(apiUrl(endpoint), { ...init, headers });
  };

  const response = await send(false);
  if (response.status !== 401) return response;
  if (getToken) return send(true);
  // Unless someone has signed in, or another tab has started a new trial, since this was sent
  if (guest && !tokenGetter && guest === guestToken()) {
    forgetGuestToken();
    onGuestExpired?.();
  }
  return response;
}
