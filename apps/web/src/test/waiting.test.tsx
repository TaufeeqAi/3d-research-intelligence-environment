import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { jobInterval } from "../features/library/jobInterval";
import { ApiError, errorMessage, retryAfterOf } from "../lib/api";
import { appQueryClient } from "../lib/queryClient";
import { pause, retryQuery, retryQueryDelay, waitBeforeRetry } from "../lib/waiting";
import { fakeApi, type FakeApi } from "./fakeApi";
import { job, me, paper, version, W, workspace } from "./fixtures";
import { renderApp } from "./render";
import { renderRoot } from "./renderRoot";

afterEach(() => {
  vi.useRealTimers();
  cleanup();
});

// What the app does when the server asks it to wait (SEC-RQ-1, ADR-034).

const UPLOADS = "POST /api/v1/workspaces/:w/uploads";
const PAPERS = "GET /api/v1/workspaces/:w/papers";

function refusal(seconds: number | string, status = 429): Response {
  return new Response(
    JSON.stringify({
      type: "about:blank",
      title: "Too many requests",
      status,
      detail: `You have reached the limit. Try again in ${seconds} seconds.`,
      code: "rate_limited",
    }),
    {
      status,
      headers: { "content-type": "application/problem+json", "retry-after": String(seconds) },
    },
  );
}

function library(routes: Parameters<typeof fakeApi>[0] = {}): FakeApi {
  return fakeApi({
    "GET /api/v1/me": { body: me() },
    "GET /api/v1/workspaces/:w": { body: workspace() },
    [PAPERS]: { body: { items: [], total: 0 } },
    "GET /api/v1/workspaces/:w/ingestion-jobs/:job": { body: job({ state: "COMPLETED" }) },
    ...routes,
  });
}

const uploaded = {
  status: 201,
  body: { paper_id: paper().id, version: version(), job: job({ state: "PARSING" }), created: true },
};

function pdf(name: string): File {
  return new File(["%PDF-1.7"], name, { type: "application/pdf" });
}

describe("reading how long to wait", () => {
  it.each([
    ["7", 7],
    ["0", 0],
    [null, null],
    ["soon", null],
  ])("from the header %s", (header, seconds) => {
    const headers = header === null ? undefined : { "retry-after": header };
    expect(retryAfterOf(new Response(null, { status: 429, headers }))).toBe(seconds);
  });

  it("from a date that a proxy wrote", () => {
    vi.useFakeTimers({ now: new Date("2026-12-24T10:00:00Z") });
    const headers = { "retry-after": "Thu, 24 Dec 2026 10:00:30 GMT" };
    expect(retryAfterOf(new Response(null, { status: 503, headers }))).toBe(30);
  });

  it("says it in a sentence when only a proxy answered", () => {
    expect(errorMessage(new ApiError(429, null, 12))).toBe(
      "Too many requests. Try again in 12 seconds.",
    );
    expect(errorMessage(new ApiError(429, null, 600))).toBe(
      "Too many requests. Try again in 10 minutes.",
    );
    expect(errorMessage(new ApiError(429, null))).toBe("Too many requests. Try again in a moment.");
  });
});

describe("trying again", () => {
  it("waits as long as the server says, and not much longer", () => {
    const delay = retryQueryDelay(0, new ApiError(429, null, 5));
    expect(delay).toBeGreaterThanOrEqual(5000);
    expect(delay).toBeLessThanOrEqual(6000);
  });

  it("gives up after a few times, and at once when the wait is long", () => {
    const short = new ApiError(429, null, 5);
    expect([0, 1, 2, 3].map((failures) => retryQuery(failures, short))).toEqual([
      true,
      true,
      true,
      false,
    ]);
    expect(retryQuery(0, new ApiError(429, null, 1800))).toBe(false);
    expect(waitBeforeRetry(new ApiError(429, null, 1800))).toBeNull();
  });

  it("does not repeat a request the server understood and refused", () => {
    for (const status of [400, 401, 403, 404, 409, 422, 429]) {
      expect(retryQuery(0, new ApiError(status, null))).toBe(false);
    }
    expect(retryQuery(0, new ApiError(500, null))).toBe(true);
    expect(retryQuery(1, new ApiError(500, null))).toBe(false);
    expect(retryQuery(0, new TypeError("offline"))).toBe(true);
  });

  it("stops waiting when the page closes", async () => {
    const page = new AbortController();
    const waiting = pause(3600, page.signal);
    page.abort();
    await waiting;
    await pause(3600, page.signal);
  });
});

