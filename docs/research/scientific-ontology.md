# Scientific Ontology

| Field | Value |
|---|---|
| Document | Scientific Ontology |
| Version | 0.3 |
| Date | 2026-12-09 |
| Owner | Scientific data architecture |
| Status | Proposed. The open questions of §9 were decided on 2026-12-08 and the schema implements this version ([Canonical Data Platform](../architecture/data-platform.md)). |
| Related | [Evidence and Citation Policy](evidence-and-citation-policy.md), [Domain Specification](domain-specification.md), [Architecture Charter](../architecture/architecture-charter.md) |

This document defines the canonical scientific objects, their fields, their lifecycles and the invariants that must always hold. The PostgreSQL schema, the domain models, the extraction schemas and the API contracts are all derived from it. When they disagree with this document, this document is corrected first through review, and then the code is changed.

---

## 1. Modelling principles

1. **Separate what is easy to merge.** Paper and paper version, claim and evidence, experiment and result, reported experiment and planned experiment are always distinct objects.
2. **Provenance is structural, not a comment.** Every extracted item points to the evidence it came from, the run that produced it and the versions of the model, prompt, parser and schema used.
3. **Canonical records are append-friendly.** Evidence spans, document assets and extraction runs are immutable. Corrections produce new versions and keep the old ones.
4. **Conditions travel with numbers.** A result without its conditions is incomplete. Conditions are first-class records with their own provenance.
5. **Status words mean one thing.** Review status, epistemic status, verification status and lifecycle status are separate fields with separate vocabularies.
6. **Scores are never truth.** Any numeric score from a model or retriever is named for what it measures (`retrieval_score`, `verifier_score`) and is never interpreted as the probability that a statement is true.
7. **Derived structures point back.** Graph nodes and edges, vector index entries and summaries reference canonical records and carry a projection version. They can be deleted and rebuilt.

---

## 2. Ownership and scope levels

Every tenant-owned row carries `tenant_id`. Scope is one of three levels:

| Scope | Objects | Reasoning |
|---|---|---|
| **Tenant** | Organization, users, memberships, access policies | Identity and administration |
| **Workspace** | Paper, paper version, document asset, parse run, section, table, figure, evidence span, claim, research question, experiment, result, entity, relationship, citation, extraction run | The paper library and everything extracted from it. A paper is extracted once per workspace, and every project in the workspace reuses that extraction. |
| **Project** | Project paper selection, conflict assessment, hypothesis, experiment proposal and its planned conditions, research run, saved report, claims a researcher asserts (`human_asserted`), human annotations made in a project | Analysis work belongs to a question being investigated |

Rules:

- `tenant_id` and `workspace_id` are derived from the authenticated session on the backend. They are never accepted from a client as proof of access.
- A foreign key never crosses tenants. Every cross-object reference is checked to share `tenant_id` (enforced by composite foreign keys or check triggers).
- A project sees only the papers selected into it (`project_papers`), even though extractions are stored at workspace level.

> **Decision OQ-1.** Nothing is shared across tenants in v1. The same public paper registered by two tenants is two independent records, and one tenant cannot learn that another holds it. Sharing extractions of public papers would need its own ADR and legal review.
>
> **Decision OQ-2.** What is extracted from a paper (claims, research questions, experiments, results, entities, relationships) belongs to the workspace and is reused by all of its projects. What a researcher concludes (hypotheses, conflict assessments, their own asserted claims, notes) belongs to a project.

---

## 3. Object catalogue

Field lists are logical. Types, indexes and constraints are finalized in the schema migrations. Every table also has `id` (UUID), `created_at`, `created_by` (user or system actor) and, where mutable, `updated_at` and `row_version` for optimistic concurrency.

### 3.1 Identity and organization

| Object | Key fields | Notes |
|---|---|---|
| `Tenant` | name, status, data_region | Isolation boundary |
| `Organization` | tenant_id, name | A tenant may contain several organizations |
| `User` | external_subject (OIDC `sub`), issuer, display_name, email | Identity comes from the OIDC provider |
| `Membership` | user_id, organization_id, role | Roles: `org_admin`, `workspace_owner`, `researcher`, `reviewer`, `viewer`, `system_operator` |
| `Workspace` | tenant_id, organization_id, name | Holds a paper library |
| `Project` | workspace_id, name, description, research_focus | Holds an investigation |
| `ProjectMember` | project_id, user_id, role | Project-level role overrides |
| `ProjectPaper` | project_id, paper_id, added_by, added_at | Selects library papers into a project |
| `AccessPolicy` | scope, subject, permission, conditions | Explicit grants beyond the role defaults |

