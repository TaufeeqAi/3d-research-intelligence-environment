"""What every operation of the API is expected to require, and a complete request for it.

``OPERATIONS`` is the declaration the route tests work from. A route that is not in it fails
``test_every_route_declares_what_it_requires``, and an identifier the API accepts that no
request here carries fails ``test_every_identifier_a_route_accepts_is_attacked``. To add a
route: name its permission and give a request in which every identifier, in the path, the query
and the body, is an ``Id`` naming a record of the test workspaces (``world.py``).
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from app.domain.identity.policy import Permission

P = Permission


class Id(str):
    """The name of a record in ``World.ids``, standing where its identifier goes."""

    __slots__ = ()


@dataclass(frozen=True)
class Call:
    json: Any = None
    query: Mapping[str, Any] = field(default_factory=dict)
    # Form fields of an upload; the file is added when the request is made.
    form: Mapping[str, str] | None = None


@dataclass(frozen=True)
class Operation:
    # None: any signed-in person, whatever their role.
    permission: Permission | None
    # More than one when some identifiers exclude each other.
    calls: tuple[Call, ...] = (Call(),)
    # Path parameters whose name alone does not say which record is meant.
    path: Mapping[str, str] = field(default_factory=dict)


# No credentials needed. Everything else must refuse a request without them.
PUBLIC = {"getHealth", "getReadiness", "getServerMeta"}
# Routes FastAPI adds: the API description and its page, which hold no data.
PUBLIC_PAGES = {"/api/v1/openapi.json", "/api/docs", "/docs/oauth2-redirect"}

PATH: Mapping[str, str] = {
    "workspace_id": Id("workspace"),
    "organization_id": Id("organization"),
    "project_id": Id("project"),
    "paper_id": Id("paper"),
    "version_id": Id("version"),
    "paper_version_id": Id("version"),
    "parse_run_id": Id("parse_run"),
    "span_id": Id("span"),
    "claim_id": Id("claim"),
    "job_id": Id("job"),
    "asset_id": Id("asset"),
    "node_id": Id("node"),
    "relationship_id": Id("relationship"),
    "entity_id": Id("entity"),
    "event_id": Id("merge_event"),
    "community_id": Id("community"),
    "assessment_id": Id("assessment"),
    "hypothesis_id": Id("hypothesis"),
    "criterion_id": Id("criterion"),
    "proposal_id": Id("proposal"),
    "credential_id": Id("credential"),
    "deletion_id": Id("deletion"),
    "export_id": Id("export"),
    "token_id": Id("api_token"),
    "user_id": Id("person"),
    "task": "theme_reports",
}


def op(
    permission: Permission | None,
    json: Any = None,
    *,
    query: Mapping[str, Any] | None = None,
    form: Mapping[str, str] | None = None,
    **path: str,
) -> Operation:
    return Operation(permission, (Call(json, query or {}, form),), path)


def ops(permission: Permission | None, *calls: Call) -> Operation:
    return Operation(permission, calls)


_CLAIM = {
    "claim_type": "empirical_finding",
    "proposition": "Planted.",
    "epistemic_status": "human_asserted",
}
_SPAN = {"page_start": 1, "page_end": 1, "exact_text": "Planted."}
_IN_PROJECT = {"project_id": Id("project")}
_MODEL = {"kind": "model", "credential_id": Id("credential"), "model": "llama-3.3-70b-versatile"}
_ASK = {"question": "What FVD does WorldSim reach?", "paper_ids": [Id("paper")]}

OPERATIONS: Mapping[str, Operation] = {
    # ------------------------------------------------------------------------ identity
    "getMe": op(None),
    "listWorkspaces": op(None),
    "createWorkspace": op(
        P.MANAGE_WORKSPACES, {"organization_id": Id("organization"), "name": "Planted"}
    ),
    "getWorkspace": op(P.READ),
    "getWorkspaceOverview": op(P.READ),
    "listProjects": op(P.READ),
    "createProject": op(P.MANAGE_PROJECTS, {"name": "Planted"}),
    "listProjectPapers": op(P.READ),
    "addProjectPaper": op(P.MANAGE_PROJECTS),
    "removeProjectPaper": op(P.MANAGE_PROJECTS),
    # ------------------------------------------------------------------------- library
    "registerPaper": op(P.WRITE_LIBRARY, {"title": "Planted"}),
    "listPapers": op(P.READ),
    "getPaper": op(P.READ),
    "registerPaperVersion": op(
        P.WRITE_LIBRARY,
        {
            "version_label": "planted",
            "source": "other",
            "sha256": "0" * 64,
            "byte_size": 1,
            "supersedes_version_id": Id("version"),
        },
    ),
    "listPaperVersions": op(P.READ),
    "describePaperVersions": op(P.READ, query={"ids": [Id("version")]}),
    "getPaperVersion": op(P.READ),
    "registerParseRun": op(P.WRITE_LIBRARY, {"parser_name": "planted", "parser_version": "1"}),
    "listParseRuns": op(P.READ),
    "createEvidenceSpan": ops(
        P.WRITE_LIBRARY,
        Call(
            {
                **_SPAN,
                "span_kind": "text",
                "char_start": 0,
                "char_end": 8,
                "section_id": Id("section"),
            }
        ),
        Call(
            {
                **_SPAN,
                "span_kind": "table_cell",
                "table_id": Id("table"),
                "cell_refs": [{"row": 0, "column": 0}],
            }
        ),
    ),
    "listEvidenceSpans": op(P.READ),
    "getEvidenceSpan": op(P.READ),
    # -------------------------------------------------------------------------- claims
    "createClaim": ops(
        P.WRITE_CLAIMS,
        Call(
            {
                **_CLAIM,
                "epistemic_status": "measured",
                "paper_version_id": Id("version"),
                "evidence": [{"evidence_span_id": Id("span")}],
            }
        ),
        Call({**_CLAIM, "project_id": Id("project")}),
    ),
    "listClaims": ops(
        P.READ,
        Call(query={"paper_version_id": Id("version")}),
        Call(query={**_IN_PROJECT, "include_papers": True}),
    ),
    "getClaim": op(P.READ),
    "addClaimEvidence": op(P.WRITE_CLAIMS, {"evidence_span_id": Id("span")}),
    "decideClaimEvidence": op(P.REVIEW, {"confirmed": True}, link_id=Id("claim_link")),
    "reviewClaim": op(P.REVIEW, {"to_status": "human_verified"}),
    "correctClaim": op(P.WRITE_CLAIMS, {"proposition": "Planted."}),
    # ----------------------------------------------------------------------- ingestion
    "uploadPaper": op(P.WRITE_LIBRARY, form={"title": "Planted"}),
    "reingestPaperVersion": op(P.WRITE_LIBRARY),
    "listIngestionJobs": op(P.READ, query={"paper_version_id": Id("version")}),
    "getIngestionJob": op(P.READ),
    "retryIngestionJob": op(P.WRITE_LIBRARY),
    "approveIngestionJob": op(P.REVIEW),
    "cancelIngestionJob": op(P.WRITE_LIBRARY),
    # ----------------------------------------------------------------------- documents
    "getAssetContent": op(P.READ),
    "getDocumentStructure": op(P.READ),
    "resolveEvidenceSpan": op(P.READ),
    "listExtractionRuns": op(P.READ),
    "getExtractionRun": op(P.READ, run_id=Id("extraction_run")),
    "listResearchQuestions": op(P.READ),
    "listResults": op(P.READ),
    "listEntities": op(P.READ),
    "listProjectResults": op(
        P.READ, query={"metric_id": Id("metric"), "reference_result_id": Id("result")}
    ),
    # ------------------------------------------------------------------------ research
    "searchProject": op(P.READ, {"query": "FVD of WorldSim", "paper_ids": [Id("paper")]}),
    "askResearchQuestion": op(P.READ, _ASK),
    "askResearchQuestionStreamed": op(P.READ, _ASK),
    "listResearchRuns": op(P.READ),
    "getResearchRun": op(P.READ, run_id=Id("research_run")),
    "getSearchIndexStatus": op(P.READ),
    # --------------------------------------------------------------------------- graph
    "getGraphStatus": op(P.READ),
    "searchGraphNodes": op(P.READ, query=_IN_PROJECT),
    "getGraphNeighborhood": op(P.READ, query=_IN_PROJECT),
    "findGraphPaths": op(
        P.READ, query={"source": Id("node"), "target": Id("other_node"), **_IN_PROJECT}
    ),
    "getGraphScene": op(P.READ, query={"focus_node_id": Id("node"), **_IN_PROJECT}),
    "getSemanticLayout": op(P.READ, query=_IN_PROJECT),
    "getGraphEdgeEvidence": op(P.READ, query={"edge_id": [Id("edge")], **_IN_PROJECT}),
    "getCitationGraph": op(P.READ, query=_IN_PROJECT),
    "listEntityPapers": op(P.READ, query=_IN_PROJECT),
    "listRelationships": op(P.READ),
    "getRelationship": op(P.READ),
    "reviewRelationship": op(P.REVIEW, {"to_status": "human_verified"}),
    "listVersionRelationships": op(P.READ),
    "listVersionCitations": op(P.READ),
    "listMergeCandidates": op(P.READ),
    "mergeEntity": op(P.REVIEW, {"target_entity_id": Id("other_entity"), "reason": "Planted."}),
    "revertEntityMerge": op(P.REVIEW, {"reason": "Planted."}),
    "getEntityHistory": op(P.READ),
    "getGraphRagStatus": op(P.READ),
    "requestGraphRagBuild": op(P.MANAGE_WORKSPACES),
    "listCommunities": op(P.READ, query={"parent_id": Id("community")}),
    "getCommunity": op(P.READ),
    # ----------------------------------------------------------------------- conflicts
    "discoverConflicts": op(P.WRITE_CLAIMS),
    "openConflictAssessment": op(
        P.WRITE_CLAIMS,
        {
            "side_a": {"type": "result", "id": Id("result")},
            "side_b": {"type": "claim", "id": Id("claim")},
        },
    ),
    "listConflictAssessments": op(P.READ, query={"side_id": Id("result")}),
    "getConflictAssessment": op(P.READ),
    "listConflictHistory": op(P.READ),
    "refreshConflictAssessment": op(P.WRITE_CLAIMS, {}),
    "reviseConflictAssessment": op(P.WRITE_CLAIMS, {}),
    "startConflictReview": op(P.REVIEW, {}),
    "assessConflict": op(P.REVIEW, {"conflict_type": "conditional", "decision": "Planted."}),
    "dismissConflict": op(P.REVIEW, {"rationale": "Planted."}),
    "runGapAnalysis": op(P.READ, {"metric_id": Id("metric")}),
    "listGapAnalyses": op(P.READ),
    "getGapAnalysis": op(P.READ, run_id=Id("gap_run")),
    # ---------------------------------------------------------------------- hypotheses
    "draftHypothesisFromGap": op(
        P.WRITE_CLAIMS, {"gap_run_id": Id("gap_run"), "candidate_index": 0}
    ),
    "draftHypothesisFromConflict": op(P.WRITE_CLAIMS, {"assessment_id": Id("assessment")}),
    "createHypothesis": op(P.WRITE_CLAIMS, {"statement": "Planted."}),
    "listHypotheses": op(P.READ),
    "getHypothesis": op(P.READ),
    "updateHypothesis": op(P.WRITE_CLAIMS, {"motivation": "Planted."}),
    "addHypothesisEvidence": ops(
        P.WRITE_CLAIMS,
        Call({"evidence_role": "support", "evidence_span_id": Id("span")}),
        Call({"evidence_role": "support", "claim_id": Id("claim")}),
        Call({"evidence_role": "support", "result_id": Id("result")}),
    ),
    "removeHypothesisEvidence": op(P.WRITE_CLAIMS, link_id=Id("hypothesis_link")),
    "addFalsificationCriterion": op(
        P.WRITE_CLAIMS,
        {
            "observable_outcome": "Planted.",
            "decision_rule": "Planted.",
            "experiment_proposal_id": Id("proposal"),
        },
    ),
    "removeFalsificationCriterion": op(P.WRITE_CLAIMS),
    "addExperimentProposal": op(
        P.WRITE_CLAIMS,
        {
            "design_summary": "Planted.",
            "baselines": [{"entity_id": Id("entity"), "reported_result_id": Id("result")}],
        },
    ),
    "removeExperimentProposal": op(P.WRITE_CLAIMS),
    "searchHypothesisCounterevidence": op(P.WRITE_CLAIMS, {}),
    "proposeHypothesis": op(P.WRITE_CLAIMS, {}),
    "submitHypothesis": op(P.WRITE_CLAIMS, {}),
    "reviewHypothesis": op(P.REVIEW, {"decision": "approved"}),
    "archiveHypothesis": op(P.MANAGE_PROJECTS, {}),
    # ---------------------------------------------------------------- models and keys
    "listModelProviders": op(None),
    "getWorkspaceAiSettings": op(P.READ),
    "setWorkspaceTaskModel": op(P.MANAGE_WORKSPACES, _MODEL),
    "setOrganizationTaskModel": op(P.MANAGE_AI_PROVIDERS, _MODEL),
    "createProviderCredential": op(
        P.MANAGE_AI_PROVIDERS,
        {
            "provider": "groq",
            "label": "Planted",
            "api_key": "gsk_test_" + "p" * 34,  # gitleaks:allow
        },
    ),
    "updateProviderCredential": op(P.MANAGE_AI_PROVIDERS, {"label": "Planted"}),
    "deleteProviderCredential": op(P.MANAGE_AI_PROVIDERS),
    "checkProviderCredential": op(P.MANAGE_AI_PROVIDERS),
    "listCredentialModels": op(P.MANAGE_WORKSPACES),
    # ----------------------------------------------------------------- deletion and export
    "previewWorkspaceDeletion": op(P.EXPORT_AND_DELETE_WORKSPACES),
    "deleteWorkspace": op(P.EXPORT_AND_DELETE_WORKSPACES, {"confirm_name": "Planted"}),
    "previewProjectDeletion": op(P.EXPORT_AND_DELETE_PROJECTS),
    "deleteProject": op(P.EXPORT_AND_DELETE_PROJECTS, {"confirm_name": "Planted"}),
    "listDeletions": op(P.READ),
    "listOrganizationDeletions": op(None),
    "cancelDeletion": op(P.EXPORT_AND_DELETE_PROJECTS),
    "exportWorkspace": op(P.EXPORT_AND_DELETE_WORKSPACES),
    "exportProject": op(P.EXPORT_AND_DELETE_PROJECTS),
    "listExports": op(P.READ, query=_IN_PROJECT),
    "getExport": op(P.EXPORT_AND_DELETE_PROJECTS),
    "downloadExport": op(P.EXPORT_AND_DELETE_PROJECTS),
    # -------------------------------------------------------------- API tokens and sessions
    "listApiTokens": op(None),
    "createApiToken": op(
        P.READ,
        {
            "organization_id": Id("organization"),
            "workspace_id": Id("workspace"),
            "name": "Planted",
            "scopes": ["read"],
            "expires_in_days": 1,
        },
    ),
    # One's own token; anybody else's is not found.
    "rotateApiToken": op(None, {"expires_in_days": 1}),
    "revokeApiToken": op(None),
    "listOrganizationApiTokens": op(P.MANAGE_ACCESS),
    "revokeOrganizationApiToken": op(P.MANAGE_ACCESS),
    "setApiTokenSettings": op(P.MANAGE_ACCESS, {"enabled": True}),
    "endMySessions": op(None, {}),
    "listOrganizationMembers": op(P.MANAGE_ACCESS),
    "endMemberSessions": op(P.MANAGE_ACCESS, {}),
}

# Closed to API tokens although a token may hold the permission, or none is needed (ADR-035).
# So is everything whose permission no token can hold; both are tested with a real token.
PEOPLE_ONLY = {
    "listModelProviders",
    "getWorkspaceAiSettings",
    "listDeletions",
    "listOrganizationDeletions",
    "listExports",
    "listApiTokens",
    "createApiToken",
    "rotateApiToken",
    "revokeApiToken",
    "endMySessions",
}


# ------------------------------------------------------------------------ filling in requests
def places(value: Any, path: str) -> Iterator[tuple[str, str]]:
    """Every ``Id`` in a value, with where it stands: ``body.side_a.id``."""
    if isinstance(value, Id):
        yield path, str(value)
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield from places(item, f"{path}.{key}")
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from places(item, path)


def filled(value: Any, ids: Mapping[str, str], path: str, swapped: Mapping[str, str]) -> Any:
    """The value with each ``Id`` replaced by the record's identifier, or by what ``swapped``
    puts at its place."""
    if isinstance(value, Id):
        return swapped.get(path) or ids[value]
    if isinstance(value, Mapping):
        return {k: filled(v, ids, f"{path}.{k}", swapped) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [filled(item, ids, path, swapped) for item in value]
    return value
