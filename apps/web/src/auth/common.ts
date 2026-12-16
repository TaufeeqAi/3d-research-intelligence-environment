import { createApiClient, type ApiClient, type Me } from "@research/api-client";
import type { QueryClient } from "@tanstack/react-query";

import { isUnauthenticated, unwrap } from "../lib/api";

/** Signed in at the provider, but the API has no active user with that identity. */
export class NotRegisteredError extends Error {
  readonly account: string | null;

  constructor(account: string | null) {
    super(
      account
        ? `No active user on this server is registered as ${account}.`
        : "No active user on this server is registered with this account.",
    );
    this.name = "NotRegisteredError";
    this.account = account;
  }
}

/**
 * Asks the API who the token belongs to before the session changes, so an identity the
 * server does not know is reported on the sign-in page instead of looping back to it.
 */
export async function probeMe(
  baseUrl: string,
  fetch: typeof globalThis.fetch | undefined,
  token: string,
  account: string | null,
): Promise<Me> {
  const probe = createApiClient({ baseUrl, fetch, accessToken: () => token });
  try {
    return await unwrap(probe.GET("/api/v1/me"));
  } catch (error) {
    if (isUnauthenticated(error)) throw new NotRegisteredError(account);
    throw error;
  }
}

/**
 * An API client that sends the session's bearer token. When the API refuses a token (401) and
 * the session can renew it, the request is sent once more with a renewed token; a second
 * refusal, or no token to retry with, is reported as a refused session. The retry goes
 * straight to fetch, so it can never loop.
 */
export function bearerClient(
  baseUrl: string,
  fetch: typeof globalThis.fetch | undefined,
  auth: RequestAuth,
): ApiClient {
  const send: typeof globalThis.fetch = (input, init) => (fetch ?? globalThis.fetch)(input, init);
  const withToken: typeof globalThis.fetch = async (input, init) => {
    const request = new Request(input, init);
    // A body can be read once: keep a copy to send again if the token is refused.
    const replay = auth.canRenew() ? request.clone() : null;
    const token = await auth.token();
    if (token) request.headers.set("Authorization", `Bearer ${token}`);
    const response = await send(request);
    if (response.status !== 401) return response;
    const renewed = replay ? await auth.renew() : null;
    if (!replay || !renewed) {
      auth.refused();
      return response;
    }
    replay.headers.set("Authorization", `Bearer ${renewed}`);
    const again = await send(replay);
    if (again.status === 401) auth.refused();
    return again;
  };
  return createApiClient({ baseUrl, fetch: withToken });
}

/**
 * What the API client asks on each request: the current access token, a renewed one after a
 * refusal (when the session can renew), and whom to tell when the API refuses the session. The
 * session provider points it at its latest functions from an effect; the client only calls it
 * outside rendering.
 */
export class RequestAuth {
  private getToken: () => Promise<string | null> = async () => null;
  private onRefused: () => void = () => undefined;
  private renewToken: (() => Promise<string | null>) | null = null;

  use(
    getToken: () => Promise<string | null>,
    onRefused: () => void,
    renew: (() => Promise<string | null>) | null = null,
  ) {
    this.getToken = getToken;
    this.onRefused = onRefused;
    this.renewToken = renew;
  }

  readonly token = () => this.getToken();
  readonly refused = () => this.onRefused();
  readonly canRenew = () => this.renewToken !== null;
  readonly renew = () => (this.renewToken ? this.renewToken() : Promise.resolve(null));
}

/** Remembers who signed in so the first page does not ask again. */
export function primeMe(queryClient: QueryClient, subject: string, me: Me) {
  queryClient.setQueryData(["me", subject], me);
}
