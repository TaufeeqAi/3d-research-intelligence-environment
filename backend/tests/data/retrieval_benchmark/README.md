# Fixture retrieval benchmark

Eleven gold questions over the two papers that the test suite generates
(`tests/support/pdf.py`: `sample_paper` and `second_paper`).

This is **test data for the evaluation code**. It is not the curated benchmark of
`docs/research/benchmark-specification.md`: the papers are synthetic and a few sentences long,
there is one annotator and no adjudication, and every number it produces says something about
the harness and nothing about retrieval quality on real papers.

- The files follow `evaluations/golden_questions/question.schema.json`; a test validates them.
- `content_hash` is the SHA-256 of the generated PDF; a test fails when the generator changes
  and these files were not updated.
- `GQ-9011` has a negative answer and no gold spans, so retrieval metrics exclude it.