### 3.2 Publications and documents

**`Paper`** is the identity of a publication independent of any revision.

| Field | Description |
|---|---|
| `title` | Title as best known (from the latest version, or from metadata) |
| `identifiers` | Typed list: `doi`, `arxiv_id` (without version suffix), `openalex_id`, `semantic_scholar_id`, `dblp_key`, `other` |
| `publication_type` | `journal_article`, `conference_paper`, `preprint`, `workshop_paper`, `technical_report`, `thesis`, `dataset_paper`, `other` |
| `venue`, `year` | Where and when published; nullable for preprints |
| `retraction_status` | `none`, `expression_of_concern`, `corrected`, `retracted`, `unknown` |
| `rights` | License identifier (e.g. `CC-BY-4.0`, `arxiv-nonexclusive`), access basis (`open`, `uploaded_by_user`, `licensed`), redistribution allowed (bool) |

**`PaperVersion`** is one specific revision whose content was actually processed.

| Field | Description |
|---|---|
| `paper_id` | Parent paper |
| `version_label` | Source-specific label, e.g. `arXiv v2`, `camera-ready`, `publisher VoR` |
| `version_kind` | `preprint`, `accepted_manuscript`, `version_of_record`, `correction`, `retraction_notice`, `unknown` |
| `source` | `arxiv`, `publisher`, `user_upload`, `institutional_repository`, `other` |
| `released_at` | Date the source states for this version |
| `supersedes_version_id` | Previous version, if known |
| `primary_asset_id` | The asset whose content defines this version |
| `content_hash` | SHA-256 of the primary asset bytes; **immutable** |

Two uploads with the same `content_hash` in the same workspace are the same version. A different hash for the same paper is a new version, even if the label looks identical.

**`DocumentAsset`** is a stored file.

| Field | Description |
|---|---|
| `paper_version_id` | Owning version |
| `asset_kind` | `primary_pdf`, `supplementary_pdf`, `latex_source`, `html_rendering`, `dataset_card`, `code_archive`, `other` |
| `storage_key` | Object-storage key; never a public URL |
| `sha256`, `byte_size`, `media_type`, `page_count` | Integrity and limits |
| `uploaded_by`, `origin_url` | Provenance of the bytes |

Assets are immutable. Deleting an asset is a governed operation (data deletion request or rights takedown) that also invalidates the dependent evidence spans and records an audit event.

**`ParseRun`** is one execution of a parser over one asset.

| Field | Description |
|---|---|
| `asset_id` | Input asset |
| `parser_name`, `parser_version`, `parser_config_hash` | Exact parser identity |
| `output_storage_key`, `output_hash` | The stored, normalized parse output |
| `status` | `succeeded`, `failed`, `partial` |
| `page_coordinate_system` | Unit and origin used for bounding boxes (PDF points, origin top-left after normalization) |

Character offsets in evidence spans are offsets into a specific parse output, so every span references its parse run.

**`DocumentSection`**, **`DocumentTable`**, **`DocumentFigure`** are structural units produced by a parse run.

| Object | Key fields |
|---|---|
| `DocumentSection` | parse_run_id, parent_section_id, ordinal, heading_text, level, `section_kind` (`abstract`, `introduction`, `related_work`, `method`, `experiments`, `results`, `discussion`, `limitations`, `conclusion`, `appendix`, `references`, `acknowledgements`, `other`), page_start, page_end |
| `DocumentTable` | parse_run_id, section_id, label (e.g. "Table 3"), caption_text, page, bounding_box, `cells` (row, column, row_span, col_span, text, header_path, parsed_number) |
| `DocumentFigure` | parse_run_id, section_id, label, caption_text, page, bounding_box |

`parsed_number` is filled only when a cell's text parses unambiguously as a number. The text is always kept, so the number can be checked against it.

### 3.3 Evidence

**`EvidenceSpan`** (table `source_spans`) is an exact, resolvable location in a specific paper version. It is immutable.

