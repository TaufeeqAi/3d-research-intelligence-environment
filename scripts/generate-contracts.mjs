// Regenerates the API contract and the typed client:
//   1. backend  -> packages/contracts/openapi.json   (FastAPI's OpenAPI document)
//   2. contracts -> packages/api-client/src/generated/schema.ts   (openapi-typescript)
//
// Run after changing any API route or schema:  pnpm contracts:generate
// CI runs this and fails if the committed files differ from the generated ones.

import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function run(command, args, cwd) {
  // A shell resolves pnpm.cmd and uv.exe on Windows. The command line is built from the fixed
  // arguments below (no user input, no spaces), so passing it as one string is safe.
  const result = spawnSync([command, ...args].join(" "), { cwd, stdio: "inherit", shell: true });
  if (result.status !== 0) {
    console.error(`\n${command} ${args.join(" ")} failed`);
    process.exit(result.status ?? 1);
  }
}

run(
  "uv",
  ["run", "python", "-m", "app.openapi_export", "../packages/contracts/openapi.json"],
  path.join(root, "backend"),
);
run("pnpm", ["--filter", "@research/api-client", "generate"], root);
console.log("\nContracts regenerated.");
