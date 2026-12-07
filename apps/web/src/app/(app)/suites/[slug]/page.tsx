'use client';

import { Pencil, Pin, Play, Plus, Trash2 } from 'lucide-react';
import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';
import { useState } from 'react';
import { toast } from 'sonner';
import { useAuth } from '@/components/auth';
import { LineChart, SERIES_COLORS } from '@/components/charts';
import { RunTable } from '@/components/run-table';
import { Badge, Button, Card, CardHeader, Dialog, EmptyState, ErrorState, Field, Input, PageHeader, Select, Skeleton, Textarea, td, th } from '@/components/ui';
import { ApiError, api, type GateConfig, type ModelTarget, type Paged, type Run, type Suite, type TestCase, type TrendPoint } from '@/lib/api';
import { formatMs, percent, usd } from '@/lib/format';
import { describeAssertion, parseJsonField } from '@/lib/suite';
import { useApi } from '@/lib/hooks';

const GATE_FIELDS: { key: keyof GateConfig; label: string; hint: string; kind: 'rate' | 'int' | 'pct' | 'score' }[] = [
  { key: 'min_pass_rate', label: 'Minimum pass rate', hint: 'Share of cases that must pass (0–1)', kind: 'rate' },
  { key: 'max_error_rate', label: 'Maximum error rate', hint: 'Share of calls that may error (0–1)', kind: 'rate' },
  { key: 'max_new_failures', label: 'Newly failing cases', hint: 'Allowed cases that passed in the baseline', kind: 'int' },
  { key: 'max_score_drop', label: 'Average score drop', hint: 'Allowed drop vs baseline (0–1)', kind: 'score' },
  { key: 'max_latency_p95_increase_pct', label: 'p95 latency increase', hint: 'Allowed % increase vs baseline', kind: 'pct' },
  { key: 'max_cost_increase_pct', label: 'Cost increase', hint: 'Allowed % increase vs baseline', kind: 'pct' },
];

function gateValue(v: number | boolean | null, kind: string): string {
  if (v === null || typeof v === 'boolean') return 'off';
  if (kind === 'rate') return percent(v, 0);
  if (kind === 'pct') return `+${v}%`;
  return String(v);
}