| Field | Description |
|---|---|
| `paper_version_id`, `asset_id`, `parse_run_id` | What the span is anchored to |
| `span_kind` | `text`, `table_cell`, `table_region`, `figure`, `figure_caption`, `equation`, `reference_entry` |
| `section_id` | Containing section, if known |
| `page_start`, `page_end` | 1-based page numbers in the PDF the user sees |
| `char_start`, `char_end` | Offsets into the parse output's page text (for `text` and `figure_caption`) |
| `table_id`, `cell_refs` | For table spans: the referenced cells (row, column) |
| `bounding_boxes` | List of `{page, x0, y0, x1, y1}` used for highlighting |
| `exact_text` | The text exactly as extracted at that location |
| `normalized_text` | `exact_text` after the normalization rules in the Evidence Policy |
| `content_hash` | SHA-256 of `normalized_text` |

**Locator.** A locator is the tuple `(paper_version_id, asset_id, parse_run_id, page range, offsets or cell refs, bounding boxes)`. A locator **resolves** when every check in the Evidence Policy §4 passes.

**`EvidenceAnnotation`** is a human note attached to a span (for example "this sentence refers to Table 2, not Table 3"). It never modifies the span.

### 3.4 Extracted research content

Every extracted item has the same provenance block:

| Field | Description |
|---|---|
| `extraction_run_id` | Run that proposed it (null for human-created items) |
| `origin` | `extracted`, `human_created`, `system_inferred` |
| `review_status` | See §5.2 |
| `superseded_by_id` | Set when a later version replaces this item |

**`ResearchQuestion`**: a question or objective that a paper states it addresses. Fields: paper_version_id, text, question_kind (`primary`, `secondary`), evidence links.

**`Claim`**: a proposition asserted, reported or inferred.

| Field | Description |
|---|---|
| `paper_version_id` | Source paper version (null only for `human_asserted` or `system_inferred` claims) |
| `project_id` | Set only for `human_asserted` claims, which belong to a project (decision OQ-2); null for everything taken from a paper |
| `claim_type` | `contribution`, `empirical_finding`, `comparative_finding`, `method_property`, `negative_result`, `limitation`, `assumption`, `background`, `future_work` |
| `proposition` | A self-contained sentence that can be read without the paper |
| `subject_ref`, `predicate`, `object_ref` | Optional structured decomposition when the claim is relational (e.g. *Method M* — *outperforms* — *Method N*) |
| `condition_set_id` | The scope under which the claim is made (see §3.5) |
| `epistemic_status` | See §5.1 |
| `review_status` | See §5.2 |
| `qualifiers` | Hedges the source uses (e.g. "on average", "in most settings"), kept verbatim |
| `lineage` | extraction_run_id, model, prompt, schema and parser versions (via the run) |

The content of a claim never changes after it is created (decision OQ-4). A correction is a new claim, and the original's `superseded_by_id` points to it. Only the review status and that pointer change. `ClaimVersion` keeps a snapshot of the claim and its evidence links at creation and at every later change. `ClaimEvidence` links claims to spans:

| Field | Description |
|---|---|
| `claim_id`, `evidence_span_id` | The link |
| `evidence_role` | `support`, `refute`, `context` |
| `verification_status` | `unverified`; `locator_verified` (Evidence Policy V1 passed, and V2 where the item contains numbers); `support_verified` (V1, V2 where applicable, and V3 passed); `failed` (with the failing layer recorded in `verification_details`); `human_confirmed`; `human_rejected` |
| `verification_details` | Per-layer outcome (V1–V4), reason codes and timestamps |
| `verifier_kind`, `verifier_id`, `verifier_version` | Code verifier, model verifier or human reviewer |
| `verifier_score` | Optional score; never a truth probability |
| `checked_at` | When verification ran |

`ClaimEntity` links a claim to the entities it mentions. `ClaimRelationship` links a claim to relationships it supports. `ClaimReview` records each review decision (reviewer, from_status, to_status, reason, timestamp).

### 3.5 Conditions

**`ConditionSet`** is the scope under which an experiment was run, a result was measured or a claim was made. Reported experiments in papers and the researcher's own planned experiments use the same structure, so they can be compared.

**`Condition`** (table `claim_conditions` / `experiment_conditions`, both backed by the same structure):

| Field | Description |
|---|---|
| `condition_set_id` | Owning set |
| `key` | A controlled key from the domain vocabulary (see Domain Specification §5), or `custom:<name>` |
| `value_text` | The value exactly as stated |
| `value_normalized` | Normalized value (number, enum or entity reference) when unambiguous |
| `unit` | Unit, if applicable |
| `value_source` | `stated` (with evidence), `stated_elsewhere` (another section or cited paper), `inferred` (with basis), `not_reported` |
| `evidence_span_id` | Required when `value_source` is `stated` |

