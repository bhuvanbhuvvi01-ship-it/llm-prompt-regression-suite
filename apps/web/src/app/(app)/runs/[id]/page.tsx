'use client';

import clsx from 'clsx';
import { ArrowRight, Ban, Download, GitCommit, Pin, X } from 'lucide-react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useMemo, useState } from 'react';
import { toast } from 'sonner';
import { useAuth } from '@/components/auth';
import { PassBar, SERIES_COLORS } from '@/components/charts';
import { SideBySideDiff } from '@/components/diff-view';
import { Badge, Button, Card, CardHeader, Delta, ErrorState, GateBadge, PageHeader, Select, Skeleton, StatusBadge, td, th } from '@/components/ui';
import { ApiError, api, type CaseDelta, type CaseDetail, type CaseResult, type Evaluation, type Run } from '@/lib/api';
import { prettyOutput } from '@/lib/diff';
import { deltaLabel, formatDateTime, formatMs, percent, usd } from '@/lib/format';
import { useApi } from '@/lib/hooks';

const CHANGE_LABEL: Record<string, { text: string; tone: 'err' | 'ok' | 'neutral' | 'warn' }> = {
  newly_failing: { text: 'newly failing', tone: 'err' },
  newly_passing: { text: 'fixed', tone: 'ok' },
  still_failing: { text: 'still failing', tone: 'warn' },
  still_passing: { text: 'unchanged', tone: 'neutral' },
  new_case: { text: 'new case', tone: 'neutral' },
  removed_case: { text: 'removed', tone: 'neutral' },
};

