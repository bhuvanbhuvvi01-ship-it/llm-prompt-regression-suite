'use client';

import { FileText, Plus } from 'lucide-react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';
import { toast } from 'sonner';
import { useAuth } from '@/components/auth';
import { Button, Card, Dialog, EmptyState, ErrorState, Field, Input, PageHeader, TableSkeleton, Textarea, td, th } from '@/components/ui';
import { ApiError, api, type Prompt, type PromptSummary } from '@/lib/api';
import { timeAgo } from '@/lib/format';
import { useApi } from '@/lib/hooks';

export default function PromptsPage() {
  const { data, error, loading, reload } = useApi<{ data: PromptSummary[] }>('/prompts');
  const { can } = useAuth();
  const [open, setOpen] = useState(false);
  return (
    <>
      <PageHeader
        title="Prompts"
        description="Versioned prompt templates. Every edit creates an immutable new version."
        action={
          can('EDITOR') ? (
            <Button variant="primary" onClick={() => setOpen(true)}>
              <Plus className="size-4" /> New prompt
            </Button>
          ) : undefined
        }
      />
      <Card>
        {error && !data ? (
          <ErrorState message={error.message} onRetry={reload} />
        ) : loading || !data ? (
          <TableSkeleton rows={3} cols={4} />
        ) : data.data.length === 0 ? (
          <EmptyState icon={<FileText className="size-5" />} title="No prompts yet" description="Create a prompt template with {{ variables }} to start testing it." />
        ) : (
          <table className="w-full">
            <thead className="border-b border-border">
              <tr>
                <th className={th}>Prompt</th>
                <th className={th}>Versions</th>
                <th className={th}>Suites</th>
                <th className={th}>Updated</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {data.data.map((p) => (
                <tr key={p.id} className="hover:bg-surface-2/50">
                  <td className={td}>
                    <Link href={`/prompts/${p.slug}`} className="font-medium hover:text-accent">
                      {p.name}
                    </Link>
                    <p className="font-mono text-xs text-muted">{p.slug}</p>
                  </td>
                  <td className={`${td} tabular-nums`}>v{p.latestVersion}</td>
                  <td className={`${td} tabular-nums`}>{p.suiteCount}</td>
                  <td className={`${td} text-muted`}>{timeAgo(p.updatedAt)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <NewPromptDialog open={open} onClose={() => setOpen(false)} />
    </>
  );
}

function NewPromptDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const submit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    setBusy(true);
    setError(undefined);
    try {
      const res = await api<{ prompt: Prompt }>('/prompts', {
        method: 'POST',
        json: {
          slug: f.get('slug'),
          name: f.get('name'),
          description: f.get('description'),
          version: { systemTemplate: f.get('system') || null, userTemplate: f.get('user') },
        },
      });
      toast.success('Prompt created');
      router.push(`/prompts/${res.prompt.slug}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not create the prompt');
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog open={open} onClose={onClose} title="New prompt" wide>
      <form onSubmit={submit} className="space-y-4">
        <div className="grid grid-cols-2 gap-3">
          <Field label="Name">
            <Input name="name" required placeholder="Support ticket classifier" />
          </Field>
          <Field label="Slug" hint="kebab-case">
            <Input name="slug" required pattern="[a-z0-9]+(-[a-z0-9]+)*" placeholder="ticket-classifier" />
          </Field>
        </div>
        <Field label="Description">
          <Input name="description" placeholder="What this prompt does" />
        </Field>
        <Field label="System template">
          <Textarea name="system" rows={4} placeholder="You are a support triage assistant…" />
        </Field>
        <Field label="User template" hint="Use {{ variable }} placeholders; test cases supply the values.">
          <Textarea name="user" rows={3} required placeholder="<input>{{ ticket }}</input>" />
        </Field>
        {error && <p className="rounded-lg bg-err/10 px-3 py-2 text-sm text-err">{error}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="primary" loading={busy}>
            Create
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
