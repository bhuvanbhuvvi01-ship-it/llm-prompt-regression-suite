'use client';

import { useState } from 'react';

export const SERIES_COLORS = ['var(--c1)', 'var(--c2)', 'var(--c3)', 'var(--c4)', 'var(--c5)'];

export interface Series {
  name: string;
  color: string;
  values: (number | null)[];
}

export interface XPoint {
  label: string;
  sub?: string;
  /** Marks the point (e.g. a failed gate) with a ring on every series. */
  flagged?: boolean;
  emphasis?: boolean;
}

/**
 * Multi-series line chart in plain SVG: one y-axis, 2px lines, point markers, crosshair + tooltip
 * on hover, legend above. Missing values are skipped.
 */
export function LineChart({
  series,
  points,
  format,
  formatAxis,
  min = 0,
  max,
  height = 240,
  width = 1000,
  ariaLabel,
  onSelect,
}: {
  /** viewBox width: use a smaller value for narrow charts so labels stay legible. */
  width?: number;
  series: Series[];
  points: XPoint[];
  format: (v: number) => string;
  /** Shorter tick labels for the y-axis (defaults to `format`). */
  formatAxis?: (v: number) => string;
  min?: number;
  max?: number;
  height?: number;
  ariaLabel: string;
  onSelect?: (index: number) => void;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const pad = { top: 14, right: 18, bottom: 26, left: 72 };
  const innerW = width - pad.left - pad.right;
  const innerH = height - pad.top - pad.bottom;
  const values = series.flatMap((s) => s.values.filter((v): v is number => v !== null));
  const top = max ?? niceMax(Math.max(min + 1e-9, ...values));
  const ticks = Array.from({ length: 5 }, (_, i) => min + ((top - min) * i) / 4);
  const n = points.length;
  const x = (i: number) => pad.left + (n <= 1 ? innerW / 2 : (i / (n - 1)) * innerW);
  const y = (v: number) => pad.top + innerH - ((v - min) / (top - min || 1)) * innerH;

  if (n === 0) return <p className="py-12 text-center text-sm text-muted">No completed runs yet.</p>;

  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted" aria-label="Legend">
        {series.map((s) => (
          <span key={s.name} className="flex items-center gap-1.5">
            <span className="h-0.5 w-3 rounded-full" style={{ background: s.color }} />
            <span className="font-mono">{s.name}</span>
            {hover !== null && s.values[hover] !== null && s.values[hover] !== undefined && (
              <span className="font-medium tabular-nums text-fg">{format(s.values[hover] as number)}</span>
            )}
          </span>
        ))}
        {hover !== null && (
          <span className="ml-auto truncate tabular-nums">
            {points[hover].label}
            {points[hover].sub ? ` · ${points[hover].sub}` : ''}
          </span>
        )}
      </div>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="h-auto w-full touch-none select-none"
        role="img"
        aria-label={ariaLabel}
        onMouseLeave={() => setHover(null)}
        onClick={() => hover !== null && onSelect?.(hover)}
        style={{ cursor: onSelect ? 'pointer' : undefined }}
        onMouseMove={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          const px = ((e.clientX - rect.left) / rect.width) * width;
          const i = n <= 1 ? 0 : Math.round(((px - pad.left) / innerW) * (n - 1));
          setHover(Math.max(0, Math.min(n - 1, i)));
        }}
      >
        {ticks.map((t) => (
          <g key={t}>
            <line x1={pad.left} x2={width - pad.right} y1={y(t)} y2={y(t)} stroke="var(--border)" strokeDasharray={t === min ? undefined : '3 3'} />
            <text x={pad.left - 8} y={y(t) + 4} textAnchor="end" fontSize="12" fill="var(--muted)">
              {(formatAxis ?? format)(t)}
            </text>
          </g>
        ))}
        {points.map((p, i) =>
          i % Math.max(1, Math.ceil(n / Math.max(2, Math.floor(width / 125)))) === 0 ? (
            <text key={i} x={x(i)} y={height - 6} textAnchor="middle" fontSize="12" fill="var(--muted)">
              {p.label}
            </text>
          ) : null,
        )}
        {hover !== null && <line x1={x(hover)} x2={x(hover)} y1={pad.top} y2={pad.top + innerH} stroke="var(--muted)" strokeOpacity={0.4} />}
        {series.map((s) => {
          // Missing values (runs of other series) are skipped, so each series stays one connected line.
          const d = s.values
            .map((v, i) => (v === null ? null : `${x(i).toFixed(1)},${y(v).toFixed(1)}`))
            .filter((p): p is string => p !== null)
            .map((p, i) => `${i === 0 ? 'M' : 'L'}${p}`)
            .join(' ');
          return (
            <g key={s.name}>
              <path d={d} fill="none" stroke={s.color} strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
              {s.values.map((v, i) =>
                v === null ? null : (
                  <circle
                    key={i}
                    cx={x(i)}
                    cy={y(v)}
                    r={hover === i ? 5 : points[i].flagged ? 4.5 : 3}
                    fill={points[i].flagged ? 'var(--surface)' : s.color}
                    stroke={points[i].flagged ? 'var(--err)' : 'var(--surface)'}
                    strokeWidth={points[i].flagged ? 2.5 : 1.5}
                  />
                ),
              )}
            </g>
          );
        })}
      </svg>
    </div>
  );
}

function niceMax(v: number): number {
  const exp = Math.pow(10, Math.floor(Math.log10(v)));
  const f = v / exp;
  const nice = f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10;
  return nice * exp;
}

/** Horizontal bars, one row per item, value label on the right. */
export function BarRows({ rows, format, ariaLabel }: { rows: { label: string; value: number; color: string; sub?: string }[]; format: (v: number) => string; ariaLabel: string }) {
  const max = Math.max(1e-12, ...rows.map((r) => r.value));
  if (rows.length === 0) return <p className="py-8 text-center text-sm text-muted">No data yet.</p>;
  return (
    <div className="space-y-2.5" role="img" aria-label={ariaLabel}>
      {rows.map((r) => (
        <div key={r.label} className="grid grid-cols-[minmax(0,10rem)_1fr_7.5rem] items-center gap-3 text-sm">
          <span className="truncate font-mono text-xs" title={r.label}>
            {r.label}
          </span>
          <div className="h-2.5 rounded-full bg-surface-2">
            <div className="h-full rounded-full" style={{ width: `${Math.max(2, (r.value / max) * 100)}%`, background: r.color }} />
          </div>
          <span className="text-right text-xs tabular-nums">
            {format(r.value)}
            {r.sub && <span className="block text-[11px] text-muted">{r.sub}</span>}
          </span>
        </div>
      ))}
    </div>
  );
}

/** Stacked pass / fail / error proportion bar. */
export function PassBar({ passed, failed, errors }: { passed: number; failed: number; errors: number }) {
  const total = passed + failed + errors || 1;
  return (
    <div className="flex h-1.5 w-full overflow-hidden rounded-full bg-surface-2" title={`${passed} passed · ${failed} failed · ${errors} errors`}>
      <div className="bg-ok" style={{ width: `${(passed / total) * 100}%` }} />
      <div className="bg-err" style={{ width: `${(failed / total) * 100}%` }} />
      <div className="bg-warn" style={{ width: `${(errors / total) * 100}%` }} />
    </div>
  );
}
