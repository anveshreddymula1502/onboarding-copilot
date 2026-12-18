import { useMemo, useState } from "react";

// Chart colours are validated (dataviz validator): series blue + status critical red pass
// the CVD and contrast checks on this app's light (#ffffff) and dark (#111a2b) surfaces.
// Identity is never colour-alone: every chart has a legend or labels, and a table view.

export interface ThroughputPoint {
  start: string;
  ai_runs: number;
  ai_failures: number;
  escalations: number;
}

const W = 720;
const H = 200;
const PAD = { top: 12, right: 8, bottom: 26, left: 34 };

function niceMax(value: number): number {
  if (value <= 4) return 4;
  const magnitude = 10 ** Math.floor(Math.log10(value));
  const step = [1, 2, 2.5, 5, 10].find((s) => s * magnitude * 4 >= value) ?? 10;
  return step * magnitude * 4;
}

/** Path for a bar whose top corners are rounded (the data end); the base stays square. */
function topRoundedBar(x: number, y: number, w: number, h: number, r: number): string {
  const radius = Math.min(r, h, w / 2);
  return `M${x},${y + h} V${y + radius} Q${x},${y} ${x + radius},${y} H${x + w - radius} Q${x + w},${y} ${x + w},${y + radius} V${y + h} Z`;
}

