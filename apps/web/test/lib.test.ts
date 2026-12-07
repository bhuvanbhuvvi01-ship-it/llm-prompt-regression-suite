import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api, UNAUTHORIZED_EVENT } from '@/lib/api';
import { prettyOutput, seriesIndex, splitSides } from '@/lib/diff';
import { deltaLabel, formatMs, percent, shortId, timeAgo, usd } from '@/lib/format';
import { describeAssertion, parseJsonField } from '@/lib/suite';

describe('format', () => {
  it('formats percentages, durations and money', () => {
    expect(percent(0.9231)).toBe('92.3%');
    expect(percent(1, 0)).toBe('100%');
    expect(percent(null)).toBe('—');
    expect(formatMs(153.4)).toBe('153 ms');
    expect(formatMs(2500)).toBe('2.50 s');
    expect(formatMs(null)).toBe('—');
    expect(usd(0)).toBe('$0');
    expect(usd(0.000192)).toBe('$0.000192');
    expect(usd(0.0412)).toBe('$0.0412');
    expect(usd(12.5)).toBe('$12.50');
    expect(usd(-0.002)).toBe('-$0.002000');
  });

  it('labels deltas with the right tone for the metric direction', () => {
    expect(deltaLabel(-0.154, 'pp', true)).toEqual({ text: '−15.4 pp', tone: 'err' });
    expect(deltaLabel(0.05, 'pp', true)).toEqual({ text: '+5.0 pp', tone: 'ok' });
    expect(deltaLabel(124.7, 'pct', false)).toEqual({ text: '+124.7%', tone: 'err' });
    expect(deltaLabel(-22.5, 'pct', false)).toEqual({ text: '−22.5%', tone: 'ok' });
    expect(deltaLabel(-0.031, 'score', true)).toEqual({ text: '−0.031', tone: 'err' });
    expect(deltaLabel(0, 'pct', false)).toEqual({ text: '±0%', tone: 'neutral' });
    expect(deltaLabel(null, 'pct', false)).toBeNull();
  });

  it('formats relative times and ids', () => {
    const now = Date.parse('2026-12-07T12:00:00Z');
    expect(timeAgo('2026-12-07T11:58:00Z', now)).toBe('2m ago');
    expect(timeAgo('2026-12-05T12:00:00Z', now)).toBe('2d ago');
    expect(timeAgo('2026-12-07T13:00:00Z', now)).toBe('in 1h');
    expect(timeAgo('2026-12-07T12:00:00Z', now)).toBe('just now');
    expect(timeAgo(null)).toBe('—');
    expect(shortId('run_c17b38d764d08a7b')).toBe('run_c17b38');
  });
});

describe('diff helpers', () => {
  it('splits word-diff ops into left and right columns', () => {
    const { left, right } = splitSides([
      { op: 'equal', text: '{"label": "' },
      { op: 'delete', text: 'billing' },
      { op: 'insert', text: 'other' },
      { op: 'equal', text: '"}' },
    ]);
    expect(left.map((s) => s.text).join('')).toBe('{"label": "billing"}');
    expect(right.map((s) => s.text).join('')).toBe('{"label": "other"}');
    expect(left.filter((s) => s.changed).map((s) => s.text)).toEqual(['billing']);
    expect(right.filter((s) => s.changed).map((s) => s.text)).toEqual(['other']);
  });

  it('pretty-prints JSON outputs only', () => {
    expect(prettyOutput('{"a":1}')).toBe('{\n  "a": 1\n}');
    expect(prettyOutput('```json\n{}\n```')).toBe('```json\n{}\n```');
    expect(prettyOutput('{broken')).toBe('{broken');
    expect(prettyOutput(null)).toBe('');
    expect(seriesIndex(['a', 'b'], 'b')).toBe(1);
    expect(seriesIndex(['a'], 'z')).toBe(0);
  });
});

describe('suite helpers', () => {
  it('describes assertions', () => {
    expect(describeAssertion({ type: 'exact', path: 'label', value: 'billing' })).toBe('exact @label = "billing"');
    expect(describeAssertion({ type: 'contains', value: ['Priya', 'T-1042'] })).toBe('contains "Priya", "T-1042"');
    expect(describeAssertion({ type: 'latency_ms', max: 450 })).toBe('latency ≤ 450 ms');
    expect(describeAssertion({ type: 'length', unit: 'words', min: 8, max: 40 })).toBe('8 ≤ words ≤ 40');
    expect(describeAssertion({ type: 'json_schema', schema: {} })).toBe('JSON schema');
    expect(describeAssertion({ type: 'llm_judge', threshold: 0.99 })).toBe('judge ≥ 0.99');
    expect(describeAssertion({ type: 'regex', pattern: '^Hi', name: 'greets' })).toBe('greets');
  });

  it('validates JSON editor fields', () => {
    expect(parseJsonField('{"a": 1}', 'object')).toEqual({ ok: true, value: { a: 1 } });
    expect(parseJsonField('[1]', 'object')).toEqual({ ok: false, error: 'expected a JSON object' });
    expect(parseJsonField('{}', 'array')).toEqual({ ok: false, error: 'expected a JSON array' });
    expect(parseJsonField('{nope', 'array').ok).toBe(false);
  });
});

describe('api client', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('sends JSON to the same-origin proxy and returns data', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    await expect(api('/suites/x/runs', { method: 'POST', json: { models: ['m'] } })).resolves.toEqual({ ok: true });
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe('/api/suites/x/runs');
    expect(init.body).toBe('{"models":["m"]}');
    expect((init.headers as Record<string, string>)['content-type']).toBe('application/json');
    expect(init.credentials).toBe('same-origin');
  });

  it('turns structured errors into ApiError with the first detail', async () => {
    const body = { error: { code: 'VALIDATION_ERROR', message: 'Request validation failed', details: [{ path: 'models', message: "Unknown model target 'x'" }] } };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify(body), { status: 400 })));
    const err = (await api('/x').catch((e: unknown) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(400);
    expect(err.code).toBe('VALIDATION_ERROR');
    expect(err.message).toBe("models: Unknown model target 'x'");
  });

  it('signals expired sessions and handles 204', async () => {
    const listener = vi.fn();
    const target = new EventTarget();
    vi.stubGlobal('window', target);
    target.addEventListener(UNAUTHORIZED_EVENT, listener);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ error: { code: 'UNAUTHORIZED', message: 'no' } }), { status: 401 })));
    await expect(api('/runs')).rejects.toBeInstanceOf(ApiError);
    expect(listener).toHaveBeenCalledTimes(1);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(null, { status: 204 })));
    await expect(api('/tokens/1', { method: 'DELETE' })).resolves.toBeUndefined();
  });
});
