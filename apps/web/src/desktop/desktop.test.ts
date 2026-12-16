import { describe, expect, it, vi } from "vitest";

import { accountLabel, readClaims } from "../auth/claims";
import { compareVersions } from "../server/versions";
import { DesktopError, importProblem, toDesktopError, updateProblem } from "./bridge";
import { describeError, rateLimiter, redact } from "./redact";
import { safeNext } from "../session";
import {
  ActivityNotifier,
  clip,
  createDropTarget,
  createImportQueue,
  restorable,
} from "./services";

function job(id: string, state: string, failed_stage: string | null = null) {
  return { id, state, failed_stage, paper_version_id: "v" };
}

function run(id: string, status: string) {
  return { id, status, question: "Which methods report FVD?" };
}

describe("compareVersions", () => {
  it.each([
    ["0.2.0", "0.1.0", 1],
    ["0.1.0", "0.2.0", -1],
    ["1.0.0", "0.99.99", 1],
    ["0.2.0", "0.2.0", 0],
    ["0.2.0-beta.1", "0.2.0", 0],
    ["v1.2.3", "1.2.3", 0],
    ["latest", "0.0.1", -1],
  ])("%s against %s", (a, b, sign) => {
    expect(Math.sign(compareVersions(a, b))).toBe(sign);
  });
});

describe("redact", () => {
  it("removes tokens, codes and e-mail addresses, and shortens", () => {
    const text =
      "GET /callback?code=abc123&state=xyz failed: Bearer eyJabc.def.ghi for bob@lab.example";
    expect(redact(text)).toBe(
      "GET /callback?code=[redacted]&state=[redacted] failed: Bearer [redacted] for [email]",
    );
    expect(redact("token eyJhbGciOi.eyJzdWIi.c2ln here")).toBe("token [token] here");
    expect(redact("x".repeat(600))).toHaveLength(500);
  });

  it("describes errors without their stack", () => {
    expect(describeError(new TypeError("boom"))).toBe("TypeError: boom");
    expect(describeError({ code: 1 })).toBe('{"code":1}');
  });

  it("limits how often errors are written", () => {
    let now = 0;
    const allow = rateLimiter(2, 1000, () => now);
    expect([allow(), allow(), allow()]).toEqual([true, true, false]);
    now = 1000;
    expect(allow()).toBe(true);
  });
});

describe("token claims", () => {
  it("reads the claims of a JWT, including URL-safe characters", () => {
    // JWT segments are base64url of UTF-8 bytes.
    const bytes = new TextEncoder().encode(
      JSON.stringify({ sub: "s", email: "é@x.example", exp: 10 }),
    );
    const payload = btoa(String.fromCharCode(...bytes))
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/, "");
    const claims = readClaims(`h.${payload}.s`);
    expect(claims).toEqual({ sub: "s", email: "é@x.example", exp: 10 });
    expect(accountLabel(claims)).toBe("é@x.example");
  });

  it("reads nothing from a token that is not a JWT", () => {
    expect(readClaims("opaque")).toEqual({});
    expect(readClaims("a.!!!.c")).toEqual({});
  });
});

describe("toDesktopError", () => {
  it("keeps the code Rust sent", () => {
    const error = toDesktopError({ code: "too_large", message: "Too big." });
    expect([error.code, error.message]).toEqual(["too_large", "Too big."]);
    expect(toDesktopError("plain").code).toBe("unknown");
  });
});

describe("safeNext", () => {
  it("keeps pages of this app", () => {
    expect(safeNext("/w/1/library?tab=papers#top")).toBe("/w/1/library?tab=papers#top");
    expect(safeNext("/")).toBe("/");
  });

  it.each([
    ["another site", "https://evil.example/x"],
    ["a protocol-relative address", "//evil.example/x"],
    ["a backslash", "/\\evil.example/x"],
    ["a tab", "/\t/evil.example/x"],
    ["a newline", "/\n/evil.example/x"],
    ["a carriage return and backslash", "/\r\\evil.example"],
    ["a relative path", "evil.example"],
    ["a script", "javascript:alert(1)"],
  ])("refuses %s", (_name, next) => {
    expect(safeNext(next, "/home")).toBe("/home");
  });

  it("refuses the decoded form of an encoded tab", () => {
    const next = new URLSearchParams("next=/%09/evil.example/x").get("next");
    expect(safeNext(next)).toBe("/");
  });
});

describe("restorable pages", () => {
  it("keeps pages of the app", () => {
    expect(restorable("/w/1/library")).toBe(true);
    expect(restorable("/w/1/papers/2?tab=claims")).toBe(true);
    expect(restorable("/system")).toBe(true);
  });

  it.each([
    "/sign-in",
    "/sign-in?next=%2Fw%2F1",
    "/auth/callback?code=abc&state=xyz",
    "/lab/scene",
    "//evil.example/x",
    "/\t/evil.example",
    "https://evil.example/",
    "",
  ])("refuses %j", (path) => {
    expect(restorable(path)).toBe(false);
  });

  it("refuses nothing stored", () => {
    expect(restorable(null)).toBe(false);
  });
});

