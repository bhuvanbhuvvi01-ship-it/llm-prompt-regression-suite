'use client';

import { toast } from 'sonner';
import { useAuth } from '@/components/auth';
import { Card, ErrorState, PageHeader, Select, TableSkeleton, td, th } from '@/components/ui';
import { ApiError, api, type Role, type User } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import { useApi } from '@/lib/hooks';

export default function TeamPage() {
  const { user: me, can } = useAuth();
  const { data, error, loading, reload } = useApi<{ data: User[] }>(can('ADMIN') ? '/users' : null);

  const change = async (u: User, role: Role) => {
    try {
      await api(`/users/${u.id}/role`, { method: 'PATCH', json: { role } });
      toast.success(`${u.name} is now ${role.toLowerCase()}`);
      void reload();
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : 'Could not change the role');
    }
  };

  if (me && !can('ADMIN')) return <ErrorState message="Only admins can manage the team." />;
  return (
    <>
      <PageHeader title="Team" description="Admins manage users and model targets · Editors edit prompts, suites and run them · Viewers read." />
      <Card>
        {error && !data ? (
          <ErrorState message={error.message} onRetry={reload} />
        ) : loading || !data ? (
          <TableSkeleton rows={3} cols={4} />
        ) : (
          <table className="w-full">
            <thead className="border-b border-border">
              <tr>
                <th className={th}>Name</th>
                <th className={th}>Email</th>
                <th className={th}>Joined</th>
                <th className={th}>Role</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {data.data.map((u) => (
                <tr key={u.id}>
                  <td className={td}>{u.name}</td>
                  <td className={`${td} text-muted`}>{u.email}</td>
                  <td className={`${td} text-muted`}>{formatDateTime(u.createdAt)}</td>
                  <td className={td}>
                    <Select aria-label={`Role of ${u.name}`} value={u.role} onChange={(e) => void change(u, e.target.value as Role)}>
                      <option value="ADMIN">Admin</option>
                      <option value="EDITOR">Editor</option>
                      <option value="VIEWER">Viewer</option>
                    </Select>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}
