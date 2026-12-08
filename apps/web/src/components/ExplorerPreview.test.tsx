import { explorerUiStore } from "@research/state";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { ExplorerPreview } from "./ExplorerPreview";

beforeEach(() => explorerUiStore.setState({ selectedNodeId: null, scenePreviewOpen: false }));
afterEach(cleanup);

describe("ExplorerPreview", () => {
  it("lists every sample node without needing the 3D view", () => {
    render(<ExplorerPreview />);

    const list = screen.getByRole("list", { name: "Sample graph nodes" });
    expect(list.querySelectorAll("li")).toHaveLength(7);
    expect(screen.queryByText("Loading 3D view…")).toBeNull();
  });

  it("selects a node from the list and records it in shared UI state", () => {
    render(<ExplorerPreview />);

    const button = screen.getByRole("button", { name: /Paper A/ });
    fireEvent.click(button);

    expect(button.getAttribute("aria-pressed")).toBe("true");
    expect(explorerUiStore.getState().selectedNodeId).toBe("sample-paper-a");
  });
});
