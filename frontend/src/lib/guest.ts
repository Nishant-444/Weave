import { apiFetch, errorFrom } from "@/lib/api";
import { waitForServer } from "@/lib/health";

const STORAGE_KEY = "weave_guest_token";
const CLAIM_TIMEOUT_MS = 20_000;

export const GUEST_UPLOAD_MB = 5; // the server refuses larger files

/** What is left of the trial. questions_left is null when there is no limit. */
export interface GuestStatus {
  questions_left: number | null;
  uploads_left: number;
  expires_at: string;
}

let memoryToken: string | null = null; // when the browser blocks local storage, the trial lasts until the page closes

/** The visitor's trial, or null before they have started one. */
export function guestToken(): string | null {
  try {
    return localStorage.getItem(STORAGE_KEY) ?? memoryToken;
  } catch {
    return memoryToken;
  }
}

function saveGuestToken(token: string): void {
  memoryToken = token;
  try {
    localStorage.setItem(STORAGE_KEY, token);
  } catch {
    // Kept in memory
  }
}

export function forgetGuestToken(): void {
  memoryToken = null;
  try {
    localStorage.removeItem(STORAGE_KEY);
  } catch {
    // It was only in memory
  }
}

let starting: Promise<void> | null = null;

/** Start a trial, unless there is one. Two calls at once start only one. */
export function ensureGuest(): Promise<void> {
  if (guestToken()) return Promise.resolve();
  starting ??= (async () => {
    const res = await apiFetch("/guest", { method: "POST" });
    if (!res.ok) throw await errorFrom(res, "The trial could not be started. Please try again.");
    saveGuestToken((await res.json()).token);
  })().finally(() => {
    starting = null;
  });
  return starting;
}

export interface Claim {
  collectionId: string | null; // null when the visitor only used the sample
}

let claiming: Promise<Claim | "expired" | null> | null = null;

/**
 * Move the trial's chat to the account that has just signed in. Returns "expired" when the trial is gone.
 * Throws when it did not work. The token is then kept, so that it can be tried again.
 */
export function claimGuest(): Promise<Claim | "expired" | null> {
  const token = guestToken();
  if (!token) return Promise.resolve(null);
  claiming ??= (async () => {
    // A sleeping server takes about a minute to start
    if (!(await waitForServer(new AbortController().signal))) throw new Error("The server did not answer.");
    const res = await apiFetch("/guest/claim", {
      method: "POST",
      headers: { "X-Guest-Token": token },
      signal: AbortSignal.timeout(CLAIM_TIMEOUT_MS),
    });
    if (res.ok || res.status === 404) forgetGuestToken();
    if (res.status === 404) return "expired";
    if (!res.ok) throw await errorFrom(res, "The trial could not be moved.");
    return { collectionId: (await res.json()).collection_id };
  })().finally(() => {
    claiming = null;
  });
  return claiming;
}
