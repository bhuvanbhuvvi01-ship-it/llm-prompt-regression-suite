import type { DiffOp } from './api';

export interface Segment {
  text: string;
  changed: boolean;
}

/** Splits a word diff into the left (before) and right (after) columns of a side-by-side view. */
export function splitSides(ops: DiffOp[]): { left: Segment[]; right: Segment[] } {
  const left: Segment[] = [];
  const right: Segment[] = [];
  for (const o of ops) {
    if (o.op !== 'insert') left.push({ text: o.text, changed: o.op === 'delete' });
    if (o.op !== 'delete') right.push({ text: o.text, changed: o.op === 'insert' });
  }
  return { left, right };
}

/** Pretty-prints JSON outputs so diffs line up structurally; leaves other text untouched. */
export function prettyOutput(text: string | null | undefined): string {
  if (!text) return '';
  const trimmed = text.trim();
  if (!(trimmed.startsWith('{') || trimmed.startsWith('['))) return text;
  try {
    return JSON.stringify(JSON.parse(trimmed), null, 2);
  } catch {
    return text;
  }
}

/** A stable color slot per model name across all charts. */
export function seriesIndex(models: string[], model: string): number {
  const i = models.indexOf(model);
  return i < 0 ? 0 : i;
}