`not_reported` is an explicit value, distinct from a missing row. A missing row means "not yet extracted". This difference drives the comparability flags.

### 3.6 Experiments and results

**`Experiment`** (a *reported* experiment, described in a paper):

| Field | Description |
|---|---|
| `paper_version_id` | Source |
| `label` | Name in the paper, e.g. "Table 2: BAIR, 2→28 frames" |
| `description` | Short summary of the procedure |
| `task_entity_id` | The task evaluated (e.g. action-conditioned video prediction) |
| `evaluation_protocol_id` | Named protocol, if one exists |
| `condition_set_id` | Experimental conditions |
| `evidence` | Links to the spans describing the setup |

Datasets, metrics and tasks are entities (§3.7) with the matching `entity_type`; they have no tables of their own.

**`Dataset`** and **`DatasetVersion`**: a dataset entity and a specific release or preprocessing variant (version label, split definitions, resolution, source, license). Results reference the dataset version when known.

**`EvaluationMetric`** and **`EvaluationProtocol`**: the metric (e.g. FVD) and the exact way it was computed (implementation, feature extractor, sample count, clip length). A metric without a protocol is allowed, but comparability is then limited.

**`Result`**: an observation under the experiment's conditions.

| Field | Description |
|---|---|
| `experiment_id` | Parent experiment |
| `subject_entity_id` | The method or model variant the value belongs to |
| `metric_id`, `protocol_id` | What was measured and how |
| `value_text` | Exactly as printed, e.g. `94.1`, `0.912`, `12.3 ± 0.4` |
| `value_numeric` | Parsed value; null if not parseable |
| `direction` | `higher_is_better`, `lower_is_better`, `not_applicable` |
| `value_origin` | `own_measurement`, `copied_from_cited_work`, `reproduced_by_authors`, `unclear` |
| `cited_source_citation_id` | Required when `value_origin` is `copied_from_cited_work`: the `Citation` record in this paper that points to the source. The cited paper may not be in the workspace; when it is, the citation's resolved paper links to it. |
| `condition_overrides_id` | Conditions specific to this row that differ from the experiment's set |
| `evidence` | Links to the table cell or sentence; **required to be accepted** |

**`ResultUncertainty`**: kind (`std_dev`, `std_error`, `confidence_interval`, `min_max`, `not_reported`), values, number of seeds or samples, evidence.

### 3.7 Entities and relationships

**`Entity`**:

| Field | Description |
|---|---|
| `entity_type` | `method`, `model`, `dataset`, `metric`, `task`, `benchmark`, `software`, `hardware`, `researcher`, `institution`, `venue` |
| `canonical_name` | Preferred display name |
| `description` | Short definition, optionally with evidence |
| `status` | `active`, `merged`, `deprecated` |

`EntityAlias` (alias text, alias kind such as `abbreviation`, `spelling_variant`, `former_name`, evidence), `EntityIdentifier` (scheme such as `orcid`, `ror`, `doi`, `github`, `huggingface`, `wikidata`, and value), `EntityMention` (entity, evidence span, surface text, resolution confidence) and `EntityMergeEvent` (source entity, target entity, actor, reason, reversible flag, and for an undo the event it reverts). A merge never deletes the source entity and never rewrites the records that name it. It marks the source `merged` with `merged_into_id`, and every reader follows that chain, so undoing the merge restores every reference. An undo is a second event that names the first.

**`Relationship`**: a typed relation between scientific objects.

| Field | Description |
|---|---|
| `subject_ref`, `object_ref` | Typed references (`paper`, `paper_version`, `entity`, `claim`, `experiment`, `result`) |
| `predicate` | From the controlled vocabulary in §4 |
| `qualifiers` | Structured qualifiers (e.g. `{ "dataset_version": ..., "metric": ... }`) |
| `basis` | `evidence`, `inference`, `human` |
| `inference_rule`, `inference_inputs` | Required when basis is `inference` |
| `review_status` | As for claims |
| `paper_version_id`, `derivation` | For a relationship read from a paper: the version, and the rule that read it (e.g. `relations-1/reports`). A person's relationship has neither |

`RelationshipEvidence` links relationships to evidence spans with a role and verification status, like `ClaimEvidence`.

