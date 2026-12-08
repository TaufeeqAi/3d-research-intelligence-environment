# Pilot Corpus Selection

| Field | Value |
|---|---|
| Document | Pilot Corpus Selection |
| Version | 0.1 (draft for approval) |
| Date | 2026-12-08 |
| Owner | Scientific data architecture, with domain reviewers |
| Status | Proposed — candidate long-list, not yet the final corpus |
| Related | [Domain Specification](domain-specification.md), [Benchmark Specification](benchmark-specification.md), [Annotation Guideline](annotation-guideline.md) |

The pilot corpus is the 30–50 papers used for the benchmark, for extraction development and for the first end-to-end tests. This document defines how papers are chosen, what mix the corpus needs, and a candidate long-list for domain reviewers to cut down.

---

## 1. Selection criteria

A paper enters the corpus when it:

1. is in scope under Domain Specification §2;
2. is available as a PDF we may store and process for internal evaluation (open access or arXiv), with its license recorded;
3. contributes at least one of the **difficulty traits** in §2, or is a widely used baseline that many other corpus papers compare against;
4. connects to other corpus papers through citations, shared datasets or shared metrics (an isolated paper gives the graph and multi-hop questions nothing to work with).

A paper is excluded when its PDF cannot be parsed into usable text (e.g. scanned images without a text layer), unless the benchmark deliberately needs a parser-failure case.

---

## 2. Composition targets

| Dimension | Target |
|---|---|
| Size | 30–50 papers; start the extraction gold set with ~10 of them |
| Subtopics | Every in-scope subtopic S1–S8 represented; no subtopic above ~30% of the corpus |
| Years | Spread across the field's history, from early neural video prediction to recent world models |
| Metric critique | At least 2 papers that introduce or critique an evaluation metric |
| Dataset papers | At least 2 papers that introduce a dataset used by others in the corpus |
| Shared benchmarks | At least 3 datasets each used by 4 or more corpus papers, so comparison questions have material |
| Citation density | Most papers cite, or are cited by, at least two other corpus papers |

### Difficulty traits (each should appear in several papers)

| Trait | Why it matters |
|---|---|
| Several arXiv versions with changed content | Tests paper-version handling and the `version_changed` flag |
| Large results tables with many baselines | Tests table extraction and numeric accuracy |
| Conditions stated only in an appendix | Tests condition capture beyond the main text |
| Baseline numbers copied from other papers | Tests `value_origin` |
| Stochastic models evaluated with best-of-N | Tests `sample_selection` and comparability flags |
| Two-column layout, equations and dense figure captions | Tests parsing and locators |
| Known disagreements between papers | Seeds the contradiction questions |

---

## 3. Candidate long-list

Titles, first authors and years are given from the team's prior knowledge and **must be checked during intake** (§4). Identifiers (arXiv ID, DOI) and the exact versions to use are resolved then. The list is intentionally longer than the target so reviewers can cut it.

