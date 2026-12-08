# Fixture relational benchmark

Five gold questions over six papers that the test suite generates (`tests/support/pdf.py`):
`sample_paper` (WorldSim), `second_paper` (DreamFlow) and the four papers of `citing_papers`.
TerraNav and RoadDream build on one of the first two papers, the OmniWorld survey cites both,
and PixelLeap cites neither.

The citing sentences name the cited work only by its number, `[1]` or `[2]`, as most papers
do. Text search cannot find them by the cited paper's name, so these questions measure whether
graph retrieval (configuration D) reaches what keyword, dense and hybrid retrieval (A to C)
miss.

This is **test data**. It is not the curated benchmark of
`docs/research/benchmark-specification.md`: the papers are synthetic and a few sentences long,
there is one annotator and no adjudication, and the corpus was written to contain the
situation graph retrieval addresses. The numbers it produces show that the mechanism works
end to end. They say nothing about how often the situation occurs in real papers or how much
graph retrieval helps there.

- `GQ-9101` to `GQ-9103` are `citation_lineage` questions: who cites a paper, and what a paper
  cites.
- `GQ-9104` and `GQ-9105` are controls: questions about one paper's own text, where graph
  retrieval should change nothing for the worse.
- The files follow `evaluations/golden_questions/question.schema.json`, and `content_hash` is
  the SHA-256 of the generated PDF; unit tests check both.
