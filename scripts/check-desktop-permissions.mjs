#!/usr/bin/env node
// Checks the desktop app's native surface against its permission register (ADR-029):
// - every permission a capability grants is listed in apps/desktop/PERMISSIONS.md, and every
//   listed one is granted;
// - there is one capability, "default", in a JSON file under src-tauri/capabilities (Tauri also
//   loads .json5 and .toml files from any folder there; those are refused, as this check cannot
//   read them), and the Tauri configuration enables it by name only, never inline;
// - no plugin JavaScript API is granted (only core events and the app's own commands);
// - no capability allows remote URLs or windows other than the main one;
// - every app command declared in build.rs is granted, and every granted command is declared;
// - no forbidden plugin is named in Cargo.toml (in any table, renamed or not) or used in the
//   Rust sources, and none is in Cargo.lock unless PERMISSIONS.md lists it as pulled in by
//   another plugin, and only that plugin pulls it in.
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { basename, dirname, extname, join, relative, sep } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const desktop = join(root, "apps", "desktop");
const tauri = join(desktop, "src-tauri");

const FORBIDDEN_PLUGINS = [
  "tauri-plugin-shell",
  "tauri-plugin-fs",
  "tauri-plugin-http",
  "tauri-plugin-process",
  "tauri-plugin-opener",
];
const ALLOWED_CORE = new Set(["core:event:allow-listen", "core:event:allow-unlisten"]);
// What Tauri loads from capabilities/**: these extensions, except in folders named "schemas".
const CAPABILITY_EXTENSIONS = new Set([".json", ".json5", ".toml"]);
// The configuration and the platform files Tauri merges into it.
const CONFIG_FILES = [
  "tauri.conf.json",
  ...["windows", "macos", "linux", "android", "ios"].map((os) => `tauri.${os}.conf.json`),
];
// Configuration formats Tauri can also read, which this check cannot.
const OTHER_CONFIG = /^(tauri(\.[a-z]+)?\.conf\.json5|Tauri(\.[a-z]+)?\.toml)$/i;

const problems = [];
const shown = (path) => relative(root, path).split(sep).join("/");

function* files(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) yield* files(path);
    else yield path;
  }
}

// The register: the table before the first "## " heading, then the plugin crates that other
// plugins pull in.
const register = new Set();
const transitive = new Map();
let registerSection = "";
for (const line of readFileSync(join(desktop, "PERMISSIONS.md"), "utf8").split(/\r?\n/)) {
  if (line.startsWith("## ")) {
    registerSection = line.slice(3).trim().toLowerCase();
    continue;
  }
  const cells = line.startsWith("|") ? line.split("|").slice(1, -1) : [];
  const first = /^\s*`([^`]+)`\s*$/.exec(cells[0] ?? "")?.[1];
  if (!first) continue;
  if (registerSection === "") register.add(first);
  else if (registerSection.startsWith("plugin crates")) {
    const via = [...(cells[1] ?? "").matchAll(/`([^`]+)`/g)].map((match) => match[1]);
    transitive.set(first, new Set(via));
  }
}

// Capabilities.
const capabilitiesDir = join(tauri, "capabilities");
const capabilities = new Map();
const granted = new Set();

function checkCapability(file, capability) {
  const id = capability?.identifier;
  if (typeof id !== "string") {
    problems.push(`${file}: a capability without an identifier`);
    return;
  }
  if (capabilities.has(id)) problems.push(`${file}: capability "${id}" is defined twice`);
  capabilities.set(id, file);
  if (id !== "default") {
    problems.push(`${file}: only the capability "default" may exist (found "${id}")`);
  }
  if (capability.remote) problems.push(`${file}: capabilities must not allow remote URLs`);
  if (capability.webviews) problems.push(`${file}: grant to the main window, not to webviews`);
  const windows = capability.windows ?? [];
  if (windows.length !== 1 || windows[0] !== "main") {
    problems.push(
      `${file}: only the "main" window may hold permissions (found ${JSON.stringify(windows)})`,
    );
  }
  for (const entry of capability.permissions ?? []) {
    const permission = typeof entry === "string" ? entry : entry?.identifier;
    if (typeof permission !== "string") {
      problems.push(`${file}: unreadable permission ${JSON.stringify(entry)}`);
      continue;
    }
    if (typeof entry !== "string") problems.push(`${file}: ${permission} must not carry scopes`);
    granted.add(permission);
  }
}

for (const path of files(capabilitiesDir)) {
  const extension = extname(path);
  if (!CAPABILITY_EXTENSIONS.has(extension)) continue;
  if (basename(dirname(path)) === "schemas") continue;
  const file = shown(path);
  if (extension !== ".json") {
    problems.push(`${file}: capability files must be JSON so this check can read them`);
    continue;
  }
  let parsed;
  try {
    parsed = JSON.parse(readFileSync(path, "utf8"));
  } catch {
    problems.push(`${file}: not valid JSON`);
    continue;
  }
  // A file holds one capability, a list of them, or { "capabilities": [...] }.
  const list = Array.isArray(parsed)
    ? parsed
    : parsed && !("identifier" in parsed) && Array.isArray(parsed.capabilities)
      ? parsed.capabilities
      : [parsed];
  for (const capability of list) checkCapability(file, capability);
}
if (!capabilities.has("default"))
  problems.push(`no capability "default" in ${shown(capabilitiesDir)}`);