**`Citation`** (table `paper_citations`): citing paper version, position and label in the reference list, raw reference text, parsed reference fields, resolved cited paper (nullable) with how it was resolved (DOI, arXiv identifier or title; required when the paper is set), reference entry span, the reader that produced it, and the in-text citation spans (`paper_citation_mentions`: the sentences that cite it). A citation is the canonical source of a `CITES` edge; its reference entry is its evidence.

### 3.8 Research analysis (project scope)

**`ConflictAssessment`**: a structured analysis of two potentially incompatible claims or results. There is never a canonical "paper A contradicts paper B" record.

| Field | Description |
|---|---|
| `project_id` | Owning project |
| `side_a_ref`, `side_b_ref` | Claims or results being compared |
| `conflict_type` | `direct_empirical`, `conditional`, `methodological`, `terminological`, `different_scope`, `statistical_uncertainty`, `extraction_artifact`, `insufficient_evidence`, `no_conflict` |
| `matching_conditions`, `differing_conditions`, `unknown_conditions` | Condition keys in each group, with the values on each side |
| `alternative_explanations` | List of `{explanation, evidence_refs}` |
| `status` | `candidate`, `under_review`, `assessed`, `dismissed` |
| `decision` | Reviewer, decision, rationale, timestamp |
| `history` | Previous versions of the assessment |

`ConflictAssessmentEvidence` links evidence to each side with a role.

**`Hypothesis`**:

| Field | Description |
|---|---|
| `project_id`, `origin` (`human`, `system_generated`), `generating_run_id` | Ownership and source |
| `statement` | The proposition to be tested |
| `motivation` | Why this matters, with evidence links |
| `null_hypothesis` | Or `null_not_applicable_reason` |
| `assumptions` | List of stated assumptions |
| `predicted_observation` | What would be observed if the hypothesis is true |
| `supporting_evidence`, `counterevidence` | Links through `HypothesisEvidence` with roles |
| `coverage_record_id` | What was searched (see below) |
| `feasibility` | Data, compute, time and skill constraints |
| `status` | See §5.4 |

**`CoverageRecord`**: the corpus snapshot ID, the queries run, retrieval modes used, external sources searched (with date), number of papers considered, and stated limitations. Every gap analysis and every hypothesis must reference one.

**`ExperimentProposal`**: hypothesis_id, design summary, `condition_set_id` (planned conditions, using the same keys as reported experiments), datasets and versions, metrics with protocols, `ExperimentBaseline` list (baseline method, the reported results it is compared against, comparability status), controls, seeds, compute estimate, status.

**`FalsificationCriterion`**: hypothesis_id, observable outcome, threshold or decision rule, the experiment proposal that would measure it.

**`HumanReview`**: generic review record for any reviewable object (object_ref, reviewer, decision, rationale, timestamp).

### 3.9 Execution and governance

| Object | Purpose |
|---|---|
| `IngestionJob` | One import of one asset; holds the state machine in §5.3 |
| `ExtractionRun` | One extraction over one parse run: model, provider, prompt version, schema version, parser run, token usage, cost estimate, status. Immutable once finished. |
| `RetrievalRun`, `ResearchRun`, `EvaluationRun` | Execution records with configuration, inputs, outputs and versions |
| `ModelRegistry`, `PromptRegistry`, `SchemaRegistry` | Versioned definitions referenced by runs |
| `AuditEvent` | Actor, action, object_ref, tenant, timestamp, before/after summary |
| `OutboxEvent` | Event type, aggregate ref, payload, created_at, processed_at, attempts |
| `ProjectionVersion` | Version and build status of each derived index |

---

## 4. Relationship predicate vocabulary (v1)

| Predicate | Subject → Object | Usual basis |
|---|---|---|
| `CITES` | paper_version → paper | evidence (reference entry) |
| `AUTHORED_BY` | paper → researcher | evidence (title page / metadata) |
| `AFFILIATED_WITH` | researcher → institution | evidence |
| `PROPOSES` | paper → method or model | evidence |
| `EXTENDS` | method → method | evidence or human |
| `VARIANT_OF` | model → method | evidence |
| `USES_DATASET` | experiment → dataset (version) | evidence |
| `EVALUATES_ON_TASK` | experiment → task | evidence |
| `MEASURED_WITH` | experiment → metric | evidence |
| `COMPARES_AGAINST` | experiment → method or model | evidence |
| `REPORTS` | paper_version → result | evidence |
| `INTRODUCES_DATASET` | paper → dataset | evidence |
| `INTRODUCES_METRIC` | paper → metric | evidence |
| `RELATED_TO` | entity → entity | inference only; never shown as a scientific claim |

