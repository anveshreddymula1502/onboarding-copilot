import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ApprovalPanel } from "../components/ApprovalPanel";
import { StateBadge } from "../components/StateBadge";
import type { ApprovalSummary } from "../types";

describe("StateBadge", () => {
  it.each([
    ["PENDING_APPROVAL", "Pending approval", "attention"],
    ["APPROVED", "Approved", "good"],
    ["ERROR", "Error", "bad"],
    ["ANALYZING", "Analyzing", "progress"],
  ] as const)("renders %s", (state, label, tone) => {
    render(<StateBadge state={state} />);
    expect(screen.getByText(label).closest(".badge")).toHaveAttribute("data-tone", tone);
  });
});

const summary: ApprovalSummary = {
  revision: 1,
  state: "PENDING_APPROVAL",
  required: [
    { team: "iam-engineering", source_rules: ["APR-001"] },
    { team: "iam-security", source_rules: ["APR-002"] },
  ],
  decisions: [
    {
      team: "iam-engineering",
      decision: "approve",
      reason: null,
      actor_sub: "dev:rita",
      decided_at: "2026-12-18T10:00:00Z",
    },
  ],
  pending_teams: ["iam-security"],
  teams_you_can_decide: ["iam-security"],
};

describe("ApprovalPanel", () => {
  it("shows each required team with its decision status", () => {
    render(<ApprovalPanel summary={{ ...summary, teams_you_can_decide: [] }} onDecide={vi.fn()} />);
    expect(screen.getByText("Approved by dev:rita")).toBeInTheDocument();
    expect(screen.getByText("Pending")).toBeInTheDocument();
    expect(screen.getByText("APR-002")).toBeInTheDocument();
  });

  it("only offers decisions for teams the viewer can decide", () => {
    render(<ApprovalPanel summary={{ ...summary, teams_you_can_decide: [] }} onDecide={vi.fn()} />);
    expect(screen.queryByRole("button", { name: /approve/i })).not.toBeInTheDocument();
  });

  it("approves for the viewer's team", async () => {
    const onDecide = vi.fn().mockResolvedValue(undefined);
    render(<ApprovalPanel summary={summary} onDecide={onDecide} />);
    await userEvent.click(screen.getByRole("button", { name: "Approve as iam-security" }));
    expect(onDecide).toHaveBeenCalledWith("iam-security", "approve", null);
  });

  it("requires a reason to reject", async () => {
    const onDecide = vi.fn().mockResolvedValue(undefined);
    render(<ApprovalPanel summary={summary} onDecide={onDecide} />);

    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(onDecide).not.toHaveBeenCalled();
    expect(screen.getByText("A reason is required to reject.")).toBeInTheDocument();

    await userEvent.type(screen.getByPlaceholderText(/reason/i), "Needs MFA tree");
    await userEvent.click(screen.getByRole("button", { name: "Reject" }));
    expect(onDecide).toHaveBeenCalledWith("iam-security", "reject", "Needs MFA tree");
  });

  it("shows server errors", async () => {
    const onDecide = vi.fn().mockRejectedValue(new Error("Workflow has changed since it was read"));
    render(<ApprovalPanel summary={summary} onDecide={onDecide} />);
    await userEvent.click(screen.getByRole("button", { name: "Approve as iam-security" }));
    expect(await screen.findByText("Workflow has changed since it was read")).toBeInTheDocument();
  });
});
