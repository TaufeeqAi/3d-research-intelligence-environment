import type {
  ModelProvider,
  ProviderCredential,
  TaskChoice,
  TaskSetting,
  WorkspaceAiSettings,
} from "@research/api-client";
import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";

import { unwrap } from "../../lib/api";
import { useApi } from "../../session";

export type TaskName = TaskSetting["task"];
export type ProviderId = ModelProvider["id"];
export type Scope = "organization" | "workspace";

/** The organization's keys and what each task uses in one workspace. */
export function useAiSettings(workspaceId: string) {
  const api = useApi();
  return useQuery({
    queryKey: ["w", workspaceId, "ai"],
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/workspaces/{workspace_id}/ai", {
          params: { path: { workspace_id: workspaceId } },
        }),
      ),
  });
}

export function useModelProviders() {
  const api = useApi();
  return useQuery({
    queryKey: ["ai-providers"],
    queryFn: () => unwrap(api.GET("/api/v1/ai/providers")),
    staleTime: 30 * 60_000,
  });
}

/** The models a stored key can use, as its provider lists them. */
export function useCredentialModels(organizationId: string, credentialId: string | undefined) {
  const api = useApi();
  return useQuery({
    queryKey: ["ai-models", organizationId, credentialId],
    enabled: Boolean(credentialId),
    staleTime: 5 * 60_000,
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/organizations/{organization_id}/ai/credentials/{credential_id}/models", {
          params: {
            path: { organization_id: organizationId, credential_id: credentialId ?? "" },
          },
        }),
      ),
  });
}

/**
 * Keys and choices belong to the organization, so a change shows in every workspace of it: the
 * settings of every workspace are loaded again, and the model lists of changed keys.
 */
export function useRefreshAiSettings(): () => Promise<void> {
  const queryClient = useQueryClient();
  return () => refreshAiSettings(queryClient);
}

export async function refreshAiSettings(queryClient: QueryClient): Promise<void> {
  await Promise.all([
    queryClient.invalidateQueries({
      predicate: (query) => query.queryKey[0] === "w" && query.queryKey[2] === "ai",
    }),
    queryClient.invalidateQueries({ queryKey: ["ai-models"] }),
  ]);
}

const PROVIDER_NAMES: Record<ProviderId, string> = {
  anthropic: "Anthropic",
  openai: "OpenAI",
  gemini: "Google Gemini",
  groq: "Groq",
  openrouter: "OpenRouter",
  together: "Together AI",
  mistral: "Mistral",
  deepseek: "DeepSeek",
  cerebras: "Cerebras",
  huggingface: "Hugging Face",
  ollama: "Ollama",
  openai_compatible: "OpenAI-compatible endpoint",
};

export function providerName(provider: ProviderId | null | undefined): string {
  return provider ? PROVIDER_NAMES[provider] : "Unknown provider";
}

export const SOURCE_LABEL: Record<TaskSetting["source"], string> = {
  workspace: "This workspace",
  organization: "Organization",
  server: "Server default",
};

/** How a choice reads on screen: "Groq · llama-3.3-70b", or the name of the built-in rules. */
export function choiceLabel(
  task: TaskSetting,
  choice: TaskChoice,
  credentials: readonly ProviderCredential[],
): string {
  if (choice.kind === "model") {
    const credential = credentials.find((item) => item.id === choice.credential_id);
    const where = credential ? credential.label : providerName(choice.provider);
    const owner = choice.credential_id ? "" : " (server key)";
    return `${where} · ${choice.model ?? "?"}${owner}`;
  }
  if (choice.kind === "none" && !task.kinds.includes("none")) return "Turned off on this server";
  return task.builtin_name;
}

/** What a scope inherits when it has no choice of its own. */
export function inherited(
  scope: Scope,
  task: TaskSetting,
  settings: WorkspaceAiSettings,
): { choice: TaskChoice; from: string } {
  if (scope === "workspace" && task.organization) {
    return { choice: task.organization, from: settings.organization_name || "the organization" };
  }
  return { choice: task.server, from: "the server's configuration" };
}