New predicates require an update to this table and to the graph projection.

The graph projection (ADR-008) also has **structural edges**, which are not relationships and state nothing scientific: they restate a foreign key or a mention row, name that record as their source, and carry no basis or review status.

| Structural edge | Source → Target | Restates |
|---|---|---|
| `HAS_VERSION` | paper → paper_version | the version's `paper_id` |
| `HAS_EXPERIMENT` | paper_version → experiment | the experiment's version |
| `HAS_RESULT` | experiment → result | the result's experiment |
| `RESULT_FOR` | result → method or model | the result's subject entity |
| `MENTIONS` | paper_version → entity | the entity's mentions in that version |

---

## 5. Status vocabularies and lifecycles

### 5.1 Epistemic status (how it is known)

| Value | Meaning | Example |
|---|---|---|
| `measured` | A quantitative observation reported from an experiment | A number in a results table |
| `author_reported` | A factual statement by the authors about what they did or found, not a number | "We train on the Kinetics-600 training split." |
| `author_interpreted` | The authors' explanation, generalization or conclusion | "This suggests that latent rollouts reduce drift." |
| `system_inferred` | Derived by this system from other records | "Paper X and paper Y evaluate on the same split" |
| `human_asserted` | Entered by a user | A researcher's note-turned-claim |

Interfaces must make `author_interpreted`, `system_inferred` and `human_asserted` visually distinct from `measured` and `author_reported`.

### 5.2 Review status (what has been checked)

| From | To | Trigger |
|---|---|---|
| `proposed` | `machine_verified` | All checks in Evidence Policy §5 pass |
| `proposed` | `human_verified` | A reviewer confirms the item directly |
| `proposed` | `rejected` | A reviewer rejects the item |
| `machine_verified` | `human_verified` | A reviewer confirms |
| `machine_verified`, `human_verified` | `disputed` | A reviewer flags it, or a conflict assessment or new evidence challenges it |
| `disputed` | `human_verified` | A reviewer resolves the dispute in its favour |
| `disputed` | `rejected` | A reviewer resolves the dispute against it |
| `rejected` | `proposed` (new version) | A reviewer reopens it; the rejected version is kept |

- **Accepted** means `machine_verified` or `human_verified`. Only accepted items are displayed as facts.
- `proposed` items appear only in the review tray, labelled as unverified.
- `disputed` items are displayed with a dispute banner and links to the reasons.
- Every transition writes a `ClaimReview` (or `HumanReview`) row and an `AuditEvent`.
- A verifier that fails leaves the item `proposed`, records the failure on the evidence link and routes the item to review.

### 5.3 Ingestion job states

```text
UPLOADED → VALIDATING → PARSING → EXTRACTING → VERIFYING → PERSISTING → INDEXING → COMPLETED
Any active state → FAILED | NEEDS_REVIEW | RETRY_PENDING | CANCELLED
RETRY_PENDING → (the failed state) | FAILED | CANCELLED
NEEDS_REVIEW → PERSISTING (after review) | CANCELLED
FAILED → RETRY_PENDING (a person asks for a retry)
```

Each job records the stage it failed in, the failure class (`invalid_input`, `parser_error`, `extraction_schema_violation`, `provider_error`, `budget_exceeded`, `timeout`, `internal_error`) and the attempt count. Retrying restarts from the failed stage, not from the beginning.

- `provider_error`, `timeout` and `internal_error` are retried automatically with backoff until the attempts run out; the other classes go straight to FAILED, because the same input would fail the same way.
- A person may retry a FAILED job (FAILED → RETRY_PENDING); it resumes at its failed stage.
- A job waits in NEEDS_REVIEW when fewer than half of the extracted items could be found in the document. Approval moves it to PERSISTING; the items still pass the evidence policy one by one.
- COMPLETED, FAILED and CANCELLED are final and record when they were reached. At most one unfinished job exists per paper version. The database enforces these transitions (migration `0003`).

### 5.4 Hypothesis status

`draft → proposed → under_review → accepted | rejected → archived`

A hypothesis may move to `accepted` only when invariant I8 holds.

### 5.5 Conflict assessment status

`candidate → under_review → assessed | dismissed`. An `assessed` record must have a `conflict_type` other than null and a reviewer decision.

---

## 6. Invariants

