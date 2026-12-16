import type { OidcSignIn } from "@research/api-client";
import { UserManager, WebStorageStateStore } from "oidc-client-ts";

/** Where the provider sends the browser back after signing in. */
export const CALLBACK_PATH = "/auth/callback";

/**
 * The OIDC client of the web app: authorization code with PKCE (oidc-client-ts uses S256 by
 * default), tokens in session storage, so closing the tab ends the session. Silent renewal is
 * started only for sessions that have a refresh token; nothing runs in hidden iframes.
 */
export function createUserManager(method: OidcSignIn, origin: string): UserManager {
  return new UserManager({
    authority: method.issuer,
    client_id: method.web_client_id,
    redirect_uri: `${origin}${CALLBACK_PATH}`,
    post_logout_redirect_uri: `${origin}/sign-in`,
    response_type: "code",
    scope: method.scopes.join(" "),
    ...(method.audience ? { extraQueryParams: { audience: method.audience } } : {}),
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
    automaticSilentRenew: false,
    monitorSession: false,
    loadUserInfo: false,
  });
}
