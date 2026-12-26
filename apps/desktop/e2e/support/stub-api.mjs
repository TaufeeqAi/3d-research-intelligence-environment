/**
 * A stand-in for the research API that the desktop app under test talks to over real HTTP.
 * Every JSON answer is checked against the API contract; answers that do not match, and
 * requests the stub cannot answer, are recorded so a test can fail on them.
 *
 * Control endpoints (for the test runner, not the app):
 *   POST /__stub/reset  {"variant": "normal" | "api2" | "outdated"}
 *   GET  /__stub/state  -> calls, uploads, contract problems, unanswered requests
 *
 * Run alone for manual work: node apps/desktop/e2e/support/stub-api.mjs [--port 8787]
 */

import process from "node:process";
import { Buffer } from "node:buffer";
import { createHash } from "node:crypto";
import { createServer } from "node:http";
import { pathToFileURL } from "node:url";

import { checkJsonAnswer, checkSchema } from "./contract.mjs";
import * as data from "./data.mjs";

/** Origins of the desktop app's webview: Linux and macOS, then Windows. */
const DESKTOP_ORIGINS = new Set([
  "tauri://localhost",
  "http://tauri.localhost",
  "https://tauri.localhost",
]);

const VARIANTS = {
  normal: { api_version: "1", min_desktop_version: "0.1.0" },
  // A server whose API this app does not speak.
  api2: { api_version: "2", min_desktop_version: "0.1.0" },
  // A server that needs a newer desktop app.
  outdated: { api_version: "1", min_desktop_version: "99.0.0" },
  // A server that is up but cannot serve (its database is down, say).
  down: null,
};

function freshState(variant = "normal") {
  return {
    variant,
    calls: [],
    uploads: [],
    problems: [],
    unanswered: [],
    jobPolls: 0,
    uploadedTitle: null,
    asked: false,
  };
}

function readBody(request) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    request.on("data", (chunk) => chunks.push(chunk));
    request.on("end", () => resolve(Buffer.concat(chunks)));
    request.on("error", reject);
  });
}

/** The parts of a multipart/form-data body: headers and bytes of each. */
function multipartParts(body, contentType) {
  const match = /boundary=(?:"([^"]+)"|([^;]+))/i.exec(contentType ?? "");
  if (!match) return [];
  const boundary = Buffer.from(`--${match[1] ?? match[2]}`);
  const parts = [];
  let start = body.indexOf(boundary);
  while (start >= 0) {
    const next = body.indexOf(boundary, start + boundary.length);
    if (next < 0) break;
    // Each part: CRLF, headers, CRLF CRLF, content, CRLF, then the next boundary.
    const part = body.subarray(start + boundary.length + 2, next - 2);
    const split = part.indexOf("\r\n\r\n");
    if (split >= 0) {
      parts.push({
        headers: part.subarray(0, split).toString("utf8"),
        content: part.subarray(split + 4),
      });
    }
    start = next;
  }
  return parts;
}

function problem(status, title, detail, code) {
  return { type: "about:blank", title, status, detail, code };
}

/**
 * Starts the stub. Resolves with its address and a close function.
 */
