export function timeAgo(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return '—';
  const diff = now - new Date(iso).getTime();
  const abs = Math.abs(diff);
  const units: [number, string][] = [
    [86_400_000, 'd'],
    [3_600_000, 'h'],
    [60_000, 'm'],
    [1000, 's'],
  ];
  for (const [ms, label] of units) {
    if (abs >= ms) {
      const n = Math.floor(abs / ms);
      return diff < 0 ? `in ${n}${label}` : `${n}${label} ago`;
    }
  }
  return 'just now';
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  return new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(iso));
}

export function formatNumber(n: number | null | undefined): string {
  if (n === null || n === undefined) return '—';
  return new Intl.NumberFormat('en-US').format(n);
}

export function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return '—';
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(ms < 10_000 ? 2 : 1)} s`;
}

export function percent(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || Number.isNaN(v)) return '—';
  return `${(v * 100).toFixed(digits)}%`;
}

/** USD with enough precision for sub-cent per-call costs. */
export function usd(v: number | null | undefined): string {
  if (v === null || v === undefined) return '—';
  if (v === 0) return '$0';
  const abs = Math.abs(v);
  const digits = abs >= 1 ? 2 : abs >= 0.01 ? 4 : 6;
  return `${v < 0 ? '-' : ''}$${abs.toFixed(digits)}`;
}

export type Tone = 'ok' | 'err' | 'neutral';

/**
 * Signed delta label and whether it is good or bad. `higherIsBetter` decides the tone:
 * pass rate up is good, latency/cost up is bad.
 */
export function deltaLabel(
  delta: number | null | undefined,
  kind: 'pp' | 'pct' | 'score',
  higherIsBetter: boolean,
): { text: string; tone: Tone } | null {
  if (delta === null || delta === undefined || Number.isNaN(delta)) return null;
  const epsilon = kind === 'score' ? 0.0005 : 0.05;
  const value = kind === 'pp' ? delta * 100 : delta;
  if (Math.abs(value) < epsilon) return { text: kind === 'score' ? '±0' : kind === 'pp' ? '±0 pp' : '±0%', tone: 'neutral' };
  const sign = value > 0 ? '+' : '−';
  const abs = Math.abs(value);
  const text = kind === 'pp' ? `${sign}${abs.toFixed(1)} pp` : kind === 'pct' ? `${sign}${abs.toFixed(1)}%` : `${sign}${abs.toFixed(3)}`;
  const good = value > 0 === higherIsBetter;
  return { text, tone: good ? 'ok' : 'err' };
}

export function shortId(id: string): string {
  const [prefix, rest] = id.split('_');
  return rest ? `${prefix}_${rest.slice(0, 6)}` : id.slice(0, 10);
}