export default function RunPage() {
  const { id } = useParams<{ id: string }>();
  const { can } = useAuth();
  const [finished, setFinished] = useState(false);
  const runQ = useApi<{ run: Run }>(`/runs/${id}`, { pollMs: finished ? undefined : 1500 });
  const run = runQ.data?.run;
  const done = !!run && ['completed', 'failed', 'cancelled'].includes(run.status);
  if (done !== finished) setFinished(done);
  const evalQ = useApi<Evaluation>(done ? `/runs/${id}/evaluation?r=${run.finishedAt}` : null);
  const resultsQ = useApi<{ data: CaseResult[] }>(run ? `/runs/${id}/results?n=${run.completedJobs}` : null);
  const [openCase, setOpenCase] = useState<string | null>(null);
  const [filter, setFilter] = useState<'all' | 'failing' | 'regressed'>('all');

  const ev = evalQ.data;
  const deltas = useMemo(() => {
    const m = new Map<string, CaseDelta>();
    for (const c of ev?.comparison?.cases ?? []) m.set(`${c.caseKey}|${c.model}`, c);
    return m;
  }, [ev]);

  if (runQ.error && !run) return <ErrorState message={runQ.error.message} onRetry={runQ.reload} />;
  if (!run) return <Skeleton className="h-96 rounded-xl" />;

  const results = resultsQ.data?.data ?? [];
  const caseKeys = [...new Map(results.map((r) => [r.caseKey, r.caseName])).entries()];
  const byKey = new Map(results.map((r) => [`${r.caseKey}|${r.model}`, r]));
  const visible = caseKeys.filter(([key]) => {
    if (filter === 'all') return true;
    if (filter === 'failing') return run.models.some((m) => byKey.get(`${key}|${m}`)?.status !== 'passed');
    return run.models.some((m) => deltas.get(`${key}|${m}`)?.change === 'newly_failing');
  });

  const pin = async () => {
    try {
      await api(`/suites/${run.suite.slug}/baseline`, { method: 'PUT', json: { runId: run.id } });
      toast.success('Pinned as the suite baseline');
      void runQ.reload();
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : 'Could not pin');
    }
  };
  const cancel = async () => {
    try {
      await api(`/runs/${run.id}/cancel`, { method: 'POST' });
      toast.success('Cancellation requested');
      void runQ.reload();
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : 'Could not cancel');
    }
  };

  return (
    <>
      <div className="mb-2 text-xs text-muted">
        <Link href={`/suites/${run.suite.slug}`} className="hover:text-fg">
          {run.suite.name}
        </Link>{' '}
        / run
      </div>
      <PageHeader
        title={run.label || run.id}
        action={
          <div className="flex flex-wrap gap-2">
            {can('EDITOR') && (run.status === 'queued' || run.status === 'running') && (
              <Button variant="danger" onClick={() => void cancel()} disabled={run.cancelRequested}>
                <Ban className="size-4" /> {run.cancelRequested ? 'Cancelling…' : 'Cancel'}
              </Button>
            )}
            {can('EDITOR') && run.status === 'completed' && !run.isBaseline && (
              <Button onClick={() => void pin()}>
                <Pin className="size-4" /> Pin as baseline
              </Button>
            )}
            {done && (
              <>
                <a href={`/api/runs/${run.id}/report.md`} download={`${run.id}.md`}>
                  <Button>
                    <Download className="size-4" /> Markdown
                  </Button>
                </a>
                <a href={`/api/runs/${run.id}/report.xml`} download={`${run.id}.junit.xml`}>
                  <Button>
                    <Download className="size-4" /> JUnit
                  </Button>
                </a>
              </>
            )}
          </div>
        }
      />
      <div className="-mt-3 mb-6 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-muted">
        <StatusBadge status={run.status} />
        {run.isBaseline && (
          <Badge tone="accent">
            <Pin className="size-3" /> baseline
          </Badge>
        )}
        <span>prompt v{run.promptVersion}</span>
        <span>
          {run.source}
          {run.triggeredBy ? ` · ${run.triggeredBy}` : ''}
        </span>
        {run.gitSha && (
          <span className="inline-flex items-center gap-1 font-mono text-xs">
            <GitCommit className="size-3.5" />
            {run.gitRef ? `${run.gitRef} · ` : ''}
            {run.gitSha.slice(0, 7)}
          </span>
        )}
        <span>{formatDateTime(run.createdAt)}</span>
        {run.durationMs !== null && <span>{formatMs(run.durationMs)}</span>}
      </div>

      {!done && (
        <Card className="mb-6 p-5">
          <div className="flex items-center justify-between text-sm">
            <span>{run.status === 'queued' ? 'Waiting for a worker…' : 'Executing cases'}</span>
            <span className="tabular-nums text-muted">
              {run.completedJobs}/{run.totalJobs}
            </span>
          </div>
          <div className="mt-2 h-2 overflow-hidden rounded-full bg-surface-2">
            <div className="h-full rounded-full bg-accent transition-all" style={{ width: `${(run.completedJobs / Math.max(1, run.totalJobs)) * 100}%` }} />
          </div>
        </Card>
      )}
      {run.error && <p className="mb-6 rounded-lg bg-err/10 px-4 py-3 text-sm text-err">{run.error}</p>}

      {done && (
        <div className="grid gap-6 lg:grid-cols-5">
          <Card className="lg:col-span-2">
            <CardHeader title="Gate" description="Current suite thresholds" action={ev ? <GateBadge passed={ev.gate.passed} /> : undefined} />
            {!ev ? (
              <div className="p-5">
                <Skeleton className="h-40" />
              </div>
            ) : (
              <ul className="divide-y divide-border">
                {ev.gate.checks.map((c, i) => (
                  <li key={i} className="flex items-start gap-3 px-5 py-2.5 text-sm">
                    <StatusBadge status={c.status} />
                    <div className="min-w-0">
                      <p className="font-mono text-xs">
                        {c.name}
                        {run.models.length > 1 && <span className="text-muted"> · {c.model}</span>}
                      </p>
                      <p className="text-xs text-muted">{c.message}</p>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
          <Card className="lg:col-span-3">
            <CardHeader
              title="Regression vs baseline"
              description={
                ev?.baseline ? (
                  <>
                    Compared with{' '}
                    <Link href={`/runs/${ev.baseline.id}`} className="text-accent hover:underline">
                      {ev.baseline.label || ev.baseline.id}
                    </Link>
                  </>
                ) : run.isBaseline ? (
                  'This run is the pinned baseline.'
                ) : (
                  'No baseline pinned for this suite.'
                )
              }
              action={ev?.comparison ? <Badge tone={ev.comparison.newlyFailing ? 'err' : 'ok'}>{ev.comparison.newlyFailing} newly failing</Badge> : undefined}
            />
            {!ev ? (
              <div className="p-5">
                <Skeleton className="h-40" />
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[560px]">
                  <thead className="border-b border-border">
                    <tr>
                      <th className={th}>Model</th>
                      <th className={th}>Pass rate</th>
                      <th className={th}>Score</th>
                      <th className={th}>p95 latency</th>
                      <th className={th}>Cost</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {ev.summaries.map((s, i) => {
                      const d = ev.comparison?.models.find((m) => m.model === s.model);
                      return (
                        <tr key={s.model}>
                          <td className={td}>
                            <span className="flex items-center gap-2 font-mono text-xs">
                              <span className="size-2 rounded-full" style={{ background: SERIES_COLORS[i % SERIES_COLORS.length] }} />
                              {s.model}
                            </span>
                            {d && d.baselineModel !== s.model && <span className="ml-4 text-[11px] text-muted">vs {d.baselineModel}</span>}
                          </td>
                          <td className={td}>
                            <div className="tabular-nums">
                              {s.passed}/{s.total} · {percent(s.passRate)} <Delta value={deltaLabel(d?.passRate.delta, 'pp', true)} />
                            </div>
                            <div className="mt-1 w-28">
                              <PassBar passed={s.passed} failed={s.failed} errors={s.errors} />
                            </div>
                          </td>
                          <td className={`${td} tabular-nums`}>
                            {s.avgScore.toFixed(3)} <Delta value={deltaLabel(d?.avgScore.delta, 'score', true)} />
                          </td>
                          <td className={`${td} tabular-nums`}>
                            {formatMs(s.latencyP95Ms)} <Delta value={deltaLabel(d?.latencyP95Ms.deltaPct, 'pct', false)} />
                          </td>
                          <td className={`${td} tabular-nums`}>
                            {usd(s.costUsd)} <Delta value={deltaLabel(d?.costUsd.deltaPct, 'pct', false)} />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Card>
        </div>
      )}

      <Card className="mt-6">
        <CardHeader
          title="Results"
          description="Click a case to compare outputs side by side."
          action={
            <Select aria-label="Filter cases" value={filter} onChange={(e) => setFilter(e.target.value as typeof filter)}>
              <option value="all">All cases</option>
              <option value="failing">Failing on any model</option>
              <option value="regressed">Newly failing vs baseline</option>
            </Select>
          }
        />
        {resultsQ.loading && results.length === 0 ? (
          <div className="p-5">
            <Skeleton className="h-64" />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px]">
              <thead className="border-b border-border">
                <tr>
                  <th className={th}>Case</th>
                  {run.models.map((m) => (
                    <th key={m} className={`${th} normal-case`}>
                      <span className="font-mono">{m}</span>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {visible.map(([key, name]) => (
                  <tr key={key} className="cursor-pointer hover:bg-surface-2/50" onClick={() => setOpenCase(key)}>
                    <td className={td}>
                      <button className="text-left font-medium hover:text-accent" onClick={() => setOpenCase(key)}>
                        {name}
                      </button>
                      <p className="font-mono text-[11px] text-muted">{key}</p>
                    </td>
                    {run.models.map((m) => {
                      const r = byKey.get(`${key}|${m}`);
                      const change = deltas.get(`${key}|${m}`)?.change;
                      return (
                        <td key={m} className={td}>
                          {r ? (
                            <div className="flex flex-wrap items-center gap-1.5">
                              <StatusBadge status={r.status} />
                              <span className="text-xs tabular-nums text-muted">
                                {r.score.toFixed(2)} · {formatMs(r.latencyMs)}
                              </span>
                              {change && change !== 'still_passing' && <Badge tone={CHANGE_LABEL[change].tone}>{CHANGE_LABEL[change].text}</Badge>}
                              {r.attempts > 1 && <Badge tone="warn">{r.attempts} attempts</Badge>}
                            </div>
                          ) : (
                            <span className="text-xs text-muted">pending</span>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
                {visible.length === 0 && (
                  <tr>
                    <td colSpan={run.models.length + 1} className="px-5 py-10 text-center text-sm text-muted">
                      {results.length === 0 ? 'No results yet.' : 'No cases match this filter.'}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {openCase && <CaseDrawer runId={run.id} caseKey={openCase} onClose={() => setOpenCase(null)} />}
    </>
  );
}

function CaseDrawer({ runId, caseKey, onClose }: { runId: string; caseKey: string; onClose: () => void }) {
  const { data, error } = useApi<CaseDetail>(`/runs/${runId}/cases/${caseKey}`);
  const [diffIndex, setDiffIndex] = useState(0);
  const diff = data?.diffs[Math.min(diffIndex, Math.max(0, (data?.diffs.length ?? 1) - 1))];
  const label = (side: { runId: string; model: string }) => `${side.model}${side.runId === runId ? '' : ' (baseline)'}`;
  return (
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true" aria-label="Case detail">
      <button className="absolute inset-0 bg-black/40 backdrop-blur-[1px]" aria-label="Close" onClick={onClose} />
      <div className="relative flex h-full w-full max-w-4xl flex-col overflow-y-auto border-l border-border bg-bg shadow-2xl">
        <div className="sticky top-0 z-10 flex items-center justify-between border-b border-border bg-surface px-5 py-3.5">
          <div>
            <h2 className="text-sm font-semibold">{data?.caseName ?? caseKey}</h2>
            <p className="font-mono text-xs text-muted">{caseKey}</p>
          </div>
          <Button variant="ghost" size="sm" onClick={onClose} aria-label="Close">
            <X className="size-4" />
          </Button>
        </div>
        {error ? (
          <ErrorState message={error.message} />
        ) : !data ? (
          <div className="space-y-4 p-5">
            <Skeleton className="h-24" />
            <Skeleton className="h-64" />
          </div>
        ) : (
          <div className="space-y-5 p-5">
            <section>
              <h3 className="mb-2 text-xs font-medium uppercase tracking-wide text-muted">Variables</h3>
              <pre className="overflow-auto rounded-lg bg-surface-2 p-3 font-mono text-xs">{JSON.stringify(data.variables, null, 2)}</pre>
            </section>
            {diff && (
              <section>
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-xs font-medium uppercase tracking-wide text-muted">Output diff</h3>
                  <div className="flex items-center gap-2">
                    <Select aria-label="Choose comparison" value={diffIndex} onChange={(e) => setDiffIndex(Number(e.target.value))} className="h-8 text-xs">
                      {data.diffs.map((d, i) => (
                        <option key={i} value={i}>
                          {label(d.left)} → {label(d.right)}
                        </option>
                      ))}
                    </Select>
                    <Badge tone={diff.identical ? 'ok' : 'warn'}>{diff.identical ? 'identical' : `${percent(diff.similarity, 0)} similar`}</Badge>
                  </div>
                </div>
                <SideBySideDiff
                  ops={diff.ops}
                  leftTitle={<span className="font-mono">{label(diff.left)}</span>}
                  rightTitle={
                    <span className="inline-flex items-center gap-1 font-mono">
                      <ArrowRight className="size-3" /> {label(diff.right)}
                    </span>
                  }
                />
                {!diff.identical && (
                  <p className="mt-1.5 text-xs text-muted">
                    −{diff.deletedWords} / +{diff.insertedWords} words
                  </p>
                )}
              </section>
            )}
            {[...data.results.map((r) => ({ r, baseline: false })), ...data.baselineResults.map((r) => ({ r, baseline: true }))].map(({ r, baseline }) => (
              <section key={`${baseline}-${r.model}`} className="rounded-xl border border-border bg-surface">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-2.5">
                  <span className="font-mono text-xs font-medium">
                    {r.model}
                    {baseline && <span className="ml-1.5 text-muted">· baseline</span>}
                  </span>
                  <div className="flex flex-wrap items-center gap-2 text-xs text-muted tabular-nums">
                    <StatusBadge status={r.status} />
                    <span>score {r.score.toFixed(2)}</span>
                    <span>{formatMs(r.latencyMs)}</span>
                    <span>
                      {r.promptTokens}+{r.completionTokens} tok{r.usageEstimated ? ' (est.)' : ''}
                    </span>
                    <span>{usd(r.costUsd)}</span>
                    {r.attempts > 1 && <span>{r.attempts} attempts</span>}
                  </div>
                </div>
                <pre className="max-h-56 overflow-auto whitespace-pre-wrap break-words px-4 py-3 font-mono text-xs leading-relaxed">
                  {r.error ? <span className="text-err">{r.error}</span> : prettyOutput(r.output)}
                </pre>
                {r.assertions.length > 0 && (
                  <ul className="divide-y divide-border border-t border-border">
                    {r.assertions.map((a, i) => (
                      <li key={i} className="flex items-start gap-2 px-4 py-1.5 text-xs">
                        <span className={clsx('mt-0.5 size-2 shrink-0 rounded-full', a.passed ? 'bg-ok' : 'bg-err')} aria-label={a.passed ? 'passed' : 'failed'} />
                        <span className="font-mono">{a.name}</span>
                        <span className={clsx('ml-auto text-right', a.passed ? 'text-muted' : 'text-err')}>{a.message}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