export function ThroughputChart({ points, bucket }: { points: ThroughputPoint[]; bucket: "hour" | "day" }) {
  const [hover, setHover] = useState<number | null>(null);
  const [asTable, setAsTable] = useState(false);
  const label = (iso: string) =>
    bucket === "hour"
      ? new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
      : new Date(iso).toLocaleDateString([], { month: "short", day: "numeric" });

  const { max, ticks } = useMemo(() => {
    const top = niceMax(Math.max(0, ...points.map((p) => p.ai_runs)));
    return { max: top, ticks: [0, top / 2, top] };
  }, [points]);

  const innerW = W - PAD.left - PAD.right;
  const innerH = H - PAD.top - PAD.bottom;
  const slot = innerW / Math.max(points.length, 1);
  const barW = Math.max(2, Math.min(28, slot * 0.6));
  const y = (v: number) => PAD.top + innerH - (v / max) * innerH;
  const labelEvery = Math.ceil(points.length / 8);
  const hovered = hover !== null ? points[hover] : null;

  return (
    <div className="chart">
      <div className="chart-head">
        <div className="legend" aria-hidden={asTable}>
          <span className="legend-item">
            <span className="swatch swatch-series" /> Succeeded
          </span>
          <span className="legend-item">
            <span className="swatch swatch-critical" /> Failed (invalid output, timeout, unavailable)
          </span>
        </div>
        <button className="btn btn-ghost btn-small" onClick={() => setAsTable(!asTable)}>
          {asTable ? "View as chart" : "View as table"}
        </button>
      </div>

      {asTable ? (
        <div className="table-wrap chart-table">
          <table className="table">
            <thead>
              <tr>
                <th>{bucket === "hour" ? "Hour" : "Day"}</th>
                <th className="right">AI runs</th>
                <th className="right">Failed</th>
                <th className="right">Escalated to humans</th>
              </tr>
            </thead>
            <tbody>
              {points.filter((p) => p.ai_runs || p.escalations).map((p) => (
                <tr key={p.start}>
                  <td>{label(p.start)}</td>
                  <td className="right num">{p.ai_runs}</td>
                  <td className="right num">{p.ai_failures}</td>
                  <td className="right num">{p.escalations}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="chart-plot" onMouseLeave={() => setHover(null)}>
          <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="AI agent runs over time, split into succeeded and failed">
            {ticks.map((t) => (
              <g key={t}>
                <line x1={PAD.left} x2={W - PAD.right} y1={y(t)} y2={y(t)} className={t === 0 ? "axis-base" : "gridline"} />
                <text x={PAD.left - 6} y={y(t)} className="axis-label" textAnchor="end" dominantBaseline="middle">
                  {t}
                </text>
              </g>
            ))}
            {points.map((p, i) => {
              const cx = PAD.left + slot * i + slot / 2;
              const x = cx - barW / 2;
              const ok = p.ai_runs - p.ai_failures;
              const okH = (ok / max) * innerH;
              const failH = (p.ai_failures / max) * innerH;
              const gap = ok > 0 && p.ai_failures > 0 ? 2 : 0;
              return (
                <g key={p.start} className={hover === i ? "bar-group is-hover" : "bar-group"}>
                  {ok > 0 && (
                    <path
                      className="bar-series"
                      d={
                        p.ai_failures > 0
                          ? `M${x},${y(0)} V${y(0) - okH} H${x + barW} V${y(0)} Z`
                          : topRoundedBar(x, y(0) - okH, barW, okH, 4)
                      }
                    />
                  )}
                  {p.ai_failures > 0 && (
                    <path className="bar-critical" d={topRoundedBar(x, y(0) - okH - gap - failH, barW, failH, 4)} />
                  )}
                  {i % labelEvery === 0 && (
                    <text x={cx} y={H - 8} className="axis-label" textAnchor="middle">
                      {label(p.start)}
                    </text>
                  )}
                  <rect
                    x={PAD.left + slot * i}
                    y={PAD.top}
                    width={slot}
                    height={innerH}
                    className="hit"
                    onMouseEnter={() => setHover(i)}
                  />
                </g>
              );
            })}
          </svg>
          {hovered && hover !== null && (
            <div
              className="tooltip"
              style={{ left: `${((PAD.left + slot * hover + slot / 2) / W) * 100}%` }}
              role="status"
            >
              <strong>{label(hovered.start)}</strong>
              <span>
                <span className="swatch swatch-series" /> Succeeded <b>{hovered.ai_runs - hovered.ai_failures}</b>
              </span>
              <span>
                <span className="swatch swatch-critical" /> Failed <b>{hovered.ai_failures}</b>
              </span>
              <span className="muted">Escalated to humans {hovered.escalations}</span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// Outcome statuses use the fixed status palette, always paired with a text label.
const OUTCOME_TONE: Record<string, "good" | "warning" | "serious" | "critical"> = {
  succeeded: "good",
  passed: "good",
  verified: "good",
  abstained: "warning",
  blocked: "serious",
  findings: "serious",
  invalid_output: "critical",
  timed_out: "critical",
  unavailable: "critical",
  incomplete: "critical",
};
const TONE_ORDER = ["good", "warning", "serious", "critical"];

export function OutcomeMeter({ outcomes }: { outcomes: Record<string, number> }) {
  const entries = Object.entries(outcomes).sort(
    (a, b) => TONE_ORDER.indexOf(OUTCOME_TONE[a[0]] ?? "serious") - TONE_ORDER.indexOf(OUTCOME_TONE[b[0]] ?? "serious"),
  );
  const total = entries.reduce((sum, [, n]) => sum + n, 0);
  if (!total) return <div className="meter meter-empty" aria-label="No runs" />;
  return (
    <div>
      <div className="meter" role="img" aria-label={entries.map(([k, n]) => `${k.replace(/_/g, " ")} ${n}`).join(", ")}>
        {entries.map(([status, n]) => (
          <span
            key={status}
            className={`meter-seg tone-${OUTCOME_TONE[status] ?? "serious"}`}
            style={{ flexGrow: n }}
            title={`${status.replace(/_/g, " ")}: ${n}`}
          />
        ))}
      </div>
      <ul className="meter-legend">
        {entries.map(([status, n]) => (
          <li key={status}>
            <span className={`swatch tone-${OUTCOME_TONE[status] ?? "serious"}`} />
            {status.replace(/_/g, " ")} <b>{n}</b>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Horizontal bars for a ranked list (single series: no legend needed, values labelled). */
export function RankedBars({ items, unit }: { items: { label: string; value: number }[]; unit: string }) {
  const max = Math.max(1, ...items.map((i) => i.value));
  if (!items.length) return <p className="muted small">No data in this window.</p>;
  return (
    <ul className="ranked">
      {items.map((item) => (
        <li key={item.label}>
          <span className="ranked-label mono">{item.label}</span>
          <span className="ranked-track">
            <span className="ranked-bar" style={{ width: `${(item.value / max) * 100}%` }} />
          </span>
          <span className="ranked-value">
            {item.value} <span className="muted">{unit}</span>
          </span>
        </li>
      ))}
    </ul>
  );
}
