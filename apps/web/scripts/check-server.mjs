/**
 * Checks the container that serves the web app (apps/web/Dockerfile) from outside: the headers
 * of every kind of answer, compression, caching, and what it passes on to the API.
 *
 *   node apps/web/scripts/check-server.mjs http://127.0.0.1:8088 18099
 *
 * The second argument is the port on which this script plays the API; the container has to be
 * started with WEB_API_UPSTREAM pointing at it.
 */
import assert from "node:assert/strict";
import http from "node:http";
import { brotliDecompressSync, gunzipSync } from "node:zlib";

const [base, stubPort] = [new URL(process.argv[2]), Number(process.argv[3])];

/** Sends one request as written. fetch() would clean up the address and decompress the answer. */
function send(path, { method = "GET", headers = {}, body } = {}) {
  return new Promise((resolve, reject) => {
    const request = http.request(
      { host: base.hostname, port: base.port, path, method, headers, agent: false },
      (response) => {
        const parts = [];
        const times = [];
        response.on("data", (part) => {
          parts.push(part);
          times.push(Date.now());
        });
        response.on("end", () =>
          resolve({
            status: response.statusCode,
            headers: response.headers,
            distinct: response.headersDistinct,
            body: Buffer.concat(parts),
            times,
          }),
        );
        response.on("error", reject);
      },
    );
    request.on("error", reject);
    request.end(body);
  });
}

// -------------------------------------------------------------------------- the part of the API
const API_POLICY = "default-src 'none'";
const api = http.createServer((request, response) => {
  response.setHeader("Content-Security-Policy", API_POLICY);
  response.setHeader("Cache-Control", "no-store");
  if (request.url === "/api/v1/stream") {
    response.setHeader("Content-Type", "text/event-stream");
    response.write("event: started\ndata: 1\n\n");
    setTimeout(() => response.end("event: completed\ndata: 2\n\n"), 700);
    return;
  }
  let size = 0;
  request.on("data", (part) => (size += part.length));
  request.on("end", () => {
    response.setHeader("Content-Type", "application/json");
    response.end(JSON.stringify({ url: request.url, headers: request.headers, size }));
  });
});