export default function SuitePage() {
  const { slug } = useParams<{ slug: string }>();
  const router = useRouter();
  const { can } = useAuth();
  const suite = useApi<{ suite: Suite }>(`/suites/${slug}`);
  const trend = useApi<{ data: TrendPoint[] }>(`/suites/${slug}/trend`);
  const runs = useApi<Paged<Run>>(`/runs?suite=${slug}&pageSize=8`, { pollMs: 5000 });
  const [runOpen, setRunOpen] = useState(false);
  const [gateOpen, setGateOpen] = useState(false);
  const [caseEdit, setCaseEdit] = useState<TestCase | 'new' | null>(null);

  if (suite.error && !suite.data) return <ErrorState message={suite.error.message} onRetry={suite.reload} />;
  const s = suite.data?.suite;
  const points = trend.data?.data ?? [];
  const models = [...new Set(points.flatMap((p) => p.models.map((m) => m.model)))];
  const xPoints = points.map((p) => ({
    label: new Date(p.createdAt).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }),
    sub: `${p.label || p.runId}${p.isBaseline ? ' · baseline' : ''}`,
    flagged: p.gatePassed === false,
  }));
  const seriesFor = (pick: (m: TrendPoint['models'][number]) => number | null) =>
    models.map((name, i) => ({
      name,
      color: SERIES_COLORS[i % SERIES_COLORS.length],
      values: points.map((p) => {
        const m = p.models.find((x) => x.model === name);
        return m ? pick(m) : null;
      }),
    }));

  return (
    <>
      <PageHeader
        title={s?.name ?? 'Suite'}
        description={s?.description}
        action={
          can('EDITOR') && s ? (
            <Button variant="primary" onClick={() => setRunOpen(true)}>
              <Play className="size-4" /> Run suite
            </Button>
          ) : undefined
        }
      />
      {!s ? (
        <Skeleton className="h-64 rounded-xl" />
      ) : (
        <>
          <div className="grid gap-4 lg:grid-cols-3">
            <Card className="p-5">
              <p className="text-xs font-medium uppercase tracking-wide text-muted">Configuration</p>
              <dl className="mt-3 space-y-2 text-sm">
                <div className="flex justify-between gap-3">
                  <dt className="text-muted">Prompt</dt>
                  <dd className="text-right">
                    <Link href={`/prompts/${s.prompt.slug}`} className="hover:text-accent">
                      {s.prompt.name}
                    </Link>{' '}
                    <span className="font-mono text-xs text-muted">{s.promptVersion ? `v${s.promptVersion}` : `latest (v${s.prompt.latestVersion})`}</span>
                  </dd>
                </div>
                <div className="flex justify-between gap-3">
                  <dt className="text-muted">Default models</dt>
                  <dd className="text-right font-mono text-xs">{s.defaultModels.join(', ') || '—'}</dd>
                </div>
                <div className="flex justify-between gap-3">
                  <dt className="text-muted">Concurrency · timeout · retries</dt>
                  <dd className="tabular-nums">
                    {s.concurrency} · {formatMs(s.timeoutMs)} · {s.maxRetries}
                  </dd>
                </div>
                <div className="flex justify-between gap-3">
                  <dt className="text-muted">Baseline</dt>
                  <dd>
                    {s.baseline ? (
                      <Link href={`/runs/${s.baseline.id}`} className="inline-flex items-center gap-1 text-accent hover:underline">
                        <Pin className="size-3" /> {s.baseline.label || s.baseline.id}
                      </Link>
                    ) : (
                      <span className="text-muted">not pinned</span>
                    )}
                  </dd>
                </div>
              </dl>
              {s.defaultAssertions.length > 0 && (
                <div className="mt-4 border-t border-border pt-3">
                  <p className="mb-1.5 text-xs text-muted">Applied to every case</p>
                  <div className="flex flex-wrap gap-1">
                    {s.defaultAssertions.map((a, i) => (
                      <Badge key={i}>{describeAssertion(a)}</Badge>
                    ))}
                  </div>
                </div>
              )}
            </Card>
            <Card className="p-5 lg:col-span-2">
              <div className="flex items-center justify-between">
                <p className="text-xs font-medium uppercase tracking-wide text-muted">CI gate</p>
                {can('EDITOR') && (
                  <Button size="sm" variant="ghost" onClick={() => setGateOpen(true)}>
                    <Pencil className="size-3.5" /> Edit
                  </Button>
                )}
              </div>
              <div className="mt-3 grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-3">
                {GATE_FIELDS.map((f) => (
                  <div key={f.key}>
                    <p className="text-xs text-muted">{f.label}</p>
                    <p className="text-sm font-medium tabular-nums">{gateValue(s.gate[f.key], f.kind)}</p>
                  </div>
                ))}
              </div>
              <pre className="mt-4 overflow-x-auto rounded-lg bg-surface-2 px-3 py-2 font-mono text-xs">promptsuite run --suite {s.slug} --gate --junit junit.xml</pre>
            </Card>
          </div>

          <div className="mt-6 grid gap-6 lg:grid-cols-3">
            {[
              { title: 'Pass rate', pick: (m: TrendPoint['models'][number]) => m.passRate, format: (v: number) => percent(v, 0), max: 1 },
              { title: 'p95 latency', pick: (m: TrendPoint['models'][number]) => m.latencyP95Ms, format: formatMs, max: undefined },
              { title: 'Cost per run', pick: (m: TrendPoint['models'][number]) => m.costUsd, format: usd, axis: (v: number) => (v === 0 ? '$0' : `$${Number(v.toPrecision(2))}`), max: undefined },
            ].map((c) => (
              <Card key={c.title}>
                <CardHeader title={c.title} description="Per model, completed runs" />
                <div className="px-4 py-3">
                  {trend.loading ? (
                    <Skeleton className="h-40" />
                  ) : (
                    <LineChart
                      ariaLabel={`${c.title} per run`}
                      series={seriesFor(c.pick)}
                      points={xPoints}
                      format={c.format}
                      formatAxis={'axis' in c ? c.axis : undefined}
                      max={c.max}
                      width={440}
                      height={240}
                      onSelect={(i) => router.push(`/runs/${points[i].runId}`)}
                    />
                  )}
                </div>
              </Card>
            ))}
          </div>

          <Card className="mt-6">
            <CardHeader
              title={`Test cases (${s.cases?.length ?? 0})`}
              description="Inputs and the expectations each model output must meet."
              action={
                can('EDITOR') ? (
                  <Button size="sm" onClick={() => setCaseEdit('new')}>
                    <Plus className="size-3.5" /> Add case
                  </Button>
                ) : undefined
              }
            />
            {s.cases && s.cases.length === 0 ? (
              <EmptyState icon={<Plus className="size-5" />} title="No cases" description="Add a case with variables and assertions." />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[720px]">
                  <thead className="border-b border-border">
                    <tr>
                      <th className={th}>Case</th>
                      <th className={th}>Variables</th>
                      <th className={th}>Assertions</th>
                      <th className={th} />
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {s.cases?.map((c) => (
                      <tr key={c.id} className={c.enabled ? '' : 'opacity-50'}>
                        <td className={`${td} max-w-[240px]`}>
                          <p className="font-medium">{c.name}</p>
                          <p className="font-mono text-xs text-muted">
                            {c.key}
                            {!c.enabled && ' · disabled'}
                          </p>
                        </td>
                        <td className={`${td} max-w-[320px]`}>
                          {Object.entries(c.variables).map(([k, v]) => (
                            <p key={k} className="truncate text-xs" title={String(v)}>
                              <span className="font-mono text-muted">{k}:</span> {typeof v === 'string' ? v : JSON.stringify(v)}
                            </p>
                          ))}
                        </td>
                        <td className={td}>
                          <div className="flex flex-wrap gap-1">
                            {c.assertions.map((a, i) => (
                              <Badge key={i}>{describeAssertion(a)}</Badge>
                            ))}
                          </div>
                        </td>
                        <td className={`${td} text-right`}>
                          {can('EDITOR') && (
                            <Button size="sm" variant="ghost" aria-label={`Edit ${c.name}`} onClick={() => setCaseEdit(c)}>
                              <Pencil className="size-3.5" />
                            </Button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          <Card className="mt-6">
            <CardHeader title="Runs" description="Latest runs of this suite" />
            {runs.loading || !runs.data ? (
              <div className="p-5">
                <Skeleton className="h-32" />
              </div>
            ) : runs.data.data.length === 0 ? (
              <EmptyState icon={<Play className="size-5" />} title="No runs yet" description="Start a run to evaluate this suite." />
            ) : (
              <RunTable runs={runs.data.data} showSuite={false} />
            )}
          </Card>

          <RunDialog open={runOpen} onClose={() => setRunOpen(false)} suite={s} onStarted={(id) => router.push(`/runs/${id}`)} />
          <GateDialog open={gateOpen} onClose={() => setGateOpen(false)} suite={s} onSaved={() => void suite.reload()} />
          {caseEdit && <CaseDialog suite={s} testCase={caseEdit === 'new' ? null : caseEdit} onClose={() => setCaseEdit(null)} onSaved={() => void suite.reload()} />}
        </>
      )}
    </>
  );
}

function RunDialog({ open, onClose, suite, onStarted }: { open: boolean; onClose: () => void; suite: Suite; onStarted: (id: string) => void }) {
  const models = useApi<{ data: ModelTarget[] }>(open ? '/models' : null);
  const [selected, setSelected] = useState<string[]>(suite.defaultModels);
  const [version, setVersion] = useState<string>('');
  const [label, setLabel] = useState('');
  const [busy, setBusy] = useState(false);
  const toggle = (name: string) => setSelected((cur) => (cur.includes(name) ? cur.filter((n) => n !== name) : [...cur, name]));
  const start = async () => {
    setBusy(true);
    try {
      const res = await api<{ run: Run }>(`/suites/${suite.slug}/runs`, {
        method: 'POST',
        json: { models: selected, label, source: 'ui', ...(version ? { promptVersion: Number(version) } : {}) },
      });
      toast.success('Run queued');
      onStarted(res.run.id);
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : 'Could not start the run');
    } finally {
      setBusy(false);
    }
  };
  const latest = suite.prompt.latestVersion ?? 1;
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={`Run ${suite.name}`}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={busy} disabled={selected.length === 0} onClick={() => void start()}>
            <Play className="size-4" /> Start run
          </Button>
        </>
      }
    >
      <Field label="Models" hint="Pick several to compare them side by side.">
        <div className="max-h-56 space-y-1 overflow-auto rounded-lg border border-border p-2">
          {models.loading && <Skeleton className="h-24" />}
          {models.data?.data.map((m) => (
            <label key={m.id} className={`flex items-center gap-2 rounded-md px-2 py-1.5 text-sm ${m.available && m.enabled ? 'hover:bg-surface-2' : 'opacity-50'}`}>
              <input type="checkbox" checked={selected.includes(m.name)} disabled={!m.available || !m.enabled} onChange={() => toggle(m.name)} className="accent-[var(--accent)]" />
              <span className="font-mono text-xs">{m.name}</span>
              {!m.available && <span className="ml-auto text-[11px] text-muted">not configured</span>}
            </label>
          ))}
        </div>
      </Field>
      <Field label="Prompt version">
        <Select value={version} onChange={(e) => setVersion(e.target.value)} className="w-full">
          <option value="">{suite.promptVersion ? `Suite default (v${suite.promptVersion})` : `Latest (v${latest})`}</option>
          {Array.from({ length: latest }, (_, i) => latest - i).map((v) => (
            <option key={v} value={v}>
              v{v}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Label" hint="Optional, e.g. the change you are testing.">
        <Input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="Try prompt v3 with classifier-v2" maxLength={200} />
      </Field>
    </Dialog>
  );
}

function GateDialog({ open, onClose, suite, onSaved }: { open: boolean; onClose: () => void; suite: Suite; onSaved: () => void }) {
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(GATE_FIELDS.map((f) => [f.key, suite.gate[f.key] === null ? '' : String(suite.gate[f.key])])),
  );
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setBusy(true);
    try {
      const gate: Record<string, number | boolean | null> = { require_baseline: suite.gate.require_baseline };
      for (const f of GATE_FIELDS) gate[f.key] = values[f.key] === '' ? null : Number(values[f.key]);
      await api(`/suites/${suite.slug}`, { method: 'PATCH', json: { gate } });
      toast.success('Gate updated');
      onSaved();
      onClose();
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : 'Could not save');
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      open={open}
      onClose={onClose}
      title="CI gate thresholds"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={busy} onClick={() => void save()}>
            Save
          </Button>
        </>
      }
    >
      <p className="text-xs text-muted">Leave a field empty to disable that check.</p>
      <div className="grid grid-cols-2 gap-3">
        {GATE_FIELDS.map((f) => (
          <Field key={f.key} label={f.label} hint={f.hint}>
            <Input type="number" step="any" min={0} value={values[f.key]} onChange={(e) => setValues({ ...values, [f.key]: e.target.value })} />
          </Field>
        ))}
      </div>
    </Dialog>
  );
}

const ASSERTION_TEMPLATE = `[
  { "type": "exact", "path": "label", "value": "billing" },
  { "type": "latency_ms", "max": 500 }
]`;

function CaseDialog({ suite, testCase, onClose, onSaved }: { suite: Suite; testCase: TestCase | null; onClose: () => void; onSaved: () => void }) {
  const [key, setKey] = useState(testCase?.key ?? '');
  const [name, setName] = useState(testCase?.name ?? '');
  const [variables, setVariables] = useState(JSON.stringify(testCase?.variables ?? {}, null, 2));
  const [assertions, setAssertions] = useState(testCase ? JSON.stringify(testCase.assertions, null, 2) : ASSERTION_TEMPLATE);
  const [enabled, setEnabled] = useState(testCase?.enabled ?? true);
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const save = async () => {
    setError(undefined);
    const vars = parseJsonField(variables, 'object');
    const asserts = parseJsonField(assertions, 'array');
    if (!vars.ok) return setError(`Variables: ${vars.error}`);
    if (!asserts.ok) return setError(`Assertions: ${asserts.error}`);
    setBusy(true);
    try {
      if (testCase) {
        await api(`/suites/${suite.slug}/cases/${testCase.id}`, { method: 'PATCH', json: { name, variables: vars.value, assertions: asserts.value, enabled } });
      } else {
        await api(`/suites/${suite.slug}/cases`, { method: 'POST', json: { key, name, variables: vars.value, assertions: asserts.value, enabled } });
      }
      toast.success(testCase ? 'Case updated' : 'Case added');
      onSaved();
      onClose();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not save');
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!testCase || !window.confirm(`Delete case "${testCase.name}"? Past run results are kept.`)) return;
    try {
      await api(`/suites/${suite.slug}/cases/${testCase.id}`, { method: 'DELETE' });
      toast.success('Case deleted');
      onSaved();
      onClose();
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : 'Could not delete');
    }
  };
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={testCase ? `Edit ${testCase.name}` : 'Add test case'}
      footer={
        <>
          {testCase && (
            <Button variant="danger" className="mr-auto" onClick={() => void remove()}>
              <Trash2 className="size-4" /> Delete
            </Button>
          )}
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={busy} onClick={() => void save()}>
            Save
          </Button>
        </>
      }
    >
      <div className="grid grid-cols-2 gap-3">
        <Field label="Key" hint="kebab-case, unique in the suite">
          <Input value={key} disabled={!!testCase} onChange={(e) => setKey(e.target.value)} placeholder="refund-request" />
        </Field>
        <Field label="Name">
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Refund request" />
        </Field>
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        <Field label="Variables (JSON object)">
          <Textarea rows={10} value={variables} onChange={(e) => setVariables(e.target.value)} spellCheck={false} />
        </Field>
        <Field label="Assertions (JSON array)" hint="exact · contains · not_contains · regex · json_valid · json_schema · latency_ms · token_count · cost_usd · length · semantic_similarity · llm_judge">
          <Textarea rows={10} value={assertions} onChange={(e) => setAssertions(e.target.value)} spellCheck={false} />
        </Field>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} className="accent-[var(--accent)]" /> Enabled
      </label>
      {error && (
        <p role="alert" className="rounded-lg bg-err/10 px-3 py-2 text-sm text-err">
          {error}
        </p>
      )}
    </Dialog>
  );
}
