import type { Assertion } from './api';

/** Short human label for an assertion spec (mirrors the server's naming). */
export function describeAssertion(a: Assertion): string {
  if (typeof a.name === 'string' && a.name) return a.name;
  const at = typeof a.path === 'string' && a.path ? ` @${a.path}` : '';
  const v = (x: unknown) => (Array.isArray(x) ? x.map((s) => `"${s}"`).join(', ') : `"${String(x)}"`);
  switch (a.type) {
    case 'exact':
      return `exact${at} = ${v(a.value)}`;
    case 'contains':
      return `contains${at} ${v(a.value)}`;
    case 'not_contains':
      return `not contains${at} ${v(a.value)}`;
    case 'regex':
      return `regex${at} /${String(a.pattern)}/${String(a.flags ?? '')}`;
    case 'json_valid':
      return 'valid JSON';
    case 'json_schema':
      return 'JSON schema';
    case 'latency_ms':
      return `latency ≤ ${String(a.max)} ms`;
    case 'token_count':
      return `${String(a.scope ?? 'total')} tokens ≤ ${String(a.max)}`;
    case 'cost_usd':
      return `cost ≤ $${String(a.max)}`;
    case 'length': {
      const unit = String(a.unit ?? 'chars');
      const lo = a.min !== undefined && a.min !== null ? `${String(a.min)} ≤ ` : '';
      const hi = a.max !== undefined && a.max !== null ? ` ≤ ${String(a.max)}` : '';
      return `${lo}${unit}${hi}`;
    }
    case 'semantic_similarity':
      return `similarity ≥ ${String(a.threshold ?? 0.75)}`;
    case 'llm_judge':
      return `judge ≥ ${String(a.threshold ?? 0.7)}`;
    default:
      return a.type;
  }
}

export type Parsed<T> = { ok: true; value: T } | { ok: false; error: string };

/** Parses a JSON textarea and checks its top-level shape. */
export function parseJsonField(text: string, shape: 'object' | 'array'): Parsed<unknown> {
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : 'invalid JSON' };
  }
  const isArray = Array.isArray(value);
  if (shape === 'array' && !isArray) return { ok: false, error: 'expected a JSON array' };
  if (shape === 'object' && (isArray || value === null || typeof value !== 'object')) return { ok: false, error: 'expected a JSON object' };
  return { ok: true, value };
}
