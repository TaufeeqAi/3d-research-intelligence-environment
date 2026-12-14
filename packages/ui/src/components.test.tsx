import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import {
  Button,
  DataTable,
  EmptyState,
  Field,
  initials,
  Input,
  Notice,
  Panel,
  Progress,
  StatusBadge,
  type Column,
} from "./index";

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

describe("Button", () => {
  it("is a plain button unless told otherwise, so it never submits a form by accident", () => {
    render(<Button>Save</Button>);

    expect(screen.getByRole("button", { name: "Save" }).getAttribute("type")).toBe("button");
  });

  it("lends its look to a link", () => {
    render(
      <Button asChild>
        <a href="/papers">Papers</a>
      </Button>,
    );

    const link = screen.getByRole("link", { name: "Papers" });
    expect(link.getAttribute("type")).toBeNull();
    expect(link.getAttribute("data-slot")).toBe("button");
  });
});

describe("Field", () => {
  it("names its control and reads the help and the error with it", () => {
    render(
      <Field label="Name" hint="Shown to everyone in the workspace." error="A name is needed.">
        <Input />
      </Field>,
    );

    const input = screen.getByLabelText("Name");
    const described = (input.getAttribute("aria-describedby") ?? "").split(" ");
    const texts = described.map((id) => document.getElementById(id)?.textContent);
    expect(texts).toEqual(["Shown to everyone in the workspace.", "A name is needed."]);
    expect(input.getAttribute("aria-invalid")).toBe("true");
  });
});

interface Row {
  id: string;
  title: string;
  year: number | null;
}

const COLUMNS: Column<Row>[] = [
  { id: "title", header: "Title", cell: (row) => row.title, sortValue: (row) => row.title },
  { id: "year", header: "Year", cell: (row) => row.year ?? "—", sortValue: (row) => row.year },
];

function titles(): string[] {
  const rows = within(screen.getByRole("table")).getAllByRole("row").slice(1);
  return rows.map((row) => within(row).getAllByRole("cell")[0]?.textContent ?? "");
}

describe("DataTable", () => {
  const rows: Row[] = [
    { id: "1", title: "World Models", year: 2018 },
    { id: "2", title: "Dreamer", year: null },
    { id: "3", title: "Atari 100k", year: 2019 },
  ];

  it("sorts by a column, then the other way, then back to the given order", () => {
    render(<DataTable caption="Papers" columns={COLUMNS} rows={rows} rowKey={(row) => row.id} />);
    const year = screen.getByRole("button", { name: /year/i });

    fireEvent.click(year);
    expect(titles()).toEqual(["World Models", "Atari 100k", "Dreamer"]);
    expect(screen.getByRole("columnheader", { name: /year/i }).getAttribute("aria-sort")).toBe(
      "ascending",
    );

    fireEvent.click(year);
    // A missing value stays last whichever way the column is sorted.
    expect(titles()).toEqual(["Atari 100k", "World Models", "Dreamer"]);

    fireEvent.click(year);
    expect(titles()).toEqual(["World Models", "Dreamer", "Atari 100k"]);
  });

  it("ranks every row before it cuts them to the limit", () => {
    render(
      <DataTable
        caption="Papers"
        columns={COLUMNS}
        rows={rows}
        rowKey={(row) => row.id}
        initialSort={{ column: "year", descending: true }}
        limit={1}
      />,
    );

    // The latest paper is the last row given; the limit applies to the sorted order.
    expect(titles()).toEqual(["Atari 100k"]);
  });

  it("is named by its caption and shows the empty state without rows", () => {
    render(
      <DataTable
        caption="Papers"
        columns={COLUMNS}
        rows={[]}
        rowKey={(row) => row.id}
        empty={<p>No papers yet</p>}
      />,
    );

    expect(screen.getByRole("table", { name: "Papers" })).toBeTruthy();
    expect(screen.getByText("No papers yet")).toBeTruthy();
  });
});

describe("helpers", () => {
  it("takes two letters from a name", () => {
    expect(initials("Demo Admin")).toBe("DA");
    expect(initials("alice")).toBe("AL");
    expect(initials("  ")).toBe("?");
  });

  it("keeps progress between 0 and 100", () => {
    render(<Progress value={1.7} label="Indexed" />);

    expect(screen.getByRole("progressbar", { name: "Indexed" }).getAttribute("aria-valuenow")).toBe(
      "100",
    );
  });
});
