import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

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