// ------------------------------------------------------------------------------------ checks
const checks = {
  async "every answer has the headers that protect the page"() {
    const answers = {
      page: await send("/"),
      "a page of the app": await send("/w/1/library"),
      script: await send("/theme-init.js"),
      "a missing script": await send("/assets/gone-12345678.js"),
      "a wrong method": await send("/", { method: "POST" }),
      "headers that are too long": await send("/", { headers: { "x-long": "x".repeat(60_000) } }),
    };
    assert.deepEqual(
      Object.values(answers).map((answer) => answer.status),
      [200, 200, 200, 404, 405, 431],
    );
    delete answers["headers that are too long"]; // refused before any route is known
    for (const [name, { headers, distinct }] of Object.entries(answers)) {
      const policy = headers["content-security-policy"];
      assert.equal(distinct["content-security-policy"]?.length, 1, name);
      const scripts = /script-src ([^;]+)/.exec(policy)[1];
      assert.equal(scripts, "'self'", name);
      for (const rule of ["frame-ancestors 'none'", "object-src 'none'", "base-uri 'self'"]) {
        assert.ok(policy.includes(rule), `${name}: ${rule}`);
      }
      assert.equal(headers["x-content-type-options"], "nosniff", name);
      assert.equal(headers["referrer-policy"], "same-origin", name);
      assert.equal(headers["cross-origin-opener-policy"], "same-origin", name);
      assert.match(headers["permissions-policy"], /camera=\(\)/, name);
    }
  },

  async "nothing says which server it is"() {
    for (const path of ["/", "/api/v1/echo", "/assets/gone.js"]) {
      const { headers } = await send(path);
      for (const name of ["server", "via", "x-powered-by"]) assert.equal(headers[name], undefined);
    }
  },

  async "the page runs no script of its own"() {
    const html = (await send("/")).body.toString();
    for (const [, attributes, content] of html.matchAll(/<script([^>]*)>([\s\S]*?)<\/script>/g)) {
      assert.match(attributes, /src="\/[^/]/);
      assert.equal(content.trim(), "");
    }
    assert.doesNotMatch(html, /\son\w+=/);
  },

  async "files with a hash are kept, and the page is asked for again"() {
    const page = await send("/");
    assert.equal(page.headers["cache-control"], "no-cache");
    assert.equal((await send("/w/1/map")).headers["cache-control"], "no-cache");
    assert.ok(page.body.equals((await send("/w/1/map")).body));
    const assets = [...page.body.toString().matchAll(/"(\/assets\/[^"]+)"/g)].map(([, p]) => p);
    assert.ok(assets.length >= 2);
    for (const asset of assets) {
      const { headers, status } = await send(asset);
      assert.equal(status, 200);
      assert.equal(headers["cache-control"], "public, max-age=31536000, immutable");
      assert.match(headers["content-type"], /^text\/(javascript|css)/);
    }
    assert.equal((await send("/assets/gone.js")).headers["cache-control"], "no-store");
    const again = await send("/", { headers: { "if-none-match": page.headers.etag } });
    assert.equal(again.status, 304);
  },

  async "files are sent compressed to those who can read it"() {
    const page = (await send("/")).body.toString();
    const script = /src="(\/assets\/[^"]+\.js)"/.exec(page)[1];
    const plain = await send(script);
    assert.equal(plain.headers["content-encoding"], undefined);
    for (const [encoding, unpack] of [
      ["br", brotliDecompressSync],
      ["gzip", gunzipSync],
    ]) {
      const packed = await send(script, { headers: { "accept-encoding": encoding } });
      assert.equal(packed.headers["content-encoding"], encoding);
      assert.match(packed.headers.vary ?? "", /accept-encoding/i);
      assert.equal(packed.headers["content-type"], plain.headers["content-type"]);
      assert.ok(packed.body.length < plain.body.length / 2);
      assert.ok(unpack(packed.body).equals(plain.body));
    }
  },

  async "no file outside of the app is served"() {
    for (const path of [
      "/../etc/passwd",
      "/..%2f..%2fetc/passwd",
      "/%2e%2e/%2e%2e/etc/caddy/Caddyfile",
      "/assets/../../etc/caddy/Caddyfile",
      "/assets/..%2f..%2fetc%2fpasswd",
      "/assets/",
    ]) {
      const { body } = await send(path);
      assert.doesNotMatch(body.toString(), /root:|WEB_API_UPSTREAM/, path);
    }
  },

  async "https is only insisted on where there is https"() {
    assert.equal((await send("/")).headers["strict-transport-security"], undefined);
    const secure = await send("/", { headers: { "x-forwarded-proto": "https" } });
    assert.match(secure.headers["strict-transport-security"], /^max-age=\d{8}/);
  },

  async "the API gets the request as it was, with the address this server saw"() {
    const { headers, distinct, body } = await send("/api/v1/echo?q=%C3%A4&x=1", {
      headers: {
        host: "research.example.org",
        origin: "https://research.example.org",
        authorization: "Bearer not-a-real-token",
        "x-forwarded-for": "198.51.100.1",
      },
    });
    const seen = JSON.parse(body);
    assert.equal(seen.url, "/api/v1/echo?q=%C3%A4&x=1");
    assert.equal(seen.headers.host, "research.example.org");
    assert.equal(seen.headers.origin, "https://research.example.org");
    assert.equal(seen.headers.authorization, "Bearer not-a-real-token");
    assert.ok(seen.headers["x-forwarded-for"]);
    assert.ok(!seen.headers["x-forwarded-for"].includes("198.51.100.1"), "believed the client");
    assert.deepEqual(distinct["content-security-policy"], [API_POLICY]);
    assert.equal(headers["cache-control"], "no-store");
  },

  async "a streamed answer arrives event by event"() {
    const { times, body } = await send("/api/v1/stream");
    assert.match(body.toString(), /started[\s\S]*completed/);
    assert.ok(times.at(-1) - times[0] > 400, "both events came together");
  },

  async "a server without its API says so, and nothing else about itself"() {
    const { port } = api.address();
    api.closeAllConnections();
    await new Promise((resolve) => api.close(resolve));
    try {
      const { status, headers } = await send("/api/v1/echo");
      assert.equal(status, 502);
      assert.equal(headers.server, undefined);
      assert.equal(headers["cache-control"], "no-store");
      assert.match(headers["content-security-policy"], /frame-ancestors 'none'/);
    } finally {
      await new Promise((resolve) => api.listen(port, "0.0.0.0", resolve));
    }
  },

  async "an upload is passed on whole"() {
    const { body } = await send("/api/v1/w/1/uploads", {
      method: "POST",
      body: Buffer.alloc(20 * 1024 * 1024, 1),
    });
    assert.equal(JSON.parse(body).size, 20 * 1024 * 1024);
  },
};

await new Promise((resolve) => api.listen(stubPort, "0.0.0.0", resolve));
let failed = 0;
for (const [name, check] of Object.entries(checks)) {
  try {
    await check();
    console.log(`ok    ${name}`);
  } catch (error) {
    failed += 1;
    console.log(`FAIL  ${name}\n      ${String(error.message).replaceAll("\n", "\n      ")}`);
  }
}
api.close();
api.closeAllConnections();
process.exitCode = failed ? 1 : 0;
