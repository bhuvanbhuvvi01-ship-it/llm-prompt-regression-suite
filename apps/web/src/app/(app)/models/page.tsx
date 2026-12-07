'use client';

import { Boxes, CheckCircle2, CircleDashed } from 'lucide-react';
import { toast } from 'sonner';
import { useAuth } from '@/components/auth';
import { Badge, Card, CardHeader, EmptyState, ErrorState, PageHeader, Skeleton, TableSkeleton, td, th } from '@/components/ui';
import { ApiError, api, type ModelTarget, type ProviderStatus } from '@/lib/api';
import { useApi } from '@/lib/hooks';

const PROVIDER_NAMES: Record<string, string> = { local: 'Local models', openai: 'OpenAI-compatible', anthropic: 'Anthropic' };

export default function ModelsPage() {
  const models = useApi<{ data: ModelTarget[] }>('/models');
  const providers = useApi<{ data: ProviderStatus[] }>('/providers');
  const { can } = useAuth();

  const toggle = async (m: ModelTarget) => {
    try {
      await api(`/models/${m.id}`, { method: 'PATCH', json: { enabled: !m.enabled } });
      toast.success(`${m.name} ${m.enabled ? 'disabled' : 'enabled'}`);
      void models.reload();
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : 'Could not update');
    }
  };

  return (
    <>
      <PageHeader title="Models" description="Model targets runs can use, with per-model pricing. API keys live only in the server environment." />
      <div className="mb-6 grid gap-3 md:grid-cols-3">
        {providers.loading || !providers.data
          ? Array.from({ length: 3 }, (_, i) => <Skeleton key={i} className="h-28 rounded-xl" />)
          : providers.data.data.map((p) => (
              <Card key={p.provider} className="p-4">
                <div className="flex items-center justify-between">
                  <p className="text-sm font-semibold">{PROVIDER_NAMES[p.provider] ?? p.provider}</p>
                  {p.configured ? (
                    <Badge tone="ok">
                      <CheckCircle2 className="size-3" /> configured
                    </Badge>
                  ) : (
                    <Badge>
                      <CircleDashed className="size-3" /> not configured
                    </Badge>
                  )}
                </div>
                <p className="mt-2 text-xs text-muted">{p.detail}</p>
                {p.baseUrl && <p className="mt-1 truncate font-mono text-[11px] text-muted">{p.baseUrl}</p>}
              </Card>
            ))}
      </div>
      <Card>
        <CardHeader title="Model targets" description="Prices are USD per million tokens (input / output)." />
        {models.error && !models.data ? (
          <ErrorState message={models.error.message} onRetry={models.reload} />
        ) : models.loading || !models.data ? (
          <TableSkeleton rows={6} cols={5} />
        ) : models.data.data.length === 0 ? (
          <EmptyState icon={<Boxes className="size-5" />} title="No model targets" description="Admins can add targets via POST /api/models." />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px]">
              <thead className="border-b border-border">
                <tr>
                  <th className={th}>Target</th>
                  <th className={th}>Provider</th>
                  <th className={th}>Pricing / 1M tok</th>
                  <th className={th}>Behaviour</th>
                  <th className={th}>Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {models.data.data.map((m) => (
                  <tr key={m.id} className={m.enabled ? '' : 'opacity-60'}>
                    <td className={`${td} max-w-xs`}>
                      <p className="font-mono text-xs font-medium">{m.name}</p>
                      <p className="mt-0.5 text-xs text-muted">{m.description}</p>
                    </td>
                    <td className={td}>
                      <Badge>{m.provider}</Badge>
                      <p className="mt-1 font-mono text-[11px] text-muted">{m.providerModel}</p>
                    </td>
                    <td className={`${td} tabular-nums text-xs`}>
                      ${m.inputPricePerMtok.toFixed(2)} / ${m.outputPricePerMtok.toFixed(2)}
                    </td>
                    <td className={`${td} text-xs text-muted`}>
                      {m.provider === 'local' ? (
                        <>
                          {String(m.config.behaviour)} · {String(m.config.latency_ms ?? 80)} ms
                          {m.config.error_rate ? ` · ${Number(m.config.error_rate) * 100}% errors` : ''}
                        </>
                      ) : (
                        <>{m.config.stream ? 'streaming' : 'non-streaming'}</>
                      )}
                    </td>
                    <td className={td}>
                      <div className="flex items-center gap-2">
                        {m.available ? <Badge tone="ok">available</Badge> : <Badge tone="warn">needs credentials</Badge>}
                        {can('ADMIN') && (
                          <button onClick={() => void toggle(m)} className="text-xs text-accent hover:underline">
                            {m.enabled ? 'Disable' : 'Enable'}
                          </button>
                        )}
                      </div>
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
