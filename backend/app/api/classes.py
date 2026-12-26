"""What each operation of the API costs, which decides how often it may be called (ADR-034).

Every route has to be in this list. ``tests/unit/test_request_classes.py`` compares it with the
routes of the application, so a new route fails there until somebody has thought about its cost.
Until then it is limited like the most expensive work.
"""

from collections.abc import Mapping

from app.application.limits import RequestClass

CLASSES: Mapping[RequestClass, frozenset[str]] = {
    RequestClass.EXEMPT: frozenset({"getHealth", "getReadiness"}),
    RequestClass.PUBLIC: frozenset({"getServerMeta"}),
    # One or a few indexed queries.
    RequestClass.READ: frozenset(
        {
            "getMe", "listWorkspaces", "getWorkspace", "getWorkspaceOverview", "listProjects",
            "listProjectPapers",
            "listPapers", "getPaper", "listPaperVersions", "describePaperVersions",
            "getPaperVersion", "listParseRuns", "listEvidenceSpans", "getEvidenceSpan",
            "listClaims", "getClaim",
            "listIngestionJobs", "getIngestionJob",
            "getDocumentStructure", "listExtractionRuns", "getExtractionRun",
            "listResearchQuestions", "listResults", "listEntities", "listProjectResults",
            "listResearchRuns", "getResearchRun", "getSearchIndexStatus",
            "getGraphStatus", "getGraphEdgeEvidence", "listEntityPapers", "listRelationships",
            "getRelationship", "listVersionRelationships", "listVersionCitations",
            "listMergeCandidates", "getEntityHistory",
            "getGraphRagStatus", "listCommunities", "getCommunity",
            "listConflictAssessments", "getConflictAssessment", "listConflictHistory",
            "listGapAnalyses", "getGapAnalysis", "listHypotheses", "getHypothesis",
            "listModelProviders", "getWorkspaceAiSettings",
            "listDeletions", "listOrganizationDeletions", "listExports", "getExport",
            "listApiTokens", "listOrganizationApiTokens", "listOrganizationMembers",
        }
    ),
    RequestClass.SEARCH: frozenset(
        {
            # the search index, or a walk through the graph
            "searchProject", "searchGraphNodes", "getGraphNeighborhood", "findGraphPaths",
            "getGraphScene", "getSemanticLayout", "getCitationGraph",
            # comparisons over a whole project
            "runGapAnalysis", "discoverConflicts",
            # a whole file is read from storage, and its checksum computed
            "getAssetContent", "resolveEvidenceSpan",
            # every record of a workspace or project is counted
            "previewWorkspaceDeletion", "previewProjectDeletion",
        }
    ),
    RequestClass.WRITE: frozenset(
        {
            "createWorkspace", "createProject", "addProjectPaper", "removeProjectPaper",
            "registerPaper", "registerPaperVersion", "registerParseRun", "createEvidenceSpan",
            "createClaim", "addClaimEvidence", "decideClaimEvidence", "reviewClaim",
            "correctClaim",
            "cancelIngestionJob",
            "reviewRelationship", "mergeEntity", "revertEntityMerge",
            "openConflictAssessment", "refreshConflictAssessment", "reviseConflictAssessment",
            "startConflictReview", "assessConflict", "dismissConflict",
            "draftHypothesisFromGap", "draftHypothesisFromConflict", "createHypothesis",
            "updateHypothesis", "addHypothesisEvidence", "removeHypothesisEvidence",
            "addFalsificationCriterion", "removeFalsificationCriterion",
            "addExperimentProposal", "removeExperimentProposal", "proposeHypothesis",
            "submitHypothesis", "reviewHypothesis", "archiveHypothesis",
            "setWorkspaceTaskModel", "setOrganizationTaskModel", "deleteProviderCredential",
            "deleteWorkspace", "deleteProject", "cancelDeletion",
            "createApiToken", "rotateApiToken", "revokeApiToken", "revokeOrganizationApiToken",
            "setApiTokenSettings", "endMySessions", "endMemberSessions",
        }
    ),
    RequestClass.UPLOAD: frozenset(
        {
            "uploadPaper",
            # no file, but the same work for the worker
            "reingestPaperVersion", "retryIngestionJob", "approveIngestionJob",
        }
    ),
    RequestClass.MODEL: frozenset(
        {
            "askResearchQuestion", "askResearchQuestionStreamed",
            "searchHypothesisCounterevidence", "requestGraphRagBuild",
            # a request to the provider with the organization's key
            "createProviderCredential", "updateProviderCredential", "checkProviderCredential",
            "listCredentialModels",
        }
    ),
    RequestClass.EXPORT: frozenset({"exportWorkspace", "exportProject", "downloadExport"}),
}  # fmt: skip

# Operations whose body is a file. All others get the small limit for JSON.
UPLOADS_A_FILE = frozenset({"uploadPaper"})

_CLASS_OF = {operation: kind for kind, names in CLASSES.items() for operation in names}


def class_of(operation_id: str | None) -> RequestClass:
    return _CLASS_OF.get(operation_id or "", RequestClass.MODEL)
