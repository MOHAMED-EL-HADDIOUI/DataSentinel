'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { Loader2, UserPlus } from 'lucide-react';
import { useToast } from '@/components/toast';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Field, Input, Select } from '@/components/ui/input';
import { TBody, TD, TH, THead, Table, TableWrap } from '@/components/ui/table';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';
import type { MemberOut } from '@/lib/api/types';
import { formatDateTime, shortId } from '@/lib/format';

const ROLES = ['OWNER', 'ADMIN', 'DATA_ENGINEER', 'ANALYST', 'VIEWER'] as const;
const ROLE_RANK: Record<string, number> = {
  OWNER: 5,
  ADMIN: 4,
  DATA_ENGINEER: 3,
  ANALYST: 2,
  VIEWER: 1,
};
const ROLE_HINTS: Record<string, string> = {
  OWNER: 'Full control including workspace settings and billing-level changes.',
  ADMIN:
    'Manages members, keys and every quality resource; cannot change workspace-level settings.',
  DATA_ENGINEER: 'Registers sources, authors contracts, runs checks and manages notifications.',
  ANALYST: 'Runs profiles and checks, acknowledges and resolves incidents.',
  VIEWER: 'Read-only access to assets, contracts, runs, incidents and lineage.',
};

export function MembersManager({
  members,
  canWrite,
  currentUserId,
  myRole,
}: {
  members: MemberOut[];
  canWrite: boolean;
  currentUserId: string;
  myRole: string;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const [open, setOpen] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [roleBusy, setRoleBusy] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [form, setForm] = React.useState({
    email: '',
    display_name: '',
    password: '',
    role: 'ANALYST',
  });
  const allowedRoles = ROLES.filter((r) => (ROLE_RANK[r] ?? 0) <= (ROLE_RANK[myRole] ?? 0));
  const myRank = ROLE_RANK[myRole] ?? 0;

  async function createMember(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const { error: apiError, response } = await api.POST('/api/v1/members', { body: form });
      if (apiError) {
        const failure = toApiFailure(apiError, response);
        setError(failureMessage(failure));
        return;
      }
      toast({
        title: 'Member added',
        description: `${form.email} can now sign in with the temporary password.`,
        variant: 'success',
      });
      setOpen(false);
      setForm({ email: '', display_name: '', password: '', role: 'ANALYST' });
      router.refresh();
    } catch {
      setError('Could not reach the DataSentinel API.');
    } finally {
      setBusy(false);
    }
  }

  async function changeRole(userId: string, role: string) {
    setRoleBusy(userId);
    try {
      const { error, response } = await api.PATCH('/api/v1/members/{user_id}', {
        params: { path: { user_id: userId } },
        body: { role },
      });
      if (error) {
        const failure = toApiFailure(error, response);
        toast({
          title: 'Could not change role',
          description: failureMessage(failure),
          variant: 'error',
        });
        return;
      }
      toast({
        title: 'Role updated',
        description: `Member role is now ${role}.`,
        variant: 'success',
      });
      router.refresh();
    } catch {
      toast({
        title: 'Could not change role',
        description: 'Could not reach the DataSentinel API.',
        variant: 'error',
      });
    } finally {
      setRoleBusy(null);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-[15px] font-semibold text-ink">Members</h2>
          <p className="text-[13px] text-muted">
            Roles are enforced server-side on every request. The last OWNER cannot be demoted.
          </p>
        </div>
        {canWrite ? (
          <Button
            size="sm"
            onClick={() => {
              setError(null);
              setOpen(true);
            }}
          >
            <UserPlus /> Add member
          </Button>
        ) : null}
      </div>
      <TableWrap>
        <Table className="min-w-[760px]">
          <THead>
            <tr>
              <TH>Member</TH>
              <TH>Email</TH>
              <TH>Role</TH>
              <TH>Member since</TH>
            </tr>
          </THead>
          <TBody>
            {members.map((member) => {
              const targetRank = ROLE_RANK[member.role] ?? 0;
              const canEdit =
                canWrite &&
                (myRank > targetRank || (myRank === targetRank && member.role !== 'OWNER')) &&
                member.role !== 'OWNER';
              return (
                <tr key={member.user_id} className="hover:bg-paper/70">
                  <TD>
                    <div className="flex items-center gap-2.5">
                      <span className="flex size-7 items-center justify-center rounded-full bg-ink text-[10px] font-semibold uppercase text-white">
                        {member.display_name.slice(0, 2)}
                      </span>
                      <div>
                        <div className="font-medium text-ink">
                          {member.display_name}
                          {member.user_id === currentUserId ? (
                            <span className="ml-1.5 text-[11px] font-normal text-muted">(you)</span>
                          ) : null}
                        </div>
                        <div className="font-mono text-[10.5px] text-muted">
                          {shortId(member.user_id, 12)}
                        </div>
                      </div>
                    </div>
                  </TD>
                  <TD>
                    <span className="text-[12.5px] text-ink-soft">{member.email}</span>
                  </TD>
                  <TD>
                    {canEdit ? (
                      <Select
                        aria-label={`Role for ${member.email}`}
                        value={member.role}
                        disabled={roleBusy === member.user_id}
                        onChange={(e) => void changeRole(member.user_id, e.target.value)}
                        className="h-8 w-[165px] font-mono text-[12px]"
                      >
                        {allowedRoles.map((role) => (
                          <option key={role} value={role}>
                            {role}
                          </option>
                        ))}
                      </Select>
                    ) : (
                      <Badge variant="outline" className="font-mono">
                        {member.role}
                      </Badge>
                    )}
                  </TD>
                  <TD>
                    <span className="font-mono text-[12px] text-ink-soft">
                      {formatDateTime(member.created_at)}
                    </span>
                  </TD>
                </tr>
              );
            })}
          </TBody>
        </Table>
      </TableWrap>
      <p className="text-[12px] text-muted">
        Showing {members.length} member{members.length === 1 ? '' : 's'}.
      </p>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Add a member</DialogTitle>
            <DialogDescription>
              Create an account in this workspace. Share the initial password through a secure
              channel; the member can sign in immediately.
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={createMember} className="grid gap-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Full name" htmlFor="member-name">
                <Input
                  id="member-name"
                  required
                  maxLength={120}
                  value={form.display_name}
                  onChange={(e) => setForm({ ...form, display_name: e.target.value })}
                />
              </Field>
              <Field label="Email" htmlFor="member-email">
                <Input
                  id="member-email"
                  type="email"
                  required
                  maxLength={254}
                  value={form.email}
                  onChange={(e) => setForm({ ...form, email: e.target.value })}
                />
              </Field>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field
                label="Temporary password"
                htmlFor="member-password"
                hint="At least 8 characters."
              >
                <Input
                  id="member-password"
                  type="password"
                  required
                  minLength={8}
                  autoComplete="new-password"
                  value={form.password}
                  onChange={(e) => setForm({ ...form, password: e.target.value })}
                />
              </Field>
              <Field label="Role" htmlFor="member-role" hint={ROLE_HINTS[form.role]}>
                <Select
                  id="member-role"
                  value={form.role}
                  onChange={(e) => setForm({ ...form, role: e.target.value })}
                >
                  {allowedRoles.map((role) => (
                    <option key={role} value={role}>
                      {role}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
            {error ? (
              <p className="rounded-lg border border-[#efc0ba] bg-danger-soft px-3 py-2 text-[12.5px] text-danger">
                {error}
              </p>
            ) : null}
            <DialogFooter>
              <Button type="button" variant="outline" size="sm" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" size="sm" disabled={busy}>
                {busy ? <Loader2 className="animate-spin" /> : <UserPlus />} Add member
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
