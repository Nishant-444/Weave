import { apiUrl } from "@/lib/api";
import { HealthStatus } from "@/types";

const RETRY_DELAY_MS = 5_000;
const GIVE_UP_AFTER_MS = 120_000;

/**
 * Wait until the server answers /health, trying again every 5 seconds for 2 minutes.
 * A sleeping server may refuse the request or hold it open while it starts, so both count as waiting.
 * Returns null when it did not answer in time, or when the signal was aborted.
 */
export async function waitForServer(signal: AbortSignal): Promise<HealthStatus | null> {
  const deadline = Date.now() + GIVE_UP_AFTER_MS;

  while (!signal.aborted && Date.now() < deadline) {
    const attempt = new AbortController();
    const stop = () => attempt.abort();
    const timer = setTimeout(stop, deadline - Date.now());
    signal.addEventListener("abort", stop);
    try {
      const res = await fetch(apiUrl("/health"), { signal: attempt.signal });
      if (res.ok) return (await res.json()) as HealthStatus;
    } catch {
      // Not awake yet
    } finally {
      clearTimeout(timer);
      signal.removeEventListener("abort", stop);
    }
    if (!signal.aborted) await new Promise((resolve) => setTimeout(resolve, RETRY_DELAY_MS));
  }
  return null;
}
