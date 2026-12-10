// Server-authoritative session expiry, as presentation only (M6/M8). The API reports when the
// session will end (`GET /auth/session`, a read that never extends it); the browser only counts
// down to that server time, warns shortly before, and offers ONE explicit "Continue" (a POST the
// server classifies as human activity). A timer or an open tab never keeps a session alive.
export const WARN_SECONDS = 60;
export const POLL_MS = 30_000;

export type SessionInfo = {
  enforced: boolean;
  expires_at: string | null;
  idle_expires_at: string | null;
};

export type ExpiryState =
  | { kind: "unmanaged" }
  | { kind: "ok"; secondsLeft: number }
  | { kind: "warn"; secondsLeft: number }
  | { kind: "expired" };

/** The earlier of the idle and absolute horizons the server reported, judged against `nowMs`. */
export function expiryState(info: SessionInfo | null, nowMs: number): ExpiryState {
  if (!info || !info.enforced) return { kind: "unmanaged" };
  const horizons = [info.expires_at, info.idle_expires_at]
    .map((value) => (value ? Date.parse(value) : Number.NaN))
    .filter((value) => Number.isFinite(value));
  if (horizons.length === 0) return { kind: "unmanaged" };
  const secondsLeft = Math.floor((Math.min(...horizons) - nowMs) / 1000);
  if (secondsLeft <= 0) return { kind: "expired" };
  return secondsLeft <= WARN_SECONDS ? { kind: "warn", secondsLeft } : { kind: "ok", secondsLeft };
}

/** Skew between this browser's clock and the server's, from a response `Date` header. */
export function clockSkewMs(serverDateHeader: string | null, receivedAtMs: number): number {
  const server = serverDateHeader ? Date.parse(serverDateHeader) : Number.NaN;
  return Number.isFinite(server) ? server - receivedAtMs : 0;
}
