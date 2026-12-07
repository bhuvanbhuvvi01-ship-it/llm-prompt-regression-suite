'use client';

import { PlayCircle } from 'lucide-react';
import { useState } from 'react';
import { RunTable } from '@/components/run-table';
import { Button, Card, EmptyState, ErrorState, PageHeader, Select, TableSkeleton } from '@/components/ui';
import type { Paged, Run, Suite } from '@/lib/api';
import { useApi } from '@/lib/hooks';

export default function RunsPage() {
  const [suite, setSuite] = useState('');
  const [status, setStatus] = useState('');
  const [page, setPage] = useState(1);
  const qs = new URLSearchParams({ page: String(page), pageSize: '15', ...(suite ? { suite } : {}), ...(status ? { status } : {}) });
  const runs = useApi<Paged<Run>>(`/runs?${qs}`, { pollMs: 5000 });
  const suites = useApi<{ data: Suite[] }>('/suites');
  return (
    <>
      <PageHeader
        title="Runs"
        description="Every evaluation run, from the dashboard, the API or CI."
        action={
          <div className="flex gap-2">
            <Select aria-label="Filter by suite" value={suite} onChange={(e) => (setSuite(e.target.value), setPage(1))}>
              <option value="">All suites</option>
              {suites.data?.data.map((s) => (
                <option key={s.id} value={s.slug}>
                  {s.name}
                </option>
              ))}
            </Select>
            <Select aria-label="Filter by status" value={status} onChange={(e) => (setStatus(e.target.value), setPage(1))}>
              <option value="">Any status</option>
              {['queued', 'running', 'completed', 'failed', 'cancelled'].map((s) => (
                <option key={s}>{s}</option>
              ))}
            </Select>
          </div>
        }
      />
      <Card>
        {runs.error && !runs.data ? (
          <ErrorState message={runs.error.message} onRetry={runs.reload} />
        ) : runs.loading || !runs.data ? (
          <TableSkeleton rows={8} cols={6} />
        ) : runs.data.data.length === 0 ? (
          <EmptyState icon={<PlayCircle className="size-5" />} title="No runs match" description="Start a run from a test suite or from CI with `promptsuite run --gate`." />
        ) : (
          <>
            <RunTable runs={runs.data.data} />
            <div className="flex items-center justify-between border-t border-border px-5 py-3 text-xs text-muted">
              <span>
                {runs.data.total} runs · page {runs.data.page} of {runs.data.totalPages}
              </span>
              <div className="flex gap-2">
                <Button size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>
                  Previous
                </Button>
                <Button size="sm" disabled={page >= runs.data.totalPages} onClick={() => setPage(page + 1)}>
                  Next
                </Button>
              </div>
            </div>
          </>
        )}
      </Card>
    </>
  );
}
