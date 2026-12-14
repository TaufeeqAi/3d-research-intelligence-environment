import type { ClaimSummary } from "@research/api-client";

import { humanize } from "../../lib/format";
import { useVersionNames } from "../../lib/hooks";
import { CLAIM_LIMIT } from "./hooks";

interface Group {
  key: string;
  label: string;
  claims: ClaimSummary[];
}

function optionText(claim: ClaimSummary): string {
  return claim.accepted
    ? claim.proposition
    : `${claim.proposition} (${humanize(claim.review_status)})`;
}

/**
 * A select over the claims in a project's scope, grouped by where each was made: the project
 * itself, or a paper version named by its title and label.
 */
export function ClaimPicker({
  workspaceId,
  id,
  label,
  claims,
  value,
  onChange,
  required = false,
}: {
  workspaceId: string;
  id: string;
  label: string;
  claims: ClaimSummary[];
  value: string;
  onChange: (claimId: string) => void;
  required?: boolean;
}) {
  const names = useVersionNames(
    workspaceId,
    claims.map((claim) => claim.paper_version_id),
  );
  const groups = new Map<string, Group>();
  for (const claim of claims) {
    const version = claim.paper_version_id;
    const key = version ?? "project";
    let group = groups.get(key);
    if (!group) {
      const named = version ? names.data?.get(version) : undefined;
      group = {
        key,
        label: !version
          ? "Asserted in this project"
          : named
            ? `${named.paper_title}, ${named.version_label}`
            : "From a paper of this project",
        claims: [],
      };
      groups.set(key, group);
    }
    group.claims.push(claim);
  }
  const ordered = [...groups.values()].sort((a, b) =>
    a.key === "project" ? -1 : b.key === "project" ? 1 : a.label.localeCompare(b.label),
  );
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <select
        id={id}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        required={required}
      >
        <option value="">Choose a claim</option>
        {ordered.map((group) => (
          <optgroup key={group.key} label={group.label}>
            {group.claims.map((claim) => (
              <option key={claim.id} value={claim.id}>
                {optionText(claim)}
              </option>
            ))}
          </optgroup>
        ))}
      </select>
    </div>
  );
}

/** Says that the picker offers only the first claims in scope, when it does. */
export function ClaimLimitNote({ truncated }: { truncated: boolean }) {
  if (!truncated) return null;
  return (
    <p className="muted small no-margin">
      Only the first {CLAIM_LIMIT} claims in scope are offered here.
    </p>
  );
}
