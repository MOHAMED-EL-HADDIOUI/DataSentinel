'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { Check, Copy, Loader2, MailPlus, Trash2 } from 'lucide-react';
import { useToast } from '@/components/toast';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Field, Input, Select } from '@/components/ui/input';
import { TBody, TD, TH, THead, Table, TableWrap } from '@/components/ui/table';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';
import type { InvitationOut } from '@/lib/api/types';
import { formatDateTime } from '@/lib/format';

const ROLES = ['OWNER', 'ADMIN', 'DATA_ENGINEER', 'ANALYST', 'VIEWER'] as const;
const ROLE_RANK: Record<string, number> = {
  OWNER: 5,
  ADMIN: 4,
  DATA_ENGINEER: 3,
  ANALYST: 2,
  VIEWER: 1,
};

function invitationStatus(invitation: InvitationOut): {
  label: string;
  variant: 'ok' | 'warn' | 'neutral' | 'danger';
} {
  if (invitation.accepted_at) return { label: 'Accepted', variant: 'ok' };
  if (invitation.revoked_at) return { label: 'Revoked', variant: 'neutral' };
  if (new Date(invitation.expires_at).getTime() < Date.now())
    return { label: 'Expired', variant: 'danger' };
  return { label: 'Pending', variant: 'warn' };
}

