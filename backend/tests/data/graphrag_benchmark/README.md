# Fixture corpus-level benchmark

Five gold questions over six papers that the test suite generates (`themed_papers` in
`tests/support/pdf.py`). The papers fall in two groups that share no dataset, metric, task or
author: GraspDream, PushWorld and ArmCast predict video for robot manipulation; LaneGen,
CityRoll and TrafficTwin generate driving video. In each group one paper cites another by
number only.

The questions measure what community-based retrieval (GraphRAG, configurations E and R) adds
to hybrid retrieval (C) and graph retrieval (D):

- `GQ-9201` asks for the themes of the corpus and names nothing in it, which text search
  cannot rank by.
- `GQ-9202` names a paper only as a landmark ("the papers related to LaneGen"). The papers
  that answer it never name LaneGen: one cites it by number, the other shares its dataset and
  metric.
- `GQ-9203` asks what the papers report on a dataset. Text search finds these sentences and
  table rows by the dataset's name, so community retrieval is not expected to add much here.
- `GQ-9204` and `GQ-9205` are controls about one paper's own text. The router should send them
  to text search (and, for a named metric, to the reported results) and nowhere else, so
  routed retrieval (R) should do no worse than hybrid retrieval on them.

This is **test data**. It is not the curated benchmark of
`docs/research/benchmark-specification.md`: the papers are synthetic and a few sentences long,
there is one annotator and no adjudication, and the corpus was written to contain the
situations community retrieval addresses. The numbers it produces show that the mechanism
works end to end. They say nothing about how often these situations occur in real corpora or
how much GraphRAG helps there.

The files follow `evaluations/golden_questions/question.schema.json`, and `content_hash` is the
SHA-256 of the generated PDF; unit tests check both.
