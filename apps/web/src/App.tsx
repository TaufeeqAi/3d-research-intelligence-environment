import { ExplorerPreview } from "./components/ExplorerPreview";
import { SystemStatus } from "./components/SystemStatus";

export function App() {
  return (
    <div className="app">
      <header className="app__header">
        <h1>Research Intelligence</h1>
        <p>Evidence-grounded research environment — engineering foundation build.</p>
      </header>
      <main className="app__main">
        <SystemStatus />
        <ExplorerPreview />
      </main>
    </div>
  );
}