describe("the import queue and drop target", () => {
  it("empties every workspace's files at once", () => {
    const queue = createImportQueue();
    queue.add("w1", [{ token: "a", name: "a.pdf", size: 1 }]);
    queue.add("w2", [{ token: "b", name: "b.pdf", size: 1 }]);
    expect(queue.clear().map((file) => file.token)).toEqual(["a", "b"]);
    expect(queue.take("w1")).toEqual([]);
  });

  it("counts the workspaces ready for dropped files", () => {
    const target = createDropTarget();
    const first = target.attach();
    const second = target.attach();
    first();
    first();
    expect(target.attached()).toBe(true);
    second();
    expect(target.attached()).toBe(false);
  });
});

describe("refused command messages", () => {
  it("shows the sentence Rust wrote for the person", () => {
    const error = toDesktopError({
      code: "update_failed",
      message: "The installer could not replace the app. Close other windows and try again.",
    });
    expect(updateProblem(error)).toBe(
      "The installer could not replace the app. Close other windows and try again.",
    );
  });

  it("falls back to a sentence for the code when Rust sent none", () => {
    expect(updateProblem(new DesktopError("invalid_signature", ""))).toBe(
      "The download did not match its signature, so it was not installed.",
    );
    expect(importProblem(toDesktopError({ code: "too_large" }))).toBe(
      "This file is larger than the import limit.",
    );
    expect(importProblem(new DesktopError("something_new", " "))).toBe(
      "The file could not be read.",
    );
  });
});

describe("ActivityNotifier", () => {
  it("notifies a job that finishes while followed, once", () => {
    const send = vi.fn();
    const notifier = new ActivityNotifier(send);
    notifier.rememberJobName("j1", "worldsim.pdf");

    notifier.observe(["w", "W", "job", "j1"], job("j1", "PARSING"));
    notifier.observe(["w", "W", "job", "j1"], job("j1", "INDEXING"));
    notifier.observe(["w", "W", "job", "j1"], job("j1", "COMPLETED"));
    notifier.observe(["w", "W", "jobs"], { items: [job("j1", "COMPLETED")] });

    expect(send.mock.calls).toEqual([
      [{ title: "Paper ready", body: "worldsim.pdf was processed and is in the library." }],
    ]);
  });

  it("says nothing for what was already finished when first seen", () => {
    const send = vi.fn();
    const notifier = new ActivityNotifier(send);

    notifier.observe(["w", "W", "jobs"], { items: [job("j1", "FAILED"), job("j2", "COMPLETED")] });
    notifier.observe(["w", "W", "jobs"], { items: [job("j1", "FAILED"), job("j2", "COMPLETED")] });

    expect(send).not.toHaveBeenCalled();
  });

  it("names the stage a job failed at, and a job that needs review", () => {
    const send = vi.fn();
    const notifier = new ActivityNotifier(send);
    notifier.observe(["w"], { items: [job("a", "PARSING"), job("b", "VERIFYING")] });
    notifier.observe(["w"], {
      items: [job("a", "FAILED", "PARSING"), job("b", "NEEDS_REVIEW")],
    });

    expect(send.mock.calls.map(([notification]) => notification)).toEqual([
      { title: "Paper could not be processed", body: "A paper failed at “Reading the PDF”." },
      {
        title: "Paper needs review",
        body: "A paper was processed; part of it needs a person to check.",
      },
    ]);
  });

  it("notifies runs, and a streamed run only once", () => {
    const send = vi.fn();
    const notifier = new ActivityNotifier(send);
    notifier.observe(["w", "W", "project", "P", "runs"], { items: [run("r1", "running")] });
    notifier.observe(["w", "W", "project", "P", "runs"], { items: [run("r1", "failed")] });
    notifier.runFinished(run("r2", "succeeded"));
    notifier.observe(["w", "W", "project", "P", "runs"], { items: [run("r2", "succeeded")] });

    expect(send.mock.calls.map(([notification]) => notification.title)).toEqual([
      "Research run failed",
      "Answer ready",
    ]);
  });

  it("ignores data outside workspaces and cancelled work", () => {
    const send = vi.fn();
    const notifier = new ActivityNotifier(send);
    notifier.observe(["me", "alice"], run("r", "running"));
    notifier.observe(["me", "alice"], run("r", "succeeded"));
    notifier.observe(["w"], job("j", "PARSING"));
    notifier.observe(["w"], job("j", "CANCELLED"));

    expect(send).not.toHaveBeenCalled();
  });

  it("cuts long text for the notification", () => {
    expect(clip("a  b\nc", 80)).toBe("a b c");
    expect(clip("x".repeat(300), 240)).toHaveLength(240);
    expect(clip("x".repeat(300), 240).endsWith("…")).toBe(true);
  });
});

describe("the import queue", () => {
  it("hands files to the workspace that watches, including files waiting before it watched", async () => {
    const queue = createImportQueue();
    queue.add("w1", [{ token: "a", name: "a.pdf", size: 1 }]);
    const seen: string[][] = [];
    const stop = queue.watch("w1", () => seen.push(queue.take("w1").map((file) => file.token)));
    await Promise.resolve();
    queue.add("w2", [{ token: "b", name: "b.pdf", size: 1 }]);
    queue.add("w1", [{ token: "c", name: "c.pdf", size: 1 }]);
    await Promise.resolve();
    stop();
    queue.add("w1", [{ token: "d", name: "d.pdf", size: 1 }]);
    await Promise.resolve();

    expect(seen).toEqual([["a"], ["c"]]);
    expect(queue.take("w2").map((file) => file.token)).toEqual(["b"]);
  });
});
