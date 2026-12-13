import { Notice } from "@research/ui";
import { useState, type FormEvent } from "react";
import { Navigate, useSearchParams } from "react-router";

import { PageHeader } from "../../components/PageHeader";
import { paths } from "../../routes";
import { useSession } from "../../session";

/** Only a path inside the app may be returned to after signing in. */
function safeNext(next: string | null): string {
  return next && next.startsWith("/") && !next.startsWith("//") ? next : paths.home();
}

export function SignInPage() {
  const { subject, signIn } = useSession();
  const [params] = useSearchParams();
  const [value, setValue] = useState("");
  const next = safeNext(params.get("next"));

  if (subject) return <Navigate to={next} replace />;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (value.trim()) signIn(value);
  }

  return (
    <div className="narrow">
      <PageHeader
        title="Sign in"
        description="Development sign-in: enter the subject of a user registered with the create-tenant or add-user command."
      />
      <form className="form" onSubmit={submit}>
        <label className="field">
          <span>User subject</span>
          <input
            name="subject"
            autoComplete="username"
            value={value}
            onChange={(event) => setValue(event.target.value)}
            required
          />
        </label>
        <button type="submit" className="button--primary">
          Sign in
        </button>
      </form>
      <Notice title="Not for deployments">
        The API accepts this sign-in only in local, test and CI environments. A deployment signs in
        through its identity provider.
      </Notice>
    </div>
  );
}
