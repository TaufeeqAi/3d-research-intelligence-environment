import { createApiClient, type ApiClient, type Me } from "@research/api-client";
import type { QueryClient } from "@tanstack/react-query";

import { ApiError, isUnauthenticated, unwrap } from "../lib/api";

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

/** Signed in at the provider with a session from before the server ended them all. */
export class SessionEndedError extends Error {
  constructor() {
    super("Your sessions were ended. Sign in again.");
    this.name = "SessionEndedError";
  }
}

/** The code of a 401 for a session that was ended on the server (ADR-035). */
const SESSION_ENDED = "session_ended";

async function endedByServer(refusal: Response): Promise<boolean> {
  try {
    const problem = (await refusal.clone().json()) as { code?: unknown } | null;
    return problem?.code === SESSION_ENDED;
  } catch {
    return false;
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
    if (error instanceof ApiError && error.problem?.code === SESSION_ENDED) {
      throw new SessionEndedError();
    }
    if (isUnauthenticated(error)) throw new NotRegisteredError(account);
    throw error;
  }
}

/**
 * An API client that sends the session's bearer token. When the API refuses a token (401) and
 * the session can renew it, the request is sent once more with a renewed token; a second
 * refusal, or no token to retry with, is reported as a refused session. A session the server
 * has ended is not renewed: that would only give another token of the same session. The retry
 * goes straight to fetch, so it can never loop.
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
    const ended = await endedByServer(response);
    const renewed = replay && !ended ? await auth.renew() : null;
    if (!replay || !renewed) {
      auth.refused(ended);
      return response;
    }
    replay.headers.set("Authorization", `Bearer ${renewed}`);
    const again = await send(replay);
    if (again.status === 401) auth.refused(await endedByServer(again));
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
  private onRefused: (endedByServer: boolean) => void = () => undefined;
  private renewToken: (() => Promise<string | null>) | null = null;

  use(
    getToken: () => Promise<string | null>,
    onRefused: (endedByServer: boolean) => void,
    renew: (() => Promise<string | null>) | null = null,
  ) {
    this.getToken = getToken;
    this.onRefused = onRefused;
    this.renewToken = renew;
  }

  readonly token = () => this.getToken();
  readonly refused = (endedByServer: boolean) => this.onRefused(endedByServer);
  readonly canRenew = () => this.renewToken !== null;
  readonly renew = () => (this.renewToken ? this.renewToken() : Promise.resolve(null));
}

/** Remembers who signed in so the first page does not ask again. */
export function primeMe(queryClient: QueryClient, subject: string, me: Me) {
  queryClient.setQueryData(["me", subject], me);
}