| # | Title | First author | Year | Subtopic | Why it is a candidate |
|---|---|---|---|---|---|
| 1 | Unsupervised Learning of Video Representations using LSTMs | Srivastava | 2015 | S1 | Early sequence prediction; Moving MNIST origin |
| 2 | Unsupervised Learning for Physical Interaction through Video Prediction | Finn | 2016 | S1/S6 | Action-conditioned robot video prediction |
| 3 | PredRNN: Recurrent Neural Networks for Predictive Learning using Spatiotemporal LSTMs | Wang | 2017 | S1 | Widely used deterministic baseline |
| 4 | Self-Supervised Visual Planning with Temporal Skip Connections | Ebert | 2017 | S6 | Source of the BAIR robot pushing data |
| 5 | Stochastic Variational Video Prediction | Babaeizadeh | 2018 | S2 | Stochastic prediction baseline |
| 6 | Stochastic Video Generation with a Learned Prior | Denton | 2018 | S2 | Stochastic baseline; sample-based evaluation |
| 7 | Stochastic Adversarial Video Prediction | Lee | 2018 | S2 | Adversarial + latent variable baseline |
| 8 | World Models | Ha | 2018 | S4 | Foundational world-model paper |
| 9 | Towards Accurate Generative Models of Video: A New Metric & Challenges | Unterthiner | 2018 | S8 | Introduces FVD |
| 10 | A Short Note about Kinetics-600 | Carreira | 2018 | S8 (dataset) | Dataset used for video prediction benchmarks |
| 11 | Learning Latent Dynamics for Planning from Pixels | Hafner | 2019 | S4 | Latent dynamics for planning |
| 12 | High Fidelity Video Prediction with Large Stochastic Recurrent Neural Networks | Villegas | 2019 | S2 | Scaling stochastic predictors |
| 13 | RoboNet: Large-Scale Multi-Robot Learning | Dasari | 2019 | S6 (dataset) | Multi-robot video dataset |
| 14 | Dream to Control: Learning Behaviors by Latent Imagination | Hafner | 2020 | S4 | Imagination-based policy learning |
| 15 | Disentangling Physical Dynamics from Unknown Factors for Unsupervised Video Prediction | Le Guen | 2020 | S1 | Physics-informed prediction |
| 16 | FitVid: Overfitting in Pixel-Level Video Prediction | Babaeizadeh | 2021 | S2 | Large stochastic predictor; many comparisons |
| 17 | VideoGPT: Video Generation using VQ-VAE and Transformers | Yan | 2021 | S3 | Tokenizer + transformer |
| 18 | SimVP: Simpler yet Better Video Prediction | Gao | 2022 | S1 | Simple convolutional baseline |
| 19 | Video Diffusion Models | Ho | 2022 | S3 | Diffusion for video |
| 20 | MCVD: Masked Conditional Video Diffusion for Prediction, Generation, and Interpolation | Voleti | 2022 | S3 | Diffusion for prediction |
| 21 | Diffusion Models for Video Prediction and Infilling | Höppe | 2022 | S3 | Diffusion for prediction |
| 22 | Masked World Models for Visual Control | Seo | 2022 | S4 | Masked modelling for control |
| 23 | DayDreamer: World Models for Physical Robot Learning | Wu | 2022 | S4/S6 | World models on real robots |
| 24 | MaskViT: Masked Visual Pre-Training for Video Prediction | Gupta | 2023 | S3 | Masked token prediction |
| 25 | Temporally Consistent Transformers for Video Generation | Yan | 2023 | S3 | Long-horizon consistency |
| 26 | MAGVIT: Masked Generative Video Transformer | Yu | 2023 | S3 | Video tokenizer + masked transformer |
| 27 | Phenaki: Variable Length Video Generation from Open Domain Textual Descriptions | Villegas | 2023 | S3 | Long video generation (borderline; include if used as predictor) |
| 28 | Mastering Diverse Domains through World Models | Hafner | 2023 | S4 | Broad world-model agent |
| 29 | Transformers are Sample-Efficient World Models | Micheli | 2023 | S4 | Transformer world model on a 100k benchmark |
| 30 | Transformer-based World Models Are Happy With 100k Interactions | Robine | 2023 | S4 | Same benchmark; comparison material |
| 31 | STORM: Efficient Stochastic Transformer based World Models for Reinforcement Learning | Zhang | 2023 | S4 | Same benchmark; comparison material |
| 32 | GAIA-1: A Generative World Model for Autonomous Driving | Hu | 2023 | S6 | Driving world model |
| 33 | Stable Video Diffusion | Blattmann | 2023 | S3 | Large video diffusion model (borderline) |
| 34 | Learning Interactive Real-World Simulators | Yang | 2024 | S6 | Action-conditioned real-world simulator |
| 35 | Genie: Generative Interactive Environments | Bruce | 2024 | S5 | Interactive environment generation |
| 36 | Diffusion for World Modeling: Visual Details Matter in Atari | Alonso | 2024 | S4 | Diffusion world model on a 100k benchmark |
| 37 | Diffusion Models Are Real-Time Game Engines | Valevski | 2024 | S5 | Game world model |
| 38 | Diffusion Forcing: Next-token Prediction Meets Full-Sequence Diffusion | Chen | 2024 | S3 | Sequence diffusion for prediction |
| 39 | Revisiting Feature Prediction for Learning Visual Representations from Video | Bardes | 2024 | S7 | Representation-space prediction |
| 40 | On the Content Bias in Fréchet Video Distance | Ge | 2024 | S8 | FVD critique |
| 41 | iVideoGPT: Interactive VideoGPTs are Scalable World Models | Wu | 2024 | S4/S6 | Interactive video world model |
| 42 | Video generation models as world simulators (technical report) | Brooks | 2024 | S3 | Technical report; tests non-paper document handling |
| 43 | Cosmos World Foundation Model Platform for Physical AI | NVIDIA (Agarwal et al.) | 2025 | S6 | Large technical report; tests long documents |

---

## 4. Intake procedure

For each paper chosen from the long-list:

1. **Resolve identity.** Find the arXiv ID and/or DOI; confirm title, authors and year against the source. Correct this document if anything above is wrong.
2. **Choose versions.** Record every available version. Select the version to annotate (usually the latest) and note whether earlier versions differ in reported results.
3. **Record rights.** Record the license shown by the source and the access basis. Do not assume a downloadable PDF is redistributable.
4. **Store the asset.** Save the PDF and compute its SHA-256. Where arXiv source or HTML is available, store it as a secondary asset for parser comparison.
5. **Tag.** Subtopic(s), difficulty traits, datasets and metrics mentioned.
6. **Link.** Note which other corpus papers it cites and which cite it.
7. **Review.** A domain reviewer confirms inclusion.

The resulting corpus manifest is versioned under `evaluations/datasets/` once intake starts. Each entry has a stable `corpus_paper_id` (used by the gold annotations in `evaluations/`), identifiers, `version_label`, `content_hash`, license and tags.

---

## 5. Rights and redistribution

- PDFs are stored privately for processing and evaluation only.
- A public benchmark release, if any, contains identifiers, versions, locators, short quotations and annotations, never PDFs.
- Annotators are credited in any public release, with their consent.

---

## 6. Open questions

| ID | Question | Proposed default |
|---|---|---|
| CQ-1 | Target size: 30, 40 or 50 papers? | Start at 30, grow to 50 as annotation capacity allows |
| CQ-2 | Include technical reports (rows 42–43) that are not peer-reviewed papers? | Yes, at most 2–3, to test long and non-standard documents |
| CQ-3 | Which ~10 papers form the fully annotated extraction gold set? | Chosen by reviewers to cover all difficulty traits |
| CQ-4 | Who are the domain reviewers, and how is their time funded? | To be decided |