export function InvitationsManager({
  invitations,
  canWrite,
  myRole,
}: {
  invitations: InvitationOut[];
  canWrite: boolean;
  myRole: string;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const [email, setEmail] = React.useState('');
  const [role, setRole] = React.useState<string>('ANALYST');
  const [days, setDays] = React.useState('7');
  const [busy, setBusy] = React.useState(false);
  const [rowBusy, setRowBusy] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [createdLink, setCreatedLink] = React.useState<string | null>(null);
  const [copied, setCopied] = React.useState(false);
  const allowedRoles = ROLES.filter((r) => (ROLE_RANK[r] ?? 0) <= (ROLE_RANK[myRole] ?? 0));

  async function createInvitation(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setCreatedLink(null);
    try {
      const {
        data,
        error: apiError,
        response,
      } = await api.POST('/api/v1/invitations', {
        body: {
          email: email.trim(),
          role,
          expires_in_days: Number(days) || 7,
        },
      });
      if (apiError || !data) {
        const failure = toApiFailure(apiError, response);
        setError(failureMessage(failure));
        return;
      }
      const link = `${window.location.origin}/accept-invite?token=${data.token}`;
      setCreatedLink(link);
      setEmail('');
      toast({
        title: 'Invitation created',
        description: data.email_sent
          ? 'The invitation email was sent.'
          : 'Share the one-time link below (SMTP is not configured, so no email was sent).',
        variant: 'success',
      });
      router.refresh();
    } catch {
      setError('Could not reach the DataSentinel API.');
    } finally {
      setBusy(false);
    }
  }

  async function copyLink() {
    if (!createdLink) return;
    try {
      await navigator.clipboard.writeText(createdLink);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setError('Could not copy the link automatically; select and copy it manually.');
    }
  }

  async function revokeInvitation(invitation: InvitationOut) {
    setRowBusy(invitation.id);
    try {
      const { error: apiError, response } = await api.DELETE(
        '/api/v1/invitations/{invitation_id}',
        {
          params: { path: { invitation_id: invitation.id } },
        },
      );
      if (apiError) {
        const failure = toApiFailure(apiError, response);
        toast({
          title: 'Could not revoke invitation',
          description: failureMessage(failure),
          variant: 'error',
        });
        return;
      }
      toast({ title: 'Invitation revoked', variant: 'success' });
      router.refresh();
    } catch {
      toast({
        title: 'Could not revoke invitation',
        description: 'Could not reach the DataSentinel API.',
        variant: 'error',
      });
    } finally {
      setRowBusy(null);
    }
  }

  return (
    <div className="mt-8 space-y-4">
      <div>
        <h3 className="text-[15px] font-semibold text-ink">Pending invitations</h3>
        <p className="text-[13px] text-muted">
          Invite by email: the recipient sets their own password. Tokens are shown once, stored
          hashed, and expire after the chosen window.
        </p>
      </div>
      {canWrite ? (
        <form
          onSubmit={createInvitation}
          className="grid gap-3 rounded-xl border border-line bg-surface/60 p-4 sm:grid-cols-[1fr_180px_120px_auto] sm:items-end"
        >
          <Field label="Email" htmlFor="invite-email">
            <Input
              id="invite-email"
              required
              type="email"
              placeholder="new.teammate@example.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </Field>
          <Field label="Role" htmlFor="invite-role">
            <Select id="invite-role" value={role} onChange={(e) => setRole(e.target.value)}>
              {allowedRoles.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Expires (days)" htmlFor="invite-days">
            <Input
              id="invite-days"
              type="number"
              min={1}
              max={30}
              value={days}
              onChange={(e) => setDays(e.target.value)}
            />
          </Field>
          <Button type="submit" size="sm" disabled={busy || !email.trim()}>
            {busy ? <Loader2 className="animate-spin" /> : <MailPlus />} Send invitation
          </Button>
        </form>
      ) : null}
      {createdLink ? (
        <div className="rounded-xl border border-[#b9e0d9] bg-ok-soft px-4 py-3">
          <p className="text-[12.5px] font-medium text-ok">
            Share this one-time link now — it will not be shown again:
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <Input
              id="invitation-link"
              readOnly
              value={createdLink}
              className="min-w-0 flex-1 font-mono text-[12px]"
            />
            <Button type="button" variant="outline" size="sm" onClick={() => void copyLink()}>
              {copied ? <Check /> : <Copy />} {copied ? 'Copied' : 'Copy link'}
            </Button>
          </div>
        </div>
      ) : null}
      {error ? (
        <p className="rounded-lg border border-[#efc0ba] bg-danger-soft px-3 py-2 text-[12.5px] text-danger">
          {error}
        </p>
      ) : null}
      {invitations.length === 0 ? (
        <p className="rounded-xl border border-dashed border-line-strong bg-surface/60 px-5 py-6 text-center text-[13px] text-muted">
          No invitations yet. Invited users set their own password when they accept.
        </p>
      ) : (
        <TableWrap>
          <Table className="min-w-[760px]">
            <THead>
              <tr>
                <TH>Email</TH>
                <TH>Role</TH>
                <TH>Status</TH>
                <TH>Expires</TH>
                <TH>Created</TH>
                <TH className="text-right">Actions</TH>
              </tr>
            </THead>
            <TBody>
              {invitations.map((invitation) => {
                const status = invitationStatus(invitation);
                const pending = status.label === 'Pending';
                return (
                  <tr key={invitation.id} className="hover:bg-paper/70">
                    <TD className="font-medium text-ink">{invitation.email}</TD>
                    <TD>
                      <Badge variant="outline" className="font-mono">
                        {invitation.role}
                      </Badge>
                    </TD>
                    <TD>
                      <Badge variant={status.variant} size="sm">
                        {status.label}
                      </Badge>
                    </TD>
                    <TD className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
                      {formatDateTime(invitation.expires_at)}
                    </TD>
                    <TD className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
                      {formatDateTime(invitation.created_at)}
                    </TD>
                    <TD className="text-right">
                      {canWrite && pending ? (
                        <Button
                          variant="destructive-outline"
                          size="sm"
                          onClick={() => void revokeInvitation(invitation)}
                          disabled={rowBusy === invitation.id}
                        >
                          {rowBusy === invitation.id ? (
                            <Loader2 className="animate-spin" />
                          ) : (
                            <Trash2 />
                          )}{' '}
                          Revoke
                        </Button>
                      ) : null}
                    </TD>
                  </tr>
                );
              })}
            </TBody>
          </Table>
        </TableWrap>
      )}
    </div>
  );
}
