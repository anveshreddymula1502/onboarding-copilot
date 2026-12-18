import type { State } from "../types";

// Where a workflow is in the pipeline, as a horizontal stepper.

const STAGES: { key: string; label: string; states: State[] }[] = [
  { key: "submitted", label: "Submitted", states: ["SUBMITTED"] },
  { key: "validation", label: "Validation", states: ["VALIDATING", "VALIDATION_FAILED"] },
  { key: "analysis", label: "AI analysis", states: ["ANALYZING", "NEEDS_REVIEW"] },
  { key: "verification", label: "Verification", states: ["VERIFYING"] },
  { key: "approval", label: "Approval", states: ["PENDING_APPROVAL", "REJECTED"] },
  { key: "final", label: "Final check", states: ["FINAL_CHECK"] },
  { key: "approved", label: "Approved", states: ["APPROVED"] },
];

const FAILED: State[] = ["VALIDATION_FAILED", "REJECTED", "ERROR", "CANCELLED"];
const ATTENTION: State[] = ["NEEDS_REVIEW", "PENDING_APPROVAL"];

export function Pipeline({ state, failedStage }: { state: State; failedStage: State | null }) {
  const effective = state === "ERROR" && failedStage ? failedStage : state;
  let current = STAGES.findIndex((s) => s.states.includes(effective));
  if (current < 0) current = 0; // CANCELLED: no stage to highlight beyond the start
  return (
    <ol className="pipeline" aria-label="Workflow progress">
      {STAGES.map((stage, i) => {
        let status = i < current ? "done" : i === current ? "current" : "todo";
        if (i === current && (FAILED.includes(state) || state === "ERROR")) status = "failed";
        else if (i === current && ATTENTION.includes(state)) status = "attention";
        else if (i === current && state === "APPROVED") status = "done";
        return (
          <li key={stage.key} className={`pipe pipe-${status}`} aria-current={i === current ? "step" : undefined}>
            <span className="pipe-marker">{status === "done" ? "✓" : status === "failed" ? "!" : i + 1}</span>
            <span className="pipe-label">{stage.label}</span>
          </li>
        );
      })}
    </ol>
  );
}
