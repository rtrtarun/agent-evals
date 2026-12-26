import { useState } from "react";
import type { Calibration } from "../api/client";
import { percent } from "../format";

/** Series slots in fixed order (validated palette; colour never carries meaning alone). */
const SLOTS = 8;
const W = 640;
const H = 220;
const M = { left: 44, right: 180, top: 12, bottom: 32 };
const TICKS = [0, 0.25, 0.5, 0.75, 1];

export const seriesName = (r: Calibration) => `${r.provider} ${r.model} · criteria ${r.criteria_version}`;

/**
 * PL14.R2: agreement with labels over time, one line per judge model and criteria version.
 * Values come from /judge/calibration; the table beside it is the same data as text.
 */
export function AgreementChart({ rows }: { rows: Calibration[] }) {
  const [active, setActive] = useState<number | null>(null);
  const names = [...new Set(rows.map(seriesName))].sort().slice(0, SLOTS);
  const points = [...new Map(rows.map((r) => [`${r.at} ${r.evaluation_id}`, r])).entries()]
    .sort(([a], [b]) => (a < b ? -1 : 1))
    .map(([key, r]) => ({ key, at: r.at, evaluation: r.evaluation_id }));
  const plotW = W - M.left - M.right;
  const plotH = H - M.top - M.bottom;
  const step = points.length > 1 ? plotW / (points.length - 1) : 0;
  const x = (i: number) => M.left + (points.length > 1 ? i * step : plotW / 2);
  const y = (v: number) => M.top + plotH * (1 - v);
  const value = (name: string, i: number) =>
    rows.find((r) => seriesName(r) === name && `${r.at} ${r.evaluation_id}` === points[i]?.key)?.agreement_rate ??
    null;
  const series = names.map((name, s) => {
    const dots = points.map((_, i) => ({ i, v: value(name, i) })).filter((d) => d.v !== null) as {
      i: number;
      v: number;
    }[];
    return { name, slot: s + 1, dots, last: dots[dots.length - 1] };
  });
  const day = (at: string) => new Date(at).toISOString().slice(0, 10);
  const hit = points.length > 1 ? step : plotW;
  const shown = active === null ? undefined : points[active];

  return (
    <figure className="chart">
      {series.length > 1 && (
        <ul className="legend" aria-label="Series">
          {series.map((s) => (
            <li key={s.name}>
              <span className="line-key" style={{ background: `var(--series-${s.slot})` }} aria-hidden="true" />
              {s.name}
            </li>
          ))}
        </ul>
      )}
      <div className="chart-plot">
        <svg viewBox={`0 0 ${W} ${H}`} role="group" aria-label="Judge agreement with labels over time">
          {TICKS.map((t) => (
            <g key={t}>
              <line x1={M.left} x2={W - M.right} y1={y(t)} y2={y(t)} className="grid" />
              <text x={M.left - 6} y={y(t)} className="tick" textAnchor="end" dominantBaseline="middle">
                {Math.round(t * 100)}%
              </text>
            </g>
          ))}
          {points.map((p, i) =>
            i === 0 || i === points.length - 1 ? (
              <text key={p.key} x={x(i)} y={H - 10} className="tick" textAnchor="middle">
                {day(p.at)}
              </text>
            ) : null,
          )}
          {active !== null && <line x1={x(active)} x2={x(active)} y1={M.top} y2={M.top + plotH} className="crosshair" />}
          {series.map((s) => (
            <g key={s.name}>
              {s.dots.length > 1 && (
                <polyline
                  points={s.dots.map((d) => `${x(d.i)},${y(d.v)}`).join(" ")}
                  className="series-line"
                  style={{ stroke: `var(--series-${s.slot})` }}
                />
              )}
              {s.dots.map((d) => (
                <circle
                  key={d.i}
                  cx={x(d.i)}
                  cy={y(d.v)}
                  r={4}
                  className="series-dot"
                  style={{ fill: `var(--series-${s.slot})` }}
                />
              ))}
              {series.length <= 4 && s.last && (
                <text x={x(s.last.i) + 10} y={y(s.last.v)} className="end-label" dominantBaseline="middle">
                  {percent(s.last.v)} {s.name}
                </text>
              )}
            </g>
          ))}
          {points.map((p, i) => (
            <rect
              key={p.key}
              x={x(i) - hit / 2}
              y={M.top}
              width={hit}
              height={plotH}
              className="hit"
              role="img"
              tabIndex={0}
              aria-label={`${day(p.at)}, evaluation ${p.evaluation}: ${series
                .map((s) => `${s.name} ${percent(value(s.name, i))}`)
                .join("; ")}`}
              onPointerEnter={() => setActive(i)}
              onPointerLeave={() => setActive(null)}
              onFocus={() => setActive(i)}
              onBlur={() => setActive(null)}
            />
          ))}
        </svg>
        {active !== null && shown && (
          <div className="chart-tooltip" style={{ left: `${(x(active) / W) * 100}%` }} role="status">
            <div className="muted">
              {day(shown.at)} · <code>{shown.evaluation}</code>
            </div>
            {series.map((s) => (
              <div key={s.name}>
                <span className="line-key" style={{ background: `var(--series-${s.slot})` }} aria-hidden="true" />
                <strong>{percent(value(s.name, active))}</strong> {s.name}
              </div>
            ))}
          </div>
        )}
      </div>
      {rows.length > 0 && names.length < new Set(rows.map(seriesName)).size && (
        <figcaption className="muted">Only the first {SLOTS} series are drawn; the table lists every one.</figcaption>
      )}
    </figure>
  );
}
