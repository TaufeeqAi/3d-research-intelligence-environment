import { EmptyState, Spinner } from "@research/ui";
import { Compass } from "lucide-react";
import { lazy, Suspense } from "react";
import { Link, Navigate, Route, Routes } from "react-router";

import { AppShell, RequireSession } from "./components/AppShell";
import { WorkspaceLayout } from "./components/WorkspaceLayout";
import { AccessPage } from "./features/access/AccessPage";
import { ConflictPage } from "./features/analysis/ConflictPage";
import { ConflictsPage } from "./features/analysis/ConflictsPage";
import { GapAnalysisPage, GapsPage } from "./features/analysis/GapsPage";
import { HypothesesPage } from "./features/analysis/HypothesesPage";
import { HypothesisPage } from "./features/analysis/HypothesisPage";
import { ProjectDataPage, WorkspaceDataPage } from "./features/data/DataPages";
import { EntitiesPage } from "./features/entities/EntitiesPage";
import { EntityPage } from "./features/entities/EntityPage";
import { ExplorePage } from "./features/explore/ExplorePage";
import { MapPage } from "./features/map/MapPage";
import { HomePage } from "./features/home/HomePage";
import { OverviewPage } from "./features/overview/OverviewPage";
import { IngestionPage } from "./features/ingestion/IngestionPage";
import { LibraryPage } from "./features/library/LibraryPage";
import { PaperPage } from "./features/papers/PaperPage";
import { AskPanel } from "./features/projects/AskPanel";
import { ProjectLayout } from "./features/projects/ProjectLayout";
import { ProjectPapers } from "./features/projects/ProjectPapers";
import { ProjectsPage } from "./features/projects/ProjectsPage";
import { ResultsTable } from "./features/projects/ResultsTable";
import { RunHistory, RunView } from "./features/projects/RunHistory";
import { SearchPanel } from "./features/projects/SearchPanel";
import { EvidenceRedirect, ReaderPage } from "./features/reader/ReaderPage";
import { ReviewPage } from "./features/review/ReviewPage";
import { AiSettingsPage } from "./features/settings/AiSettingsPage";
import { AuthCallbackPage } from "./features/signin/AuthCallbackPage";
import { SignInPage } from "./features/signin/SignInPage";
import { SystemPage } from "./features/system/SystemPage";
import { ThemePage } from "./features/themes/ThemePage";
import { ThemesPage } from "./features/themes/ThemesPage";
import { paths } from "./routes";

// A performance harness for the 3D scene; three.js loads only when it is opened.
const SceneLab = lazy(() => import("./features/lab/SceneLab"));

function SceneLabRoute() {
  return (
    <Suspense
      fallback={
        <p className="m-0 flex h-dvh items-center justify-center gap-2 text-sm text-fg-muted">
          <Spinner />
          Loading the scene lab…
        </p>
      }
    >
      <SceneLab />
    </Suspense>
  );
}

function NotFound() {
  return (
    <EmptyState title="Page not found" icon={Compass}>
      <p>The address may be mistyped, or the page has moved.</p>
      <p className="mt-3">
        <Link to={paths.home()}>Back to your workspaces</Link>
      </p>
    </EmptyState>
  );
}

/**
 * Every journey of the research workspace works here without the 3D view (architecture
 * charter §2): the 3D explorer only ever shows what these pages already show.
 */
export function App() {
  return (
    <Routes>
      <Route path="/lab/scene" element={<SceneLabRoute />} />
      <Route element={<AppShell />}>
        <Route path="/sign-in" element={<SignInPage />} />
        <Route path="/auth/callback" element={<AuthCallbackPage />} />
        <Route path="/system" element={<SystemPage />} />
        <Route element={<RequireSession />}>
          <Route index element={<HomePage />} />
          <Route path="/w/:workspaceId" element={<WorkspaceLayout />}>
            <Route index element={<Navigate to="overview" replace />} />
            <Route path="overview" element={<OverviewPage />} />
            <Route path="library" element={<LibraryPage />} />
            <Route path="ingestion" element={<IngestionPage />} />
            <Route path="papers/:paperId" element={<PaperPage />} />
            <Route path="read/:versionId" element={<ReaderPage />} />
            <Route path="evidence/:spanId" element={<EvidenceRedirect />} />
            <Route path="review" element={<ReviewPage />} />
            <Route path="entities" element={<EntitiesPage />} />
            <Route path="entities/:entityId" element={<EntityPage />} />
            <Route path="map" element={<MapPage />} />
            <Route path="explore" element={<ExplorePage />} />
            <Route path="themes" element={<ThemesPage />} />
            <Route path="themes/:communityId" element={<ThemePage />} />
            <Route path="projects" element={<ProjectsPage />} />
            <Route path="projects/:projectId" element={<ProjectLayout />}>
              <Route index element={<Navigate to="ask" replace />} />
              <Route path="papers" element={<ProjectPapers />} />
              <Route path="ask" element={<AskPanel />} />
              <Route path="search" element={<SearchPanel />} />
              <Route path="results" element={<ResultsTable />} />
              <Route path="runs" element={<RunHistory />} />
              <Route path="runs/:runId" element={<RunView />} />
              <Route path="conflicts" element={<ConflictsPage />} />
              <Route path="conflicts/:assessmentId" element={<ConflictPage />} />
              <Route path="gaps" element={<GapsPage />} />
              <Route path="gaps/:runId" element={<GapAnalysisPage />} />
              <Route path="hypotheses" element={<HypothesesPage />} />
              <Route path="hypotheses/:hypothesisId" element={<HypothesisPage />} />
              <Route path="data" element={<ProjectDataPage />} />
            </Route>
            <Route path="settings" element={<Navigate to="ai" replace />} />
            <Route path="settings/ai" element={<AiSettingsPage />} />
            <Route path="access" element={<AccessPage />} />
            <Route path="data" element={<WorkspaceDataPage />} />
          </Route>
          <Route path="*" element={<NotFound />} />
        </Route>
      </Route>
    </Routes>
  );
}
