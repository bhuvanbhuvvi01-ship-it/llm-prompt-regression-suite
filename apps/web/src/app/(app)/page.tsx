'use client';

import { Activity, ListChecks } from 'lucide-react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { BarRows, LineChart, SERIES_COLORS } from '@/components/charts';
import { RunTable } from '@/components/run-table';
import { Card, CardHeader, EmptyState, ErrorState, PageHeader, Skeleton, Stat } from '@/components/ui';
import type { Overview } from '@/lib/api';
import { formatMs, formatNumber, percent, usd } from '@/lib/format';
import { useApi } from '@/lib/hooks';

export default function OverviewPage() {
  const { data, error, loading, reload } = useApi<Overview>('/stats/overview', { pollMs: 10_000 });
  const router = useRouter();

  if (error && !data) return <ErrorState message={error.message} onRetry={reload} />;

  const trend = data?.passRateTrend ?? [];
  const suites = [...new Set(trend.map((p) => p.suite))];
  const series = suites.map((s, i) => ({
    name: s,
    color: SERIES_COLORS[i % SERIES_COLORS.length],
    values: trend.map((p) => (p.suite === s ? p.passRate : null)),
  }));
  const points = trend.map((p) => ({
    label: new Date(p.createdAt).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }),
    sub: `${p.suite}${p.gatePassed === false ? ' · gate failed' : ''}`,
    flagged: p.gatePassed === false,
  }));
  const models = data?.models ?? [];

  return (
    <>
      <PageHeader title="Overview" description="Evaluation health across every suite, model and prompt version." />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {loading || !data ? (
          Array.from({ length: 4 }, (_, i) => <Skeleton key={i} className="h-[86px] rounded-xl" />)
        ) : (
          <>
            <Stat label="Test suites" value={data.totals.suites} sub={`${formatNumber(data.totals.cases)} cases · ${data.totals.prompts} prompts`} />
            <Stat label="Runs (7 days)" value={data.totals.runs7d} sub={data.totals.activeRuns ? `${data.totals.activeRuns} in progress` : `${data.totals.runs} total`} />
            <Stat
              label="Failed gates"
              value={<span className={data.totals.gateFailures ? 'text-err' : undefined}>{data.totals.gateFailures}</span>}
              sub={`of the last ${data.totals.gatedRuns} completed runs`}
            />
            <Stat label="Model spend (30 days)" value={usd(data.totals.spend30dUsd)} sub="simulated for local models" />
          </>
        )}
      </div>

      <Card className="mt-6">
        <CardHeader title="Pass-rate trend" description="Each point is a completed run; ringed points failed their gate. Click a point to open the run." />
        <div className="px-5 py-4">
          {loading || !data ? (
            <Skeleton className="h-56 w-full" />
          ) : trend.length === 0 ? (
            <EmptyState icon={<Activity className="size-5" />} title="No runs yet" description="Run a suite to start tracking pass rates." />
          ) : (
            <LineChart
              ariaLabel="Pass rate per run, by suite"
              series={series}
              points={points}
              min={0}
              max={1}
              format={(v) => percent(v, 0)}
              onSelect={(i) => router.push(`/runs/${trend[i].runId}`)}
            />
          )}
        </div>
      </Card>

      <div className="mt-6 grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader title="p95 latency by model" description="Last 30 days, all suites" />
          <div className="px-5 py-4">
            {loading ? (
              <Skeleton className="h-32" />
            ) : (
              <BarRows
                ariaLabel="p95 latency by model"
                format={formatMs}
                rows={models.map((m, i) => ({ label: m.model, value: m.p95LatencyMs ?? 0, color: SERIES_COLORS[i % SERIES_COLORS.length], sub: `avg ${formatMs(m.avgLatencyMs)}` }))}
              />
            )}
          </div>
        </Card>
        <Card>
          <CardHeader title="Average cost per call" description="Per-model pricing × token usage" />
          <div className="px-5 py-4">
            {loading ? (
              <Skeleton className="h-32" />
            ) : (
              <BarRows
                ariaLabel="Average cost per call by model"
                format={usd}
                rows={models.map((m, i) => ({ label: m.model, value: m.avgCostUsd, color: SERIES_COLORS[i % SERIES_COLORS.length], sub: `${Math.round(m.avgTokens)} tok · ${percent(m.passRate, 0)} pass` }))}
              />
            )}
          </div>
        </Card>
      </div>

      <Card className="mt-6">
        <CardHeader
          title="Recent runs"
          action={
            <Link href="/runs" className="text-xs font-medium text-accent hover:underline">
              View all
            </Link>
          }
        />
        {loading || !data ? (
          <div className="p-5">
            <Skeleton className="h-40" />
          </div>
        ) : data.recentRuns.length === 0 ? (
          <EmptyState
            icon={<ListChecks className="size-5" />}
            title="Nothing has run yet"
            description="Open a test suite and start a run, or trigger one from CI with the promptsuite CLI."
            action={<Link href="/suites" className="text-sm font-medium text-accent hover:underline">Go to test suites</Link>}
          />
        ) : (
          <RunTable runs={data.recentRuns} />
        )}
      </Card>
    </>
  );
}
