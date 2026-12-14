import { describe, expect, it } from "vitest";

import { comparedResult, counterFinding, id, resultTable, run } from "../test/fixtures";
import { NONE_FOUND, answerToMarkdown, fileStem, resultRows, toCsv, toLatex } from "./export";

describe("answerToMarkdown", () => {
  it("keeps each statement's citations and quotes each source", () => {
    const text = answerToMarkdown(run(), "Video prediction survey");
    expect(text).toContain("Project: Video prediction survey");
    expect(text).toContain("**Partly answered**");
    expect(text).toContain("WorldSim reports an FVD of 95.1 on BAIR Robot Pushing. [1]");
    expect(text).toContain("> WorldSim reaches an FVD of 95.1 on BAIR Robot Pushing.");
    expect(text).toContain("- WorldSim is the best model on every benchmark. (not supported)");
    expect(text).toContain("- Papers in the project: 3, of which indexed: 3");
    expect(text).toContain("- Figures are not searched.");
    expect(text).toContain("- Searched: Passages of the papers");
    expect(text).not.toContain("## Reported results");
  });

  it("writes the reported results with their conditions and the themes consulted", () => {
    const base = run();
    const answered = run({
      answer: {
        ...base.answer!,
        comparisons: [
          {
            metric_id: id(110),
            metric_name: "FVD",
            direction: "lower_is_better",
            reference_result_id: id(250),
            rows: [comparedResult({ subject: "World|Sim" })],
            truncated: false,
          },
        ],
        coverage: {
          ...base.answer!.coverage,
          paths: ["text", "structured", "graphrag_global"],
          communities: [
            {
              id: id(210),
              title: "nuScenes, FVD",
              level: 0,
              anchors: [],
              path: "graphrag_global",
              index_version: 1,
            },
          ],
        },
      },
    });
    const text = answerToMarkdown(answered);
    expect(text).toContain("### FVD");
    expect(text).toContain(
      "| WorldSim: Long-Horizon Video World Models, v1 | World\\|Sim | 95.1 | dataset: BAIR Robot Pushing | reference |",
    );
    expect(text).toContain(
      "- Searched: Passages of the papers, Reported results, Themes across the papers",
    );
    expect(text).toContain(
      "- Theme consulted (a guide, not cited): nuScenes, FVD (Themes across the papers)",
    );
  });

  it("says when a run produced no answer", () => {
    const failed = run({
      status: "failed",
      answer: null,
      error: { failure_class: "provider_error", message: "the model provider did not answer" },
    });
    expect(answerToMarkdown(failed)).toContain("The run failed: the model provider did not answer");
  });

  it("marks retracted sources", () => {
    const base = run();
    const answer = base.answer!;
    const retracted = run({
      answer: {
        ...answer,
        citations: [{ ...answer.citations[0]!, retraction_status: "retracted" }],
      },
    });
    expect(answerToMarkdown(retracted)).toContain(
      "WorldSim: Long-Horizon Video World Models (retracted), v1",
    );
  });
});

describe("counter-evidence in the answer export", () => {
  it("writes each search with what may contradict or qualify it, before what was left out", () => {
    const base = run();
    const answer = base.answer!;
    const counter = answer.counterevidence;
    const text = answerToMarkdown(
      run({
        answer: {
          ...answer,
          counterevidence: {
            ...counter,
            searches: [
              {
                ...counter.searches[0]!,
                findings: [
                  counterFinding(),
                  counterFinding({ relation: "contradicts", retraction_status: "retracted" }),
                ],
              },
              {
                key: "1",
                statement: "WorldSim was trained on BAIR.",
                status: "none_found",
                note: null,
                passages_considered: 6,
                findings: [],
                unlocated: 0,
              },
            ],
          },
        },
      }),
    );
    expect(text).toContain("## Counter-evidence");
    expect(text).toContain("1 passage may contradict or qualify what was searched for.");
    expect(text).toContain("Judged by the built-in cue judge.");
    expect(text).toContain("- Against: WorldSim reports an FVD of 95.1 on BAIR Robot Pushing.");
    expect(text).toContain(
      `  - Qualifies: The passage says the number does not hold on long rollouts. (Long Rollouts of Latent Video Models, v1, 1 Analysis, p. 1. Evidence span ${id(65)}.)\n    > However, WorldSim drifts after sixty-four frames.`,
    );
    expect(text).toContain("  - May contradict: The passage says");
    expect(text).toContain("(Long Rollouts of Latent Video Models (retracted), v1,");
    expect(text).toContain(`- Against: WorldSim was trained on BAIR.\n  - ${NONE_FOUND}`);
    expect(text.indexOf("## Counter-evidence")).toBeLessThan(text.indexOf("## Left out"));
  });

  it("says when the search failed, did not run or had nothing to search", () => {
    const answer = run().answer!;
    const exported = (counterevidence: typeof answer.counterevidence) =>
      answerToMarkdown(run({ answer: { ...answer, counterevidence } }));
    expect(exported({ status: "failed", reason: "the judge timed out", searches: [] })).toContain(
      "The search for counter-evidence failed (the judge timed out); none is reported.",
    );
    expect(
      exported({
        status: "not_run",
        reason: "this answer was given before counter-evidence was searched",
        searches: [],
      }),
    ).toContain("Not searched: this answer was given before counter-evidence was searched.");
    expect(exported({ status: "nothing_to_search", searches: [] })).toContain(
      "No statement was supported, so no counter-evidence was searched for.",
    );
  });
});

describe("result exports", () => {
  it("writes one row per result with every condition column", () => {
    const rows = resultRows(resultTable(null));
    expect(rows[0]).toEqual([
      "Paper",
      "Version",
      "Method",
      "FVD",
      "dataset",
      "resolution",
      "Review",
      "Comparability",
    ]);
    expect(rows[1]).toEqual([
      "PushSim: Video Prediction for Robot Pushing",
      "v1",
      "PushSim",
      "88.2",
      "BAIR (inferred)",
      "not reported",
      "proposed",
      "",
    ]);
  });

  it("quotes CSV cells that need it", () => {
    expect(
      toCsv([
        ["a", 'say "hi"', "x,y"],
        ["line\nbreak", "plain", ""],
      ]),
    ).toBe('a,"say ""hi""","x,y"\r\n"line\nbreak",plain,\r\n');
  });

  it("escapes LaTeX special characters", () => {
    const latex = toLatex(
      [
        ["Method", "FVD"],
        ["A_B & C", "50%"],
      ],
      "Results #1",
    );
    expect(latex).toContain("\\caption{Results \\#1}");
    expect(latex).toContain("\\begin{tabular}{ll}");
    expect(latex).toContain("A\\_B \\& C & 50\\% \\\\");
  });

  it("makes a file name from free text", () => {
    expect(fileStem("What FVD does WorldSim report?")).toBe("what-fvd-does-worldsim-report");
    expect(fileStem("???")).toBe("export");
  });
});