describe("a page that is asked to wait", () => {
  it("says so, sends nothing meanwhile, and then loads", async () => {
    let refusals = 0;
    const api = library({
      [PAPERS]: () => (refusals++ === 0 ? refusal(1) : { body: { items: [], total: 0 } }),
    });
    renderApp(`/w/${W}/library`, api, { queryClient: appQueryClient() });

    expect(await screen.findByText(/reached the limit.*tries again by itself/)).toBeTruthy();
    expect(api.callsTo(PAPERS)).toHaveLength(1);
    expect(await screen.findByText("No papers yet", {}, { timeout: 4000 })).toBeTruthy();
    expect(api.callsTo(PAPERS)).toHaveLength(2);
  });

  it("does not poll while it waits", async () => {
    const jobs = "GET /api/v1/workspaces/:w/ingestion-jobs";
    let calls = 0;
    const api = library({
      [jobs]: () =>
        calls++ === 0 ? { body: { items: [job({ state: "PARSING" })], total: 1 } } : refusal(30),
    });
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderApp(`/w/${W}/ingestion`, api, { queryClient: appQueryClient() });
    await waitFor(() => expect(calls).toBe(1));
    await vi.advanceTimersByTimeAsync(6_000);
    await waitFor(() => expect(calls).toBe(2));

    await vi.advanceTimersByTimeAsync(24_000);
    expect(calls).toBe(2);
  });

  it("is told that the server is busy and not that it is somebody else's", async () => {
    const api = fakeApi({ "GET /api/v1/meta": () => refusal(4) });
    renderRoot({ api, url: "/" });

    expect(await screen.findByText(/is busy\..*Try again in 4 seconds/)).toBeTruthy();
  });
});

describe("a folder of papers", () => {
  it("is uploaded whole although the server asks to wait in between", async () => {
    let calls = 0;
    const api = library({ [UPLOADS]: () => (calls++ === 1 ? refusal(1) : uploaded) });
    renderApp(`/w/${W}/library`, api);
    fireEvent.change(await screen.findByLabelText("Choose files"), {
      target: { files: [pdf("one.pdf"), pdf("two.pdf"), pdf("three.pdf")] },
    });

    const list = await screen.findByRole("list", { name: "Uploads in this session" });
    expect(await within(list).findByText(/asks to wait\. Trying again in 1 s/)).toBeTruthy();
    expect(within(list).queryByText("three.pdf")).toBeNull();
    await waitFor(() => expect(within(list).getAllByText("Open paper")).toHaveLength(3), {
      timeout: 5000,
    });
    expect(calls).toBe(4);
  });

  it("shows the reason when the server goes on refusing", async () => {
    const api = library({ [UPLOADS]: () => refusal(0) });
    renderApp(`/w/${W}/library`, api);
    fireEvent.change(await screen.findByLabelText("Choose files"), {
      target: { files: [pdf("one.pdf")] },
    });

    expect(await screen.findByText(/You have reached the limit/)).toBeTruthy();
    expect(api.callsTo(UPLOADS)).toHaveLength(6);
  });

  it("is not uploaded any further once the page has closed", async () => {
    const api = library({ [UPLOADS]: () => refusal(1) });
    const page = renderApp(`/w/${W}/library`, api);
    fireEvent.change(await screen.findByLabelText("Choose files"), {
      target: { files: [pdf("one.pdf"), pdf("two.pdf")] },
    });
    await screen.findByText(/asks to wait/);
    page.unmount();

    await new Promise((resolve) => setTimeout(resolve, 1300));
    expect(api.callsTo(UPLOADS)).toHaveLength(1);
  });
});

describe("following a folder of papers through ingestion", () => {
  it("asks no more often the more papers there are", () => {
    const perMinute = (papers: number) => (papers * 60_000) / jobInterval(papers);
    expect(jobInterval(1)).toBe(2000);
    expect(jobInterval(10)).toBe(2000);
    // A quarter of what one person may read in a minute (ADR-034), however many are uploaded.
    for (const papers of [10, 40, 200, 1000]) expect(perMinute(papers)).toBeLessThanOrEqual(300);
  });
});