// The configuration enables capabilities by name; an inline one would bypass the files above.
for (const name of readdirSync(tauri)) {
  if (OTHER_CONFIG.test(name)) {
    problems.push(`${shown(join(tauri, name))}: use JSON configuration so this check can read it`);
  }
}
for (const name of CONFIG_FILES) {
  const path = join(tauri, name);
  if (!existsSync(path)) {
    if (name === "tauri.conf.json") problems.push(`${shown(path)} is missing`);
    continue;
  }
  const enabled = JSON.parse(readFileSync(path, "utf8"))?.app?.security?.capabilities;
  if (enabled === undefined && name !== "tauri.conf.json") continue;
  if (!Array.isArray(enabled) || enabled.length !== 1 || enabled[0] !== "default") {
    const found = Array.isArray(enabled)
      ? enabled.map((entry) => (typeof entry === "string" ? entry : "an inline capability"))
      : enabled;
    problems.push(
      `${shown(path)}: app.security.capabilities must be ["default"] (found ${JSON.stringify(found)})`,
    );
  }
}

// Granted permissions against the register.
for (const id of granted) {
  if (!register.has(id)) problems.push(`granted but not in PERMISSIONS.md: ${id}`);
  if (id.includes(":") && !ALLOWED_CORE.has(id)) {
    problems.push(`plugin or core permission granted to the webview: ${id}`);
  }
}
for (const id of register) {
  if (!granted.has(id)) problems.push(`listed in PERMISSIONS.md but not granted: ${id}`);
}

// App commands declared in build.rs.
const build = readFileSync(join(tauri, "build.rs"), "utf8");
const manifest = /commands\(&\[([\s\S]*?)\]\)/.exec(build);
const declared = new Set(
  manifest ? [...manifest[1].matchAll(/"([a-z0-9_]+)"/g)].map((match) => match[1]) : [],
);
if (declared.size === 0) problems.push("build.rs declares no app commands");
const grantedCommands = new Set(
  [...granted]
    .filter((id) => id.startsWith("allow-"))
    .map((id) => id.slice(6).replaceAll("-", "_")),
);
for (const command of declared) {
  if (!grantedCommands.has(command)) problems.push(`command declared but not granted: ${command}`);
}
for (const command of grantedCommands) {
  if (!declared.has(command))
    problems.push(`permission for an undeclared command: allow-${command}`);
}

// Cargo.toml: any mention, comments included, in any table, under any name. Cargo treats "-"
// and "_" alike in crate names.
const word = (name) => new RegExp(`(^|[^a-z0-9-])${name}($|[^a-z0-9-])`, "m");
const manifestText = readFileSync(join(tauri, "Cargo.toml"), "utf8")
  .toLowerCase()
  .replaceAll("_", "-");
for (const plugin of FORBIDDEN_PLUGINS) {
  if (word(plugin).test(manifestText))
    problems.push(`Cargo.toml names a forbidden plugin: ${plugin}`);
}

// Rust sources: a forbidden plugin is never registered or called.
for (const path of [join(tauri, "build.rs"), ...files(join(tauri, "src"))]) {
  if (extname(path) !== ".rs") continue;
  const source = readFileSync(path, "utf8");
  for (const plugin of FORBIDDEN_PLUGINS) {
    if (new RegExp(`\\b${plugin.replaceAll("-", "_")}\\b`).test(source)) {
      problems.push(`${shown(path)} uses a forbidden plugin: ${plugin}`);
    }
  }
}

// Cargo.lock: forbidden plugins only where PERMISSIONS.md allows them, and only through the
// plugins it names.
const lockPackages = readFileSync(join(tauri, "Cargo.lock"), "utf8")
  .split(/^\[\[package\]\]\s*$/m)
  .slice(1)
  .map((block) => ({
    name: /^name = "([^"]+)"/m.exec(block)?.[1],
    dependencies: [
      ...(/^dependencies = \[([\s\S]*?)^\]/m.exec(block)?.[1] ?? "").matchAll(/"([^" ]+)/g),
    ].map((match) => match[1]),
  }));
for (const plugin of FORBIDDEN_PLUGINS) {
  if (!lockPackages.some((pkg) => pkg.name === plugin)) {
    if (transitive.has(plugin)) {
      problems.push(`PERMISSIONS.md allows ${plugin}, which Cargo.lock no longer contains`);
    }
    continue;
  }
  const via = transitive.get(plugin);
  if (!via) {
    problems.push(`Cargo.lock contains a forbidden plugin: ${plugin}`);
    continue;
  }
  for (const pkg of lockPackages) {
    if (pkg.dependencies.includes(plugin) && !via.has(pkg.name)) {
      problems.push(
        `${pkg.name} pulls in ${plugin}; PERMISSIONS.md allows it only through ${[...via].join(", ")}`,
      );
    }
  }
}

if (problems.length > 0) {
  console.error("Desktop permission check failed:");
  for (const problem of problems) console.error(`  - ${problem}`);
  process.exit(1);
}
const allowed = [...transitive.keys()].join(", ") || "none";
console.log(
  `Desktop permissions match the register: ${granted.size} granted, ${declared.size} app commands, no forbidden plugins (pulled in by other plugins, never registered: ${allowed}).`,
);
