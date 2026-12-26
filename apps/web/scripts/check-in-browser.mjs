/**
 * Opens pages of the served web app in a real browser and reports everything the Content
 * Security Policy stopped, every script error, and how many requests of each class the pages
 * made (the names of the limits in ADR-034).
 *
 *   node apps/web/scripts/check-in-browser.mjs http://127.0.0.1:8088 /sign-in
 *   DEV_SUBJECT=<subject> SCREENSHOTS=<folder> \
 *     node apps/web/scripts/check-in-browser.mjs http://127.0.0.1:8088 /w/<id>/library /w/<id>/map
 *
 * DEV_SUBJECT signs in to a server in development mode. WITHOUT_API=1 is for a web server that
 * has no API behind it: failed requests to /api are then no error.
 */
import { writeFile } from "node:fs/promises";
import path from "node:path";

import { openBrowser, sleep } from "./browser.mjs";

const [base, ...pages] = process.argv.slice(2);
const { DEV_SUBJECT: subject, SCREENSHOTS: screenshots, WITHOUT_API: withoutApi } = process.env;

const browser = await openBrowser();
const problems = [];
const classes = {};
const working = new Set();
let current = "";
let changed = Date.now();

browser.listen(({ method, params, sessionId }) => {
  if (method === "Target.attachedToTarget") {
    // A worker has a policy, a console and errors of its own.
    for (const domain of ["Runtime.enable", "Log.enable"]) {
      browser.command(domain, {}, params.sessionId).catch(() => undefined);
    }
  } else if (method === "Log.entryAdded" && params.entry.level === "error") {
    const { source, url, text } = params.entry;
    const expected = withoutApi && source === "network" && url?.startsWith(`${base}/api/`);
    if (!expected) problems.push(`${current}: ${text}`);
  } else if (method === "Runtime.exceptionThrown") {
    const { exception, text } = params.exceptionDetails;
    problems.push(`${current}: ${exception?.description ?? text}`);
  } else if (method === "Network.requestWillBeSent") {
    working.add(params.requestId + (sessionId ?? ""));
    changed = Date.now();
  } else if (method === "Network.loadingFinished" || method === "Network.loadingFailed") {
    working.delete(params.requestId + (sessionId ?? ""));
    changed = Date.now();
  } else if (method === "Network.responseReceived") {
    const { headers } = params.response;
    const header = Object.keys(headers).find((name) => name.toLowerCase() === "ratelimit-policy");
    const name = header && /^"([^"]+?)(?:-tenant)?"/.exec(headers[header])[1];
    if (name) classes[name] = (classes[name] ?? 0) + 1;
  }
});

for (const domain of ["Page.enable", "Runtime.enable", "Log.enable", "Network.enable"]) {
  await browser.page(domain);
}
await browser.page("Target.setAutoAttach", {
  autoAttach: true,
  waitForDebuggerOnStart: false,
  flatten: true,
});
if (subject) {
  await browser.page("Page.addScriptToEvaluateOnNewDocument", {
    source: `try { localStorage.setItem("ri.devSubject", ${JSON.stringify(subject)}) } catch {}`,
  });
}

for (const [index, page] of pages.entries()) {
  current = page;
  await browser.page("Page.navigate", { url: new URL(page, base).href });
  const until = Date.now() + 20_000;
  await sleep(1000);
  while (Date.now() < until && (working.size > 0 || Date.now() - changed < 1000)) await sleep(100);
  const text = await browser.evaluate("document.body.innerText");
  if (text.trim().length < 20) problems.push(`${page}: the page is empty`);
  console.log(`${page}: ${text.trim().replace(/\s+/g, " ").slice(0, 100)}`);
  if (screenshots) {
    const { data } = await browser.page("Page.captureScreenshot");
    await writeFile(path.join(screenshots, `page-${index}.png`), Buffer.from(data, "base64"));
  }
}

// The check has to notice what it looks for, or its silence means nothing.
const found = problems.splice(0);
current = "a forbidden script";
await browser.evaluate(`{
  const script = document.createElement("script");
  script.textContent = "window.ranAnyway = true";
  document.head.append(script);
}`);
await sleep(300);
if (await browser.evaluate("window.ranAnyway === true")) found.push("an inline script ran");
if (!problems.some((problem) => /Content Security Policy/.test(problem))) {
  found.push("this check does not see what the policy stops");
}
await browser.close();

console.log("requests by class:", classes);
for (const problem of found) console.log(`FAIL  ${problem}`);
if (found.length === 0) console.log("ok    nothing was stopped by the policy, and no errors");
process.exitCode = found.length === 0 ? 0 : 1;
