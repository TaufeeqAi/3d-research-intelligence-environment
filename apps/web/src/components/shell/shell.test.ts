import { describe, expect, it } from "vitest";

import { formatCount, formatRelative } from "../../lib/format";
import { parsePreference } from "../../lib/theme";
import { parseShellLocation } from "./location";
import { sectionFor, WORKSPACE_SECTIONS } from "./navigation";

describe("where the shell is", () => {
  it("reads the workspace, its section and the project from the path", () => {
    expect(parseShellLocation("/")).toEqual({});
    expect(parseShellLocation("/system")).toEqual({});
    expect(parseShellLocation("/w/abc")).toEqual({ workspaceId: "abc", segment: undefined });
    expect(parseShellLocation("/w/abc/library")).toEqual({
      workspaceId: "abc",
      segment: "library",
    });
    expect(parseShellLocation("/w/abc/projects")).toEqual({
      workspaceId: "abc",
      segment: "projects",
    });
    expect(parseShellLocation("/w/abc/projects/p1/conflicts/a9")).toEqual({
      workspaceId: "abc",
      segment: "projects",
      projectId: "p1",
      projectSection: "conflicts",
    });
  });

  it("marks the library for a paper, the reader and evidence", () => {
    expect(sectionFor("papers")?.segment).toBe("library");
    expect(sectionFor("read")?.segment).toBe("library");
    expect(sectionFor("evidence")?.segment).toBe("library");
    expect(sectionFor("themes")?.label).toBe("Themes");
    expect(sectionFor("nowhere")).toBeUndefined();
    expect(sectionFor(undefined)).toBeUndefined();
  });

  it("links every section inside the workspace", () => {
    for (const section of WORKSPACE_SECTIONS) {
      expect(section.to("abc").startsWith(`/w/abc/${section.segment}`)).toBe(true);
    }
  });
});

describe("theme preference", () => {
  it("falls back to the system setting for anything unknown", () => {
    expect(parsePreference("dark")).toBe("dark");
    expect(parsePreference("light")).toBe("light");
    expect(parsePreference("purple")).toBe("system");
    expect(parsePreference(null)).toBe("system");
  });
});

describe("numbers and times", () => {
  const now = new Date("2026-12-14T12:00:00Z");

  it("says how long ago something happened", () => {
    expect(formatRelative("2026-12-14T11:59:40Z", now)).toBe("just now");
    expect(formatRelative("2026-12-14T11:55:00Z", now)).toMatch(/5 minutes ago/);
    expect(formatRelative("2026-12-14T09:00:00Z", now)).toMatch(/3 hours ago/);
    expect(formatRelative("2026-12-13T12:00:00Z", now)).toMatch(/yesterday|1 day ago/);
    expect(formatRelative(null, now)).toBe("—");
    expect(formatRelative("not a date", now)).toBe("not a date");
  });

  it("compacts only large counts", () => {
    expect(formatCount(28)).toBe("28");
    expect(formatCount(1284)).toBe("1,284");
    expect(formatCount(12_900)).toBe("12.9K");
  });
});
