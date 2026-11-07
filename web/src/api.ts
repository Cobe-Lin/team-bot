/**
 * @fileoverview Thin client for the team-bot HTTP API.
 */

/** Response body of `GET /api/health`. */
export interface Health {
  status: string;
  version: string;
}

/**
 * Fetches server liveness and version.
 * @return The parsed health payload.
 * @throws Error when the server responds with a non-2xx status.
 */
export async function fetchHealth(): Promise<Health> {
  const resp = await fetch('/api/health');
  if (!resp.ok) throw new Error(`health check failed: ${resp.status}`);
  return (await resp.json()) as Health;
}