export async function startStubApi({ port = 0, host = "127.0.0.1", log = () => {} } = {}) {
  let state = freshState();

  function cors(request, response) {
    const origin = request.headers.origin;
    if (origin && DESKTOP_ORIGINS.has(origin)) {
      response.setHeader("Access-Control-Allow-Origin", origin);
      response.setHeader("Vary", "Origin");
      response.setHeader("Access-Control-Expose-Headers", "X-Request-ID");
    }
  }

  function sendJson(request, response, pathname, status, body, { checked = true } = {}) {
    if (checked) {
      for (const message of checkJsonAnswer(request.method, pathname, status, body)) {
        state.problems.push(message);
        log(`contract: ${message}`);
      }
    }
    const text = JSON.stringify(body);
    response.writeHead(status, {
      "Content-Type": status >= 400 ? "application/problem+json" : "application/json",
      "Content-Length": Buffer.byteLength(text),
      "Cache-Control": "no-store",
    });
    response.end(text);
  }

  function sendEvents(response, events) {
    response.writeHead(200, {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-store",
    });
    for (const { event, data: payload } of events) {
      response.write(`event: ${event}\ndata: ${JSON.stringify(payload)}\n\n`);
    }
    response.end();
  }

  function sendBytes(response, contentType, bytes) {
    response.writeHead(200, {
      "Content-Type": contentType,
      "Content-Length": bytes.length,
      "Cache-Control": "no-store",
    });
    response.end(bytes);
  }

  /** The routes the app uses, as [method, pattern, handler]. */
  const workspacePath = (rest) => new RegExp(`^/api/v1/workspaces/${data.W}${rest}$`);
  const routes = [
    ["GET", /^\/api\/v1\/me$/, () => [200, data.account()]],
    ["GET", /^\/api\/v1\/workspaces$/, () => [200, data.workspaces()]],
    ["GET", workspacePath(""), () => [200, data.theWorkspace()]],
    ["GET", workspacePath("/overview"), () => [200, data.overview(Boolean(state.uploadedTitle))]],
    ["GET", workspacePath("/papers"), () => [200, data.papers(state.uploadedTitle)]],
    ["GET", workspacePath("/paper-versions"), () => [200, data.versionSummaries()]],
    ["GET", workspacePath(`/paper-versions/${data.VERSION}`), () => [200, data.paperVersion()]],
    [
      "GET",
      workspacePath(`/paper-versions/${data.VERSION}/parse-runs`),
      () => [200, data.parseRuns()],
    ],
    [
      "GET",
      workspacePath(`/parse-runs/${data.PARSE_RUN}/structure`),
      () => [200, data.structure()],
    ],
    ["GET", workspacePath(`/spans/${data.SPAN}`), () => [200, data.evidenceSpan()]],
    ["GET", workspacePath(`/spans/${data.SPAN}/resolution`), () => [200, data.spanResolution()]],
    [
      "GET",
      workspacePath("/ingestion-jobs"),
      () => [200, data.jobs(state.uploadedTitle ? currentStage() : null)],
    ],
    [
      "GET",
      workspacePath(`/ingestion-jobs/${data.UPLOADED_JOB}`),
      () => {
        state.jobPolls += 1;
        return [200, data.uploadJob(currentStage())];
      },
    ],
    ["GET", workspacePath("/projects"), () => [200, data.projects()]],
    ["GET", workspacePath("/deletions"), () => [200, data.deletions()]],
    ["GET", workspacePath(`/projects/${data.P}/papers`), () => [200, data.projectPapers()]],
    [
      "GET",
      workspacePath(`/projects/${data.P}/research-runs`),
      () => [200, data.researchRuns(state.asked)],
    ],
    ["GET", workspacePath("/graph/scene"), () => [200, data.scene()]],
    ["GET", workspacePath("/graph/scene/semantic"), () => [200, data.semantic()]],
  ];

  function currentStage() {
    const stages = data.INGESTION_STAGES;
    return stages[Math.min(state.jobPolls, stages.length - 1)];
  }

  async function handleApi(request, response, url, body) {
    const { pathname } = url;
    if (pathname === "/api/v1/meta") {
      const variant = VARIANTS[state.variant];
      if (!variant) {
        // Deliberately outside the contract: the app must cope with any failure here.
        return sendJson(
          request,
          response,
          pathname,
          503,
          problem(503, "Dependency unavailable", "the database is not reachable", "unavailable"),
          { checked: false },
        );
      }
      return sendJson(request, response, pathname, 200, {
        service: "research-api",
        version: "0.2.0",
        api_version: variant.api_version,
        min_desktop_version: variant.min_desktop_version,
        environment: "test",
        sign_in: { mode: "dev" },
      });
    }

    // Development sign-in: the header names a registered user.
    const subject = request.headers["x-dev-subject"];
    if (!subject) {
      return sendJson(
        request,
        response,
        pathname,
        401,
        problem(401, "Not authenticated", "credentials are required", "unauthenticated"),
      );
    }
    if (subject !== data.SUBJECT) {
      return sendJson(
        request,
        response,
        pathname,
        401,
        problem(
          401,
          "Not authenticated",
          "this identity is not registered or is not active",
          "unauthenticated",
        ),
      );
    }

    if (request.method === "POST" && pathname === `/api/v1/workspaces/${data.W}/uploads`) {
      const file = multipartParts(body, request.headers["content-type"]).find((part) =>
        /name="file"/.test(part.headers),
      );
      if (!file) {
        return sendJson(
          request,
          response,
          pathname,
          422,
          problem(422, "Invalid input", "a PDF file is required", "invalid_input"),
          { checked: false },
        );
      }
      const name = /filename="([^"]*)"/.exec(file.headers)?.[1] ?? "upload.pdf";
      state.uploads.push({
        name,
        size: file.content.length,
        sha256: createHash("sha256").update(file.content).digest("hex"),
        contentType: /content-type:\s*([^\r\n]+)/i.exec(file.headers)?.[1] ?? null,
      });
      state.uploadedTitle = name.replace(/\.pdf$/i, "");
      state.jobPolls = 0;
      return sendJson(request, response, pathname, 201, data.upload(file.content));
    }

    if (
      request.method === "POST" &&
      pathname === `/api/v1/workspaces/${data.W}/projects/${data.P}/research-runs/stream`
    ) {
      const events = data.researchRunEvents();
      for (const { event, data: payload } of events) {
        if (event !== "completed") continue;
        for (const message of checkSchema("ResearchRun", payload)) state.problems.push(message);
      }
      state.asked = true;
      return sendEvents(response, events);
    }

    if (
      request.method === "GET" &&
      pathname === `/api/v1/workspaces/${data.W}/assets/${data.ASSET}/content`
    ) {
      return sendBytes(response, "application/pdf", data.PAPER_PDF);
    }

    const route = routes.find(
      ([method, pattern]) => method === request.method && pattern.test(pathname),
    );
    if (route) {
      const [status, answer] = route[2]();
      return sendJson(request, response, pathname, status, answer);
    }

    state.unanswered.push(`${request.method} ${pathname}${url.search}`);
    log(`unanswered: ${request.method} ${pathname}${url.search}`);
    return sendJson(
      request,
      response,
      pathname,
      404,
      problem(404, "Not found", "the end-to-end stub does not serve this", "not_found"),
      { checked: false },
    );
  }

  async function handleControl(request, response, url, body) {
    if (request.method === "POST" && url.pathname === "/__stub/reset") {
      const { variant = "normal" } = body.length ? JSON.parse(body.toString("utf8")) : {};
      if (!(variant in VARIANTS)) {
        response.writeHead(400).end(`unknown variant ${variant}`);
        return;
      }
      state = freshState(variant);
      response.writeHead(204).end();
      return;
    }
    if (request.method === "POST" && url.pathname === "/__stub/variant") {
      const { variant } = JSON.parse(body.toString("utf8"));
      if (!(variant in VARIANTS)) {
        response.writeHead(400).end(`unknown variant ${variant}`);
        return;
      }
      state.variant = variant;
      response.writeHead(204).end();
      return;
    }
    if (request.method === "GET" && url.pathname === "/__stub/state") {
      const text = JSON.stringify(state);
      response.writeHead(200, { "Content-Type": "application/json" }).end(text);
      return;
    }
    response.writeHead(404).end();
  }

  const server = createServer(async (request, response) => {
    try {
      const url = new URL(request.url ?? "/", "http://stub.invalid");
      const body = await readBody(request);
      if (url.pathname.startsWith("/__stub/")) {
        await handleControl(request, response, url, body);
        return;
      }
      cors(request, response);
      if (request.method === "OPTIONS") {
        response.writeHead(204, {
          "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE",
          "Access-Control-Allow-Headers":
            "authorization, content-type, x-dev-subject, x-request-id",
          "Access-Control-Max-Age": "600",
        });
        response.end();
        return;
      }
      state.calls.push({
        method: request.method,
        path: url.pathname,
        subject: request.headers["x-dev-subject"] ?? null,
        origin: request.headers.origin ?? null,
      });
      await handleApi(request, response, url, body);
    } catch (error) {
      log(`stub error: ${error instanceof Error ? error.stack : String(error)}`);
      if (!response.headersSent) response.writeHead(500);
      response.end();
    }
  });

  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, host, resolve);
  });
  const address = server.address();
  const url = `http://${host}:${address.port}`;
  return {
    url,
    close: () => new Promise((resolve) => server.close(() => resolve())),
  };
}

// Started directly: serve until stopped.
if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) {
  const index = process.argv.indexOf("--port");
  const port = index >= 0 ? Number(process.argv[index + 1]) : 8787;
  const stub = await startStubApi({ port, log: (line) => console.log(line) });
  console.log(`stub API listening on ${stub.url}`);
}
