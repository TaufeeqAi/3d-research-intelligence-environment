/**
 * Reads the claims of a JWT access token for display and caching only. The signature is not
 * checked here: the API verifies every token it receives (ADR-029).
 */
export interface TokenClaims {
  sub?: string;
  iss?: string;
  exp?: number;
  email?: string;
  preferred_username?: string;
  name?: string;
}

function decodeSegment(segment: string): string {
  const base64 = segment.replace(/-/g, "+").replace(/_/g, "/");
  const padded = base64 + "=".repeat((4 - (base64.length % 4)) % 4);
  const binary = atob(padded);
  const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}

export function readClaims(token: string): TokenClaims {
  const payload = token.split(".")[1];
  if (!payload) return {};
  try {
    const value: unknown = JSON.parse(decodeSegment(payload));
    return typeof value === "object" && value !== null ? (value as TokenClaims) : {};
  } catch {
    return {};
  }
}

/** A line that tells the person which account they are signed in with. */
export function accountLabel(claims: TokenClaims): string | null {
  return claims.email ?? claims.preferred_username ?? null;
}
