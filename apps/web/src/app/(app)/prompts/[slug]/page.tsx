'use client';

import clsx from 'clsx';
import { GitCompare, Plus } from 'lucide-react';
import { useParams } from 'next/navigation';
import { useState } from 'react';
import { toast } from 'sonner';
import { useAuth } from '@/components/auth';
import { LineDiffView } from '@/components/diff-view';
import { Badge, Button, Card, CardHeader, Dialog, ErrorState, Field, Input, PageHeader, Select, Skeleton, Textarea } from '@/components/ui';
import { ApiError, api, type Prompt, type PromptDiff, type PromptVersion } from '@/lib/api';
import { formatDateTime, percent } from '@/lib/format';
import { useApi } from '@/lib/hooks';

export default function PromptPage() {
  const { slug } = useParams<{ slug: string }>();
  const { can } = useAuth();
  const q = useApi<{ prompt: Prompt }>(`/prompts/${slug}`);
  const prompt = q.data?.prompt;
  const [selected, setSelected] = useState<number | null>(null);
  const [compare, setCompare] = useState<{ from: number; to: number } | null>(null);
  const [editing, setEditing] = useState(false);

  if (q.error && !prompt) return <ErrorState message={q.error.message} onRetry={q.reload} />;
  if (!prompt) return <Skeleton className="h-96 rounded-xl" />;
  const current = prompt.versions.find((v) => v.version === (selected ?? prompt.latestVersion)) ?? prompt.versions[0];
  const range = compare ?? (prompt.latestVersion > 1 ? { from: prompt.latestVersion - 1, to: prompt.latestVersion } : null);

  return (
    <>
      <PageHeader
        title={prompt.name}
        description={prompt.description}
        action={
          can('EDITOR') ? (
            <Button variant="primary" onClick={() => setEditing(true)}>
              <Plus className="size-4" /> New version
            </Button>
          ) : undefined
        }
      />
      <div className="grid gap-6 lg:grid-cols-[260px_1fr]">
        <Card className="h-fit">
          <CardHeader title="Version history" description={`${prompt.versionCount} versions`} />
          <ol className="divide-y divide-border">
            {prompt.versions.map((v) => (
              <li key={v.id}>
                <button
                  onClick={() => setSelected(v.version)}
                  className={clsx('w-full px-4 py-3 text-left transition-colors hover:bg-surface-2', v.version === current.version && 'bg-surface-2')}
                >
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-sm font-semibold">v{v.version}</span>
                    {v.version === prompt.latestVersion && <Badge tone="accent">latest</Badge>}
                  </div>
                  <p className="mt-0.5 line-clamp-2 text-xs">{v.message}</p>
                  <p className="mt-0.5 text-[11px] text-muted">
                    {v.authorName ?? 'unknown'} · {formatDateTime(v.createdAt)}
                  </p>
                </button>
              </li>
            ))}
          </ol>
        </Card>
        <div className="min-w-0 space-y-6">
          <VersionCard version={current} />
          {range && (
            <Card>
              <CardHeader
                title={
                  <span className="inline-flex items-center gap-2">
                    <GitCompare className="size-4" /> Compare versions
                  </span>
                }
                action={
                  <div className="flex items-center gap-1.5 text-xs">
                    <Select aria-label="From version" className="h-8 text-xs" value={range.from} onChange={(e) => setCompare({ ...range, from: Number(e.target.value) })}>
                      {prompt.versions.map((v) => (
                        <option key={v.id} value={v.version}>
                          v{v.version}
                        </option>
                      ))}
                    </Select>
                    →
                    <Select aria-label="To version" className="h-8 text-xs" value={range.to} onChange={(e) => setCompare({ ...range, to: Number(e.target.value) })}>
                      {prompt.versions.map((v) => (
                        <option key={v.id} value={v.version}>
                          v{v.version}
                        </option>
                      ))}
                    </Select>
                  </div>
                }
              />
              <DiffBody slug={slug} from={range.from} to={range.to} />
            </Card>
          )}
        </div>
      </div>
      {editing && <NewVersionDialog prompt={prompt} base={current} onClose={() => setEditing(false)} onSaved={() => (setSelected(null), void q.reload())} />}
    </>
  );
}

