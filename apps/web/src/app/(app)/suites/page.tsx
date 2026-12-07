'use client';

import { ListChecks, Pin } from 'lucide-react';
import Link from 'next/link';
import { Card, EmptyState, ErrorState, GateBadge, PageHeader, StatusBadge, TableSkeleton, td, th } from '@/components/ui';
import type { Suite } from '@/lib/api';
import { percent, timeAgo } from '@/lib/format';
import { useApi } from '@/lib/hooks';

export default function SuitesPage() {
  const { data, error, loading, reload } = useApi<{ data: Suite[] }>('/suites');
  return (
    <>
      <PageHeader title="Test suites" description="Each suite runs a prompt's cases against one or more models and gates on the results." />
      <Card>
        {error && !data ? (
          <ErrorState message={error.message} onRetry={reload} />
        ) : loading || !data ? (
          <TableSkeleton rows={4} cols={5} />
        ) : data.data.length === 0 ? (
          <EmptyState
            icon={<ListChecks className="size-5" />}
            title="No test suites yet"
            description="Create one through the API or import a promptsuite.yaml with the seed command."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px]">
              <thead className="border-b border-border">
                <tr>
                  <th className={th}>Suite</th>
                  <th className={th}>Prompt</th>
                  <th className={th}>Cases</th>
                  <th className={th}>Baseline</th>
                  <th className={th}>Last run</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {data.data.map((s) => (
                  <tr key={s.id} className="hover:bg-surface-2/50">
                    <td className={td}>
                      <Link href={`/suites/${s.slug}`} className="font-medium hover:text-accent">
                        {s.name}
                      </Link>
                      <p className="mt-0.5 line-clamp-1 max-w-md text-xs text-muted">{s.description}</p>
                    </td>
                    <td className={td}>
                      <Link href={`/prompts/${s.prompt.slug}`} className="text-muted hover:text-fg">
                        {s.prompt.name}
                      </Link>
                      <span className="ml-1.5 font-mono text-xs text-muted">{s.promptVersion ? `v${s.promptVersion} pinned` : 'latest'}</span>
                    </td>
                    <td className={`${td} tabular-nums`}>{s.caseCount}</td>
                    <td className={td}>
                      {s.baseline ? (
                        <Link href={`/runs/${s.baseline.id}`} className="inline-flex items-center gap-1 text-xs text-accent hover:underline">
                          <Pin className="size-3" /> {percent(s.baseline.passRate)}
                        </Link>
                      ) : (
                        <span className="text-xs text-muted">not pinned</span>
                      )}
                    </td>
                    <td className={td}>
                      {s.lastRun ? (
                        <div className="flex flex-wrap items-center gap-2">
                          <Link href={`/runs/${s.lastRun.id}`} className="text-sm tabular-nums hover:text-accent">
                            {percent(s.lastRun.passRate)}
                          </Link>
                          {s.lastRun.status === 'completed' ? <GateBadge passed={s.lastRun.gatePassed} /> : <StatusBadge status={s.lastRun.status} />}
                          <span className="text-xs text-muted">{timeAgo(s.lastRun.createdAt)}</span>
                        </div>
                      ) : (
                        <span className="text-xs text-muted">never run</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </>
  );
}
