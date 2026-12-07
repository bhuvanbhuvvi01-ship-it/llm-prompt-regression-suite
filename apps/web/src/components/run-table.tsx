'use client';

import { GitCommit, Pin } from 'lucide-react';
import Link from 'next/link';
import type { Run } from '@/lib/api';
import { formatMs, percent, timeAgo } from '@/lib/format';
import { PassBar } from './charts';
import { GateBadge, StatusBadge, td, th } from './ui';

export function RunTable({ runs, showSuite = true }: { runs: Run[]; showSuite?: boolean }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[720px]">
        <thead className="border-b border-border">
          <tr>
            <th className={th}>Run</th>
            {showSuite && <th className={th}>Suite</th>}
            <th className={th}>Models</th>
            <th className={th}>Pass rate</th>
            <th className={th}>Gate</th>
            <th className={th}>Duration</th>
            <th className={th}>Started</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-border">
          {runs.map((r) => {
            const m = r.summary.models ?? [];
            const passed = m.reduce((a, x) => a + x.passed, 0);
            const failed = m.reduce((a, x) => a + x.failed, 0);
            const errors = m.reduce((a, x) => a + x.errors, 0);
            return (
              <tr key={r.id} className="hover:bg-surface-2/50">
                <td className={td}>
                  <Link href={`/runs/${r.id}`} className="font-medium hover:text-accent">
                    {r.label || r.id}
                  </Link>
                  <div className="mt-0.5 flex items-center gap-2 text-xs text-muted">
                    <StatusBadge status={r.status} />
                    <span>prompt v{r.promptVersion}</span>
                    {r.isBaseline && (
                      <span className="inline-flex items-center gap-0.5 text-accent">
                        <Pin className="size-3" /> baseline
                      </span>
                    )}
                    {r.gitSha && (
                      <span className="inline-flex items-center gap-0.5 font-mono">
                        <GitCommit className="size-3" />
                        {r.gitSha.slice(0, 7)}
                      </span>
                    )}
                  </div>
                </td>
                {showSuite && (
                  <td className={td}>
                    <Link href={`/suites/${r.suite.slug}`} className="text-muted hover:text-fg">
                      {r.suite.name}
                    </Link>
                  </td>
                )}
                <td className={`${td} max-w-[220px]`}>
                  <div className="flex flex-wrap gap-1">
                    {r.models.map((name) => (
                      <span key={name} className="rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[11px]">
                        {name}
                      </span>
                    ))}
                  </div>
                </td>
                <td className={`${td} w-36`}>
                  {r.status === 'running' || r.status === 'queued' ? (
                    <span className="text-xs text-muted tabular-nums">
                      {r.completedJobs}/{r.totalJobs}
                    </span>
                  ) : (
                    <div className="space-y-1">
                      <span className="text-sm font-medium tabular-nums">{percent(r.passRate)}</span>
                      <PassBar passed={passed} failed={failed} errors={errors} />
                    </div>
                  )}
                </td>
                <td className={td}>
                  <GateBadge passed={r.summary.gate?.passed} />
                </td>
                <td className={`${td} tabular-nums text-muted`}>{formatMs(r.durationMs)}</td>
                <td className={`${td} whitespace-nowrap text-muted`} title={r.createdAt}>
                  {timeAgo(r.createdAt)}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
