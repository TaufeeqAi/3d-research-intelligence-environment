import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { EmptyState } from "./EmptyState";
import { Notice } from "./Notice";
import { Panel } from "./Panel";
import { StatusBadge } from "./StatusBadge";

afterEach(cleanup);

describe("StatusBadge", () => {
  it("writes the tone as text so colour is not the only signal", () => {
    render(<StatusBadge tone="error" />);

    expect(screen.getByText("Error")).toBeTruthy();
  });

  it("uses a custom label when given", () => {
    render(<StatusBadge tone="ok">Database reachable</StatusBadge>);

    expect(screen.getByText("Database reachable")).toBeTruthy();
  });
});

describe("Panel", () => {
  it("is a labelled region named by its title", () => {
    render(
      <Panel title="System status">
        <p>content</p>
      </Panel>,
    );

    expect(screen.getByRole("region", { name: "System status" })).toBeTruthy();
  });
});

describe("Notice", () => {
  it("announces an error at once and other messages politely", () => {
    render(
      <>
        <Notice tone="error" title="Upload failed">
          The file is not a PDF.
        </Notice>
        <Notice title="Indexing">Two papers are still being indexed.</Notice>
      </>,
    );

    expect(screen.getByRole("alert").textContent).toContain("The file is not a PDF.");
    expect(screen.getByRole("status").textContent).toContain("Two papers are still being indexed.");
  });
});

describe("EmptyState", () => {
  it("says what is missing and offers the next step", () => {
    render(<EmptyState title="No papers yet" action={<button type="button">Upload</button>} />);

    expect(screen.getByText("No papers yet")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Upload" })).toBeTruthy();
  });
});
