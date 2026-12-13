# ADR-024: Rule-based routing between retrieval paths

| Field | Value |
|---|---|
| ID | ADR-024 |
| Title | Rule-based routing between retrieval paths |
| Status | Proposed |
| Date | 2026-12-14 |
| Deciders | AI retrieval architecture (pending approval) |
| Milestone | M6 GraphRAG and corpus intelligence |

## Context

By M6 a question can be served by five retrieval paths: text search (keyword, dense or hybrid), the reported results with their conditions (structured retrieval, requirement C3), graph leads (M5), and GraphRAG local and global search. Each helps some questions and costs rank on others: graph leads push lookup answers down when they run for every question (M5), and GraphRAG run for every question pushes a single-paper answer from first to fourth place on the fixture benchmark ([GraphRAG](../architecture/graphrag.md) §11). ADR-013 requires that GraphRAG is never mandatory for simple questions.

## Problem

How does the system decide which paths a question takes, and how is that decision kept safe, explainable and measurable?

## Decision

- Text retrieval runs for every question. The other paths are chosen per question by **rules over the question, its plan and the names linked in it** (`router-1`, `domain/research/routing.py`). The router never sees document content, so nothing written in a paper can steer it.
- The rules, each with a recorded reason:
  - `structured` when the question names a metric, asks for a comparison, or asks about results together with a named setting or paper;
  - `graph` when it asks about the citations of a named paper, or which papers connect to a named entity;
  - `graphrag_local` when it is not about one paper's own content and asks what the papers say about named entities, or names a paper only as a landmark ("papers related to X");
  - `graphrag_global` when it asks about the corpus as a whole and names no paper.
- A question about one paper's own content never takes a graph or GraphRAG path.
- A path runs only if the **deployment enables it** for routing (`RESEARCH_ROUTED_PATHS`, default `structured`) or the **request requires it** (`paths`). What the rules proposed is recorded in every search and answer either way, with the reasons, so an evaluation can see what routing would have done.
- Every answer states the paths that ran and why (coverage `paths`, `path_reasons`).
- A path is added to the default only after the benchmark shows it helps the questions routed to it and does not hurt the others (configuration R against C and D).

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Run every path for every question and let fusion sort it out | Measured to cost rank on simple questions (M5 graph leads; configuration E on the fixture). Also costs latency for nothing |
| A model classifies the question | One more model call per question, less repeatable, and harder to test. Wins if the curated benchmark shows rules misroute a material share of questions |
| A learned router | Needs labelled routing data that does not exist yet |
| Leave the choice to the user | Users cannot be expected to know which path fits; kept as an override (`paths`) |

## Consequences

**Positive**

- Routing is deterministic, cheap, testable rule by rule, and explained in every answer.
- GraphRAG cannot become mandatory for a simple question, by construction and by test.
- Deployments enable a path only once it has earned it.

**Negative / costs**

- Rules over wording miss paraphrases; a question that needs a path but lacks the cue gets text search only (its proposal shows what was missed).
- The rule set must be maintained as question types grow.

## Security implications

The router reads only the question, the plan and entity names of the caller's workspace; it adds no data access. Paths it selects use the same tenant- and project-scoped retrieval as every other path.

## Operational implications

Routing decisions are stored with each retrieval run and research run (`routing` in the run's outputs), so misrouting can be found from logs and evaluation reports.

## Migration implications

The router sits behind one function; replacing the rules with a model or a learned classifier changes no caller. The version (`router-1`) is recorded with every run.

## Validation criteria

- [x] A question about one paper's own content never takes a graph or GraphRAG path (unit tests over the rules; `test_the_router_proposes_community_search_only_for_questions_that_need_it`).
- [x] Proposed paths are recorded when they do not run (`proposed`, `reasons`).
- [x] Configuration R is scored beside C, D and E (`paths_run` per configuration).
- [ ] On the curated benchmark, R does at least as well as C on every category and better on the categories routed to a non-text path, by a margin agreed before the run.

## Reconsider when

The curated benchmark shows that rules misroute a material share of questions, or that a path helps nearly every question (then it should simply always run).

## Related documents

- ADR-013, ADR-022
- [Retrieval](../architecture/retrieval.md) §5.1, [GraphRAG and Corpus Intelligence](../architecture/graphrag.md)