These must hold at all times. Each is enforced in the database where possible, and always in the domain layer and in tests.

| ID | Invariant | Enforcement |
|---|---|---|
| I1 | An accepted claim, research question or result that is taken from a paper (it has a paper version, whether a model extracted it or a person entered it) has at least one evidence link with role `support` and verification status `support_verified` or `human_confirmed`, whose span belongs to the same paper version. | DB constraint trigger + domain rule |
| I2 | Evidence spans, document assets, parse runs and finished extraction runs are immutable. | No UPDATE grants for the application role; corrections create new rows |
| I3 | A paper version's `content_hash` never changes. | Column immutability trigger |
| I4 | A relationship with basis `evidence` has at least one evidence link; basis `inference` has a rule and inputs; basis `human` has a reviewer. | Check constraint + trigger |
| I5 | All tenant-owned rows carry `tenant_id`, and no reference crosses tenants. | Composite foreign keys + row-level security |
| I6 | Every extracted item records the extraction run that produced it; reprocessing creates new items and supersedes old ones, never overwrites them. | Domain rule |
| I7 | Every derived index entry (vector point, graph node or edge, summary) references canonical record IDs and a projection version, and can be rebuilt from canonical data. | Projection tests (drop and rebuild) |
| I8 | A hypothesis is `accepted` only with at least one falsification criterion, a coverage record and a recorded counterevidence search (even if nothing was found). | Domain rule + DB check |
| I9 | Conflicts are recorded as conflict assessments between claims or results, never as paper-to-paper edges. | Schema design (no such predicate) |
| I10 | An accepted numeric result has `value_text` that matches its evidence (table cell or sentence) exactly after normalization. | Verifier + DB flag |
| I11 | No field named or documented as a probability of truth exists. Model scores are named for what they measure. | Schema review |
| I12 | Items from a retracted paper version are flagged in every read model and display. | Read-model join + UI rule |
| I13 | A result whose `value_origin` is `copied_from_cited_work` references the citation of its source. | Check constraint |
| I14 | A `Condition` with `value_source = stated` has an evidence span. | Check constraint |

---

## 7. Worked example (illustrative only)

The values below are invented to show the structure. They do not describe a real paper.

A paper "Example Video Predictor" (arXiv v2) reports in Table 3 that its model reaches an FVD of 87.5 on a robot-pushing dataset, predicting 28 frames from 2 context frames at 64×64, with FVD computed on 256 samples.

```text
Paper            "Example Video Predictor"   identifiers: arxiv_id=XXXX.XXXXX
PaperVersion     arXiv v2   content_hash=sha256:…   primary_asset=PDF
ParseRun         parser=<name> <version>
EvidenceSpan     span_kind=table_cell   page=7   Table 3, row 4, col 2   exact_text="87.5"
EvidenceSpan     span_kind=text   page=6   "we predict 28 frames given 2 context frames at 64×64"
Experiment       label="Table 3: robot pushing"   task=action-conditioned video prediction
ConditionSet     dataset=<robot pushing dataset>        value_source=stated
                 resolution=64x64                       value_source=stated (span on p.6)
                 context_frames=2                       value_source=stated
                 prediction_horizon=28                  value_source=stated
                 action_conditioned=true                value_source=stated
                 fvd_sample_count=256                   value_source=stated
                 fvd_feature_extractor=<not given>      value_source=not_reported
Result           subject=Example Video Predictor   metric=FVD   direction=lower_is_better
                 value_text="87.5"   value_numeric=87.5   value_origin=own_measurement
                 evidence → table cell span (support, support_verified)
Claim            claim_type=comparative_finding
                 proposition="Example Video Predictor achieves lower FVD than Baseline B on <dataset>
                              under the Table 3 setting."
                 epistemic_status=measured   review_status=machine_verified
```

Because `fvd_feature_extractor` is `not_reported`, a comparison of this result with another paper's FVD is flagged *comparable with caveats*, not *comparable* (see Domain Specification §6).

---

## 8. Mapping to the storage layer

