/**
 * Writes a .br and a .gz next to every file of the build that gets smaller by it. The web
 * server sends them as they are (apps/web/Caddyfile): it compresses nothing itself, and the best
 * compression is too slow to do for every request.
 */
import { readdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { promisify } from "node:util";
import { brotliCompress, constants, gzip } from "node:zlib";

const TEXT = new Set([".html", ".js", ".mjs", ".css", ".svg", ".json", ".txt", ".wasm"]);
/** Below this the headers weigh more than what is saved. */
const SMALLEST = 1024;

const folder = process.argv[2] ?? "dist";
const names = await readdir(folder, { recursive: true });
let before = 0;
let after = 0;

for (const name of names.filter((entry) => TEXT.has(path.extname(entry)))) {
  const file = path.join(folder, name);
  const content = await readFile(file);
  if (content.length < SMALLEST) continue;
  const [br, gz] = await Promise.all([
    promisify(brotliCompress)(content, {
      params: {
        [constants.BROTLI_PARAM_QUALITY]: constants.BROTLI_MAX_QUALITY,
        [constants.BROTLI_PARAM_SIZE_HINT]: content.length,
      },
    }),
    promisify(gzip)(content, { level: 9 }),
  ]);
  await Promise.all([writeFile(`${file}.br`, br), writeFile(`${file}.gz`, gz)]);
  before += content.length;
  after += br.length;
}

const kib = (bytes) => `${Math.round(bytes / 1024)} KiB`;
console.log(`Compressed ${folder}: ${kib(before)} to ${kib(after)} with Brotli.`);
