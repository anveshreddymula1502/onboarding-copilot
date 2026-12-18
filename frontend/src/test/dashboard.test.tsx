import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { OutcomeMeter, RankedBars, ThroughputChart } from "../components/Charts";

const points = [
  { start: "2026-12-18T09:00:00Z", ai_runs: 6, ai_failures: 1, escalations: 1 },
  { start: "2026-12-18T10:00:00Z", ai_runs: 0, ai_failures: 0, escalations: 0 },
  { start: "2026-12-18T11:00:00Z", ai_runs: 3, ai_failures: 0, escalations: 0 },
];

describe("ThroughputChart", () => {
  it("has a legend so series identity is not colour-alone", () => {
    render(<ThroughputChart points={points} bucket="hour" />);
    expect(screen.getByText("Succeeded")).toBeInTheDocument();
    expect(screen.getByText(/Failed \(invalid output/)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /AI agent runs over time/ })).toBeInTheDocument();
  });

  it("offers a table view with the same numbers (empty buckets omitted)", async () => {
    render(<ThroughputChart points={points} bucket="hour" />);
    await userEvent.click(screen.getByRole("button", { name: "View as table" }));
    const rows = screen.getAllByRole("row");
    expect(rows).toHaveLength(3); // header + 2 non-empty buckets
    expect(rows[1]).toHaveTextContent(/6\s*1\s*1/);
  });
});

describe("OutcomeMeter", () => {
  it("labels every outcome with its count", () => {
    render(<OutcomeMeter outcomes={{ succeeded: 8, invalid_output: 1, abstained: 2 }} />);
    expect(screen.getByRole("img")).toHaveAccessibleName("succeeded 8, abstained 2, invalid output 1");
    expect(screen.getByText("invalid output")).toBeInTheDocument();
  });
});

describe("RankedBars", () => {
  it("shows values next to bars and an empty state", () => {
    const { rerender } = render(<RankedBars items={[{ label: "std-pkce", value: 4 }]} unit="citations" />);
    expect(screen.getByText("std-pkce")).toBeInTheDocument();
    expect(screen.getByText("4")).toBeInTheDocument();
    rerender(<RankedBars items={[]} unit="citations" />);
    expect(screen.getByText("No data in this window.")).toBeInTheDocument();
  });
});