| Ontology group | Tables |
|---|---|
| Identity | `tenants`, `organizations`, `users`, `memberships`, `workspaces`, `projects`, `project_members`, `project_papers`, `access_policies` |
| Publications | `papers`, `paper_identifiers`, `paper_versions`, `paper_authors`, `paper_institutions`, `document_assets`, `parse_runs`, `document_sections`, `document_tables`, `document_figures`, `paper_citations`, `paper_citation_mentions` |
| Evidence | `source_spans`, `evidence_annotations` |
| Extracted content | `research_questions`, `research_question_evidence`, `claims`, `claim_versions`, `claim_evidence`, `claim_entities`, `claim_relationships`, `claim_reviews`, `condition_sets`, `conditions` |
| Experiments | `experiments`, `experiment_evidence`, `dataset_versions`, `evaluation_protocols`, `results`, `result_evidence`, `result_uncertainties` |
| Entities and relationships | `entities`, `entity_aliases`, `entity_identifiers`, `entity_mentions`, `entity_merge_events`, `relationships`, `relationship_evidence` |
| Analysis | `conflict_assessments`, `conflict_assessment_evidence`, `hypotheses`, `hypothesis_evidence`, `coverage_records`, `experiment_proposals`, `experiment_baselines`, `falsification_criteria`, `human_reviews` |
| Execution and governance | `ingestion_jobs`, `extraction_runs`, `retrieval_runs`, `research_runs`, `research_run_citations`, `evaluation_runs`, `model_registry`, `prompt_registry`, `schema_registry`, `audit_events`, `outbox_events`, `projection_versions` |
| Derived (rebuildable) | `document_chunks`, `kg_nodes`, `kg_edges`, vector collections, GraphRAG artifacts. Each `kg_edges` row names exactly one canonical source: the `relationship_id` (copying its `basis` and `review_status`), the `citation_id` of a `CITES` edge, or for a structural edge the `record_type` and `record_id` it restates. Evidence is reached through the canonical record (ADR-008). |

Additions relative to the master plan's table list: `parse_runs`, `project_papers`, `research_questions`, `condition_sets`/`conditions` (a shared structure replacing separate claim and experiment condition shapes), `result_evidence`, `entity_mentions`, `coverage_records` and `projection_versions`. Each is needed to satisfy an invariant above.

Changes made when the schema was implemented:

- `datasets` and `evaluation_metrics` are not separate tables. A dataset or metric is an entity (`entities.entity_type`), so it shares aliases, identifiers, mentions and merging with every other entity. `dataset_versions` and `evaluation_protocols` reference the entity, and the database checks its type.
- `paper_identifiers` holds the typed identifier list of a paper and makes registration idempotent.
- `document_chunks` holds the retrieval units cut from a parse run (M4). The vector index stores their vectors and identifiers only; text shown in a search result is read from this table under row-level security. Chunks are derived: they are deleted and rebuilt from the stored parse output.
- `research_run_citations` holds the evidence bundle of an answer (M4): one row per statement and cited span, with the outcome of every verification layer. Rows are immutable, as are finished `research_runs` and `retrieval_runs`.
- `paper_citation_mentions` holds the in-text citation spans of a citation.
- `relationships` gained `paper_version_id` and `derivation` (M5): which version a derived relationship was read from and by which rule. A unique index makes deriving one extraction run twice impossible.
- `paper_citations` gained `label`, `resolution` and `derivation` (M5), and a citation's position in its reference list is unique.
- `research_question_evidence` and `experiment_evidence` hold the evidence links that §3.4 and §3.6 require, in the same shape as `claim_evidence`.
- The model, prompt and schema registries are global tables without `tenant_id`: they describe the deployed system, not tenant data.

---

## 9. Decisions on the open questions

All five were decided on 2026-12-08 by accepting the proposed defaults.

| ID | Question | Decision | Where it is enforced |
|---|---|---|---|
| OQ-1 | Share extractions of public papers across tenants? | No, nothing is shared in v1 (§2) | Row-level security and composite foreign keys on every tenant-owned table |
| OQ-2 | Are claims scoped to the workspace or to each project? | Extracted content belongs to the workspace; analysis, including `human_asserted` claims, belongs to a project (§2) | Table scopes; check constraint on `claims` |
| OQ-3 | Does `machine_verified` require a model-based support check in addition to the deterministic checks? | Yes, both (Evidence Policy §5) | Verifier, built with extraction; until then only human review can accept an item |
| OQ-4 | May researchers edit an extracted claim directly? | No. A correction is a new version that supersedes the original | Column-immutability triggers; the correction operation |
| OQ-5 | Minimum condition keys before a result can be accepted | `dataset`, `split` and `metric_implementation` must be present (the last may be `not_reported`); other key conditions may be `not_reported` | Result acceptance rule, built with the result services |
