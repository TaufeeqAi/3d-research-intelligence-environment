# Fixture contradiction pairs

Six gold pairs over the papers of the research intelligence tests
(`tests/support/pdf.py`: `intelligence_papers`, plus `second_paper` for a paper outside the
project).

This is **test data for the evaluation code**. It is not the contradiction set (C4) of
`docs/research/benchmark-specification.md`: the papers are synthetic and a few sentences long,
there is one annotator and no adjudication, and every number it produces says something about
the harness and nothing about conflict detection on real papers.

- The files follow `evaluations/contradiction_pairs/pair.schema.json`; a test validates them.
- `content_hash` is the SHA-256 of the generated PDF; a test fails when the generator changes
  and these files were not updated.
- `CP-9001` is a disagreement the rules should flag. `CP-9002` is explained by a different
  dataset, which the result rules never pair, so detection misses it by design and recall says
  so. `CP-9003` compares two methods and is no conflict. `CP-9004` pairs two claims; the
  critique's sentence is not extracted as a claim, so its side cannot be found.
- `CP-9005` names a value no paper reports and `CP-9006` a paper outside the project: their
  sides cannot be found, and the pairs count as missed instead of being dropped.
