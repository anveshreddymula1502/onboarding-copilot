import { STATE_LABEL } from "../labels";
import type { State } from "../types";

export type Tone = "progress" | "attention" | "good" | "bad" | "neutral";

export const STATE_TONE: Record<State, Tone> = {
  SUBMITTED: "progress",
  VALIDATING: "progress",
  ANALYZING: "progress",
  VERIFYING: "progress",
  FINAL_CHECK: "progress",
  NEEDS_REVIEW: "attention",
  PENDING_APPROVAL: "attention",
  APPROVED: "good",
  VALIDATION_FAILED: "bad",
  REJECTED: "bad",
  ERROR: "bad",
  CANCELLED: "neutral",
};

export function StateBadge({ state }: { state: State }) {
  const tone = STATE_TONE[state];
  return (
    <span className={`badge badge-${tone}`} data-tone={tone}>
      <span className={`dot${tone === "progress" ? " pulse" : ""}`} />
      {STATE_LABEL[state]}
    </span>
  );
}
