'use client';

import { KeyRound, Plus } from 'lucide-react';
import { useState } from 'react';
import { toast } from 'sonner';
import { Badge, Button, Card, CardHeader, Code, CopyButton, Dialog, EmptyState, ErrorState, Field, Input, PageHeader, Select, TableSkeleton, td, th } from '@/components/ui';
import { ApiError, api, type ApiToken } from '@/lib/api';
import { timeAgo } from '@/lib/format';
import { useApi } from '@/lib/hooks';

export default function TokensPage() {
  const { data, error, loading, reload } = useApi<{ data: ApiToken[] }>('/tokens');
  const [open, setOpen] = useState(false);
  const [name, setName] = useState('GitHub Actions');
  const [days, setDays] = useState('90');
  const [secret, setSecret] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const create = async () => {
    setBusy(true);
    try {
      const res = await api<{ token: string }>('/tokens', { method: 'POST', json: { name, ...(days ? { expiresInDays: Number(days) } : {}) } });
      setSecret(res.token);
      void reload();
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : 'Could not create the token');
    } finally {
      setBusy(false);
    }
  };
  const revoke = async (t: ApiToken) => {
    if (!window.confirm(`Revoke "${t.name}"? CI jobs using it will start failing.`)) return;
    try {
      await api(`/tokens/${t.id}`, { method: 'DELETE' });
      toast.success('Token revoked');
      void reload();
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : 'Could not revoke');
    }
  };
  const close = () => {
    setOpen(false);
    setSecret(null);
  };

  return (
    <>
      <PageHeader
        title="API tokens"
        description="Tokens let the promptsuite CLI and CI start runs and read results. They carry your role."
        action={
          <Button variant="primary" onClick={() => setOpen(true)}>
            <Plus className="size-4" /> New token
          </Button>
        }
      />
      <Card>
        {error && !data ? (
          <ErrorState message={error.message} onRetry={reload} />
        ) : loading || !data ? (
          <TableSkeleton rows={3} cols={4} />
        ) : data.data.length === 0 ? (
          <EmptyState icon={<KeyRound className="size-5" />} title="No tokens yet" description="Create one for your CI pipeline and store it as the PROMPTSUITE_TOKEN secret." />
        ) : (
          <table className="w-full">
            <thead className="border-b border-border">
              <tr>
                <th className={th}>Name</th>
                <th className={th}>Token</th>
                <th className={th}>Last used</th>
                <th className={th}>Expires</th>
                <th className={th} />
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {data.data.map((t) => (
                <tr key={t.id} className={t.revokedAt ? 'opacity-50' : ''}>
                  <td className={td}>{t.name}</td>
                  <td className={`${td} font-mono text-xs`}>{t.displayPrefix}…</td>
                  <td className={`${td} text-muted`}>{t.lastUsedAt ? timeAgo(t.lastUsedAt) : 'never'}</td>
                  <td className={`${td} text-muted`}>{t.revokedAt ? <Badge tone="err">revoked</Badge> : t.expiresAt ? timeAgo(t.expiresAt) : 'never'}</td>
                  <td className={`${td} text-right`}>
                    {!t.revokedAt && (
                      <Button size="sm" variant="danger" onClick={() => void revoke(t)}>
                        Revoke
                      </Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <Card className="mt-6">
        <CardHeader title="Use it in CI" description="Add the token as a repository secret, then gate pull requests on your suites." />
        <div className="p-5">
          <Code>{`- run: pip install "promptsuite @ git+https://github.com/<you>/llm-prompt-regression-suite#subdirectory=apps/api"
- run: promptsuite run --suite ticket-triage --gate --junit promptsuite-junit.xml
  env:
    PROMPTSUITE_API_URL: \${{ vars.PROMPTSUITE_API_URL }}
    PROMPTSUITE_TOKEN: \${{ secrets.PROMPTSUITE_TOKEN }}`}</Code>
        </div>
      </Card>
      <Dialog
        open={open}
        onClose={close}
        title={secret ? 'Copy your token' : 'New API token'}
        footer={
          secret ? (
            <Button variant="primary" onClick={close}>
              Done
            </Button>
          ) : (
            <>
              <Button variant="ghost" onClick={close}>
                Cancel
              </Button>
              <Button variant="primary" loading={busy} disabled={!name.trim()} onClick={() => void create()}>
                Create
              </Button>
            </>
          )
        }
      >
        {secret ? (
          <>
            <p className="text-sm text-muted">This is the only time the token is shown. Store it as a secret.</p>
            <div className="flex items-center gap-2 rounded-lg bg-surface-2 p-2">
              <code className="flex-1 break-all font-mono text-xs">{secret}</code>
              <CopyButton value={secret} label="Copy token" />
            </div>
          </>
        ) : (
          <>
            <Field label="Name">
              <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={100} />
            </Field>
            <Field label="Expires">
              <Select value={days} onChange={(e) => setDays(e.target.value)} className="w-full">
                <option value="30">in 30 days</option>
                <option value="90">in 90 days</option>
                <option value="365">in 1 year</option>
                <option value="">never</option>
              </Select>
            </Field>
          </>
        )}
      </Dialog>
    </>
  );
}