function VersionCard({ version }: { version: PromptVersion }) {
  return (
    <Card>
      <CardHeader
        title={`Version ${version.version}`}
        description={version.message}
        action={
          <div className="flex flex-wrap gap-1">
            {version.variables.map((v) => (
              <Badge key={v} tone="accent">{`{{ ${v} }}`}</Badge>
            ))}
          </div>
        }
      />
      <div className="space-y-3 p-5">
        {version.systemTemplate && (
          <div>
            <p className="mb-1 text-xs font-medium text-muted">System</p>
            <pre className="whitespace-pre-wrap break-words rounded-lg bg-surface-2 p-3 font-mono text-xs leading-relaxed">{version.systemTemplate}</pre>
          </div>
        )}
        <div>
          <p className="mb-1 text-xs font-medium text-muted">User</p>
          <pre className="whitespace-pre-wrap break-words rounded-lg bg-surface-2 p-3 font-mono text-xs leading-relaxed">{version.userTemplate}</pre>
        </div>
        <p className="text-xs text-muted">
          temperature {version.temperature ?? 'default'} · max tokens {version.maxTokens ?? 'default'}
        </p>
      </div>
    </Card>
  );
}

function DiffBody({ slug, from, to }: { slug: string; from: number; to: number }) {
  const { data, error } = useApi<PromptDiff>(`/prompts/${slug}/diff?from=${from}&to=${to}`);
  if (error) return <ErrorState message={error.message} />;
  if (!data) return <Skeleton className="m-5 h-40" />;
  return (
    <div className="space-y-4 p-5">
      <div className="flex flex-wrap gap-2 text-xs">
        {data.addedVariables.map((v) => (
          <Badge key={v} tone="ok">+ {v}</Badge>
        ))}
        {data.removedVariables.map((v) => (
          <Badge key={v} tone="err">− {v}</Badge>
        ))}
        {data.params.temperature.from !== data.params.temperature.to && (
          <Badge>
            temperature {String(data.params.temperature.from)} → {String(data.params.temperature.to)}
          </Badge>
        )}
        {data.params.maxTokens.from !== data.params.maxTokens.to && (
          <Badge>
            max tokens {String(data.params.maxTokens.from)} → {String(data.params.maxTokens.to)}
          </Badge>
        )}
      </div>
      <div>
        <p className="mb-1 text-xs font-medium text-muted">System · {percent(data.systemSimilarity, 0)} similar</p>
        <LineDiffView lines={data.system} empty="No system template" />
      </div>
      <div>
        <p className="mb-1 text-xs font-medium text-muted">User · {percent(data.userSimilarity, 0)} similar</p>
        <LineDiffView lines={data.user} />
      </div>
    </div>
  );
}

function NewVersionDialog({ prompt, base, onClose, onSaved }: { prompt: Prompt; base: PromptVersion; onClose: () => void; onSaved: () => void }) {
  const [system, setSystem] = useState(base.systemTemplate ?? '');
  const [user, setUser] = useState(base.userTemplate);
  const [temperature, setTemperature] = useState(base.temperature === null ? '' : String(base.temperature));
  const [maxTokens, setMaxTokens] = useState(base.maxTokens === null ? '' : String(base.maxTokens));
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const save = async () => {
    setBusy(true);
    setError(undefined);
    try {
      await api(`/prompts/${prompt.slug}/versions`, {
        method: 'POST',
        json: {
          systemTemplate: system || null,
          userTemplate: user,
          temperature: temperature === '' ? null : Number(temperature),
          maxTokens: maxTokens === '' ? null : Number(maxTokens),
          message,
        },
      });
      toast.success('New version saved');
      onSaved();
      onClose();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : 'Could not save');
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title={`New version of ${prompt.name} (from v${base.version})`}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" loading={busy} onClick={() => void save()}>
            Save v{prompt.latestVersion + 1}
          </Button>
        </>
      }
    >
      <Field label="System template">
        <Textarea rows={6} value={system} onChange={(e) => setSystem(e.target.value)} />
      </Field>
      <Field label="User template">
        <Textarea rows={3} value={user} onChange={(e) => setUser(e.target.value)} />
      </Field>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Temperature">
          <Input type="number" min={0} max={2} step={0.1} value={temperature} onChange={(e) => setTemperature(e.target.value)} placeholder="default" />
        </Field>
        <Field label="Max tokens">
          <Input type="number" min={1} value={maxTokens} onChange={(e) => setMaxTokens(e.target.value)} placeholder="default" />
        </Field>
      </div>
      <Field label="What changed?">
        <Input value={message} onChange={(e) => setMessage(e.target.value)} placeholder="Ask for JSON output" required />
      </Field>
      {error && <p className="rounded-lg bg-err/10 px-3 py-2 text-sm text-err">{error}</p>}
    </Dialog>
  );
}
