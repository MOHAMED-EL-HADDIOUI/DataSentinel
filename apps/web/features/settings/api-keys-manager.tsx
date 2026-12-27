'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { KeyRound, Loader2, Plus, ShieldAlert, Trash2 } from 'lucide-react';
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
import type { ApiKeyOut } from '@/lib/api/types';
import { formatDateTime } from '@/lib/format';

const ROLES = ['OWNER', 'ADMIN', 'DATA_ENGINEER', 'ANALYST', 'VIEWER'] as const;
const ROLE_RANK: Record<string, number> = {
  OWNER: 5,
  ADMIN: 4,
  DATA_ENGINEER: 3,
  ANALYST: 2,
  VIEWER: 1,
};

export function ApiKeysManager({
  keys,
  scopes,
  myRole,
  canWrite,
}: {
  keys: ApiKeyOut[];
  scopes: string[];
  myRole: string;
  canWrite: boolean;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const [open, setOpen] = React.useState(false);
  const [name, setName] = React.useState('');
  const [role, setRole] = React.useState<string>(myRole === 'OWNER' ? 'DATA_ENGINEER' : myRole);
  const [fullAccess, setFullAccess] = React.useState(true);
  const [selectedScopes, setSelectedScopes] = React.useState<string[]>([]);
  const [expires, setExpires] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const [revoking, setRevoking] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const [createdSecret, setCreatedSecret] = React.useState<{
    name: string;
    secret: string;
    prefix: string;
  } | null>(null);
  const allowedRoles = ROLES.filter((r) => (ROLE_RANK[r] ?? 0) <= (ROLE_RANK[myRole] ?? 0));

  async function createKey(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!fullAccess && selectedScopes.length === 0) {
      setError('Select at least one scope, or enable full access within the role.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const {
        data,
        error: apiError,
        response,
      } = await api.POST('/api/v1/api-keys', {
        body: {
          name: name.trim(),
          role,
          scopes: fullAccess ? ['*'] : selectedScopes,
          expires_in_days: expires.trim() ? Number(expires) : null,
        },
      });
      if (apiError || !data) {
        const failure = toApiFailure(apiError, response);
        setError(failureMessage(failure));
        return;
      }
      setCreatedSecret({ name: data.name, secret: data.secret, prefix: data.key_prefix });
      setOpen(false);
      setName('');
      setExpires('');
      router.refresh();
    } catch {
      setError('Could not reach the DataSentinel API.');
    } finally {
      setBusy(false);
    }
  }

  async function revoke(key: ApiKeyOut) {
    setRevoking(key.id);
    try {
      const { error, response } = await api.DELETE('/api/v1/api-keys/{key_id}', {
        params: { path: { key_id: key.id } },
      });
      if (error) {
        const failure = toApiFailure(error, response);
        toast({
          title: 'Could not revoke key',
          description: failureMessage(failure),
          variant: 'error',
        });
        return;
      }
      toast({
        title: 'API key revoked',
        description: `${key.name} can no longer authenticate.`,
        variant: 'success',
      });
      router.refresh();
    } catch {
      toast({
        title: 'Could not revoke key',
        description: 'Could not reach the DataSentinel API.',
        variant: 'error',
      });
    } finally {
      setRevoking(null);
    }
  }

  function toggleScope(scope: string) {
    setSelectedScopes((current) =>
      current.includes(scope) ? current.filter((s) => s !== scope) : [...current, scope],
    );
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-[15px] font-semibold text-ink">API keys</h2>
          <p className="text-[13px] text-muted">
            Keys are hashed with SHA-256 at rest and shown once on creation. Scopes further restrict
            the key’s role.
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
            <Plus /> Create API key
          </Button>
        ) : null}
      </div>

      {createdSecret ? (
        <div className="rounded-xl border border-[#b9e0d9] bg-ok-soft p-4">
          <div className="flex items-start gap-3">
            <KeyRound className="mt-0.5 size-4 shrink-0 text-ok" />
            <div className="min-w-0 flex-1 space-y-2">
              <div className="text-[13.5px] font-semibold text-ok">
                Copy “{createdSecret.name}” now — it will not be shown again
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <code
                  aria-label="API key secret"
                  className="scrollbar-thin block max-w-full flex-1 overflow-x-auto rounded-lg border border-line bg-paper px-3 py-2 font-mono text-[12px] text-ink"
                >
                  {createdSecret.secret}
                </code>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => void navigator.clipboard.writeText(createdSecret.secret)}
                >
                  Copy key
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setCreatedSecret(null)}>
                  Dismiss
                </Button>
              </div>
              <p className="text-[12px] text-ink-soft">
                Use it as{' '}
                <span className="font-mono">Authorization: Bearer {createdSecret.prefix}…</span> or
                with <span className="font-mono">datasentinel --api-key</span> /{' '}
                <span className="font-mono">DATASENTINEL_API_KEY</span>.
              </p>
            </div>
          </div>
        </div>
      ) : null}

      {keys.length === 0 ? (
        <div className="rounded-xl border border-dashed border-line-strong bg-surface/60 px-5 py-8 text-center">
          <div className="text-sm font-semibold text-ink">No API keys yet</div>
          <p className="mx-auto mt-1 max-w-lg text-[13px] leading-relaxed text-muted">
            Create a scoped key for CI pipelines, the CLI or OpenLineage producers. Keys inherit a
            role no higher than yours and can be revoked at any time.
          </p>
        </div>
      ) : (
        <TableWrap>
          <Table className="min-w-[860px]">
            <THead>
              <tr>
                <TH>Name</TH>
                <TH>Prefix</TH>
                <TH>Role</TH>
                <TH>Scopes</TH>
                <TH>Created</TH>
                <TH>Last used</TH>
                <TH>Expires</TH>
                <TH>Status</TH>
                <TH className="text-right">Actions</TH>
              </tr>
            </THead>
            <TBody>
              {keys.map((key) => {
                const revoked = Boolean(key.revoked_at);
                return (
                  <tr key={key.id} className="hover:bg-paper/70">
                    <TD>
                      <span className="font-medium text-ink">{key.name}</span>
                    </TD>
                    <TD>
                      <span className="font-mono text-[12px] text-ink-soft">{key.key_prefix}…</span>
                    </TD>
                    <TD>
                      <Badge variant="outline" className="font-mono">
                        {key.role}
                      </Badge>
                    </TD>
                    <TD>
                      <div className="flex max-w-[220px] flex-wrap gap-1">
                        {key.scopes.includes('*') ? (
                          <Badge variant="brand" size="sm">
                            * (full within role)
                          </Badge>
                        ) : (
                          key.scopes.slice(0, 3).map((scope) => (
                            <Badge
                              key={scope}
                              variant="neutral"
                              size="sm"
                              className="font-mono font-normal"
                            >
                              {scope}
                            </Badge>
                          ))
                        )}
                        {!key.scopes.includes('*') && key.scopes.length > 3 ? (
                          <span className="text-[11px] text-muted">+{key.scopes.length - 3}</span>
                        ) : null}
                      </div>
                    </TD>
                    <TD>
                      <span className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
                        {formatDateTime(key.created_at)}
                      </span>
                    </TD>
                    <TD>
                      <span className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
                        {key.last_used_at ? formatDateTime(key.last_used_at) : 'Never'}
                      </span>
                    </TD>
                    <TD>
                      <span className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
                        {key.expires_at ? formatDateTime(key.expires_at) : 'No expiry'}
                      </span>
                    </TD>
                    <TD>
                      {revoked ? (
                        <Badge variant="neutral" size="sm">
                          Revoked
                        </Badge>
                      ) : (
                        <Badge variant="ok" size="sm">
                          Active
                        </Badge>
                      )}
                    </TD>
                    <TD className="text-right">
                      {canWrite && !revoked ? (
                        <Button
                          variant="destructive-outline"
                          size="sm"
                          onClick={() => void revoke(key)}
                          disabled={revoking === key.id}
                        >
                          {revoking === key.id ? <Loader2 className="animate-spin" /> : <Trash2 />}{' '}
                          Revoke
                        </Button>
                      ) : (
                        <span className="text-[12px] text-muted">—</span>
                      )}
                    </TD>
                  </tr>
                );
              })}
            </TBody>
          </Table>
        </TableWrap>
      )}

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-xl">
          <DialogHeader>
            <DialogTitle>Create API key</DialogTitle>
            <DialogDescription>
              A key is bound to this workspace and limited by its role and scopes. The secret is
              displayed exactly once.
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={createKey} className="grid gap-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Name" htmlFor="key-name">
                <Input
                  id="key-name"
                  required
                  maxLength={120}
                  placeholder="e.g. github-actions"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </Field>
              <Field label="Role" htmlFor="key-role" hint="Cannot exceed your own role.">
                <Select id="key-role" value={role} onChange={(e) => setRole(e.target.value)}>
                  {allowedRoles.map((r) => (
                    <option key={r} value={r}>
                      {r}
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
            <Field
              label="Expires in (days)"
              htmlFor="key-expiry"
              hint="Optional. Leave empty for a non-expiring key (revoke manually when no longer needed)."
            >
              <Input
                id="key-expiry"
                type="number"
                min={1}
                max={3650}
                placeholder="e.g. 90"
                value={expires}
                onChange={(e) => setExpires(e.target.value)}
              />
            </Field>
            <div className="rounded-lg border border-line bg-paper px-3.5 py-3">
              <label className="flex items-center gap-2 text-[13px] font-medium text-ink">
                <input
                  type="checkbox"
                  checked={fullAccess}
                  onChange={(e) => setFullAccess(e.target.checked)}
                  className="size-4 accent-[#0f766e]"
                />
                Full access within the selected role (*)
              </label>
              {!fullAccess ? (
                <div className="mt-3 grid max-h-44 grid-cols-1 gap-1.5 overflow-y-auto sm:grid-cols-2">
                  {scopes.map((scope) => (
                    <label
                      key={scope}
                      className="flex items-center gap-2 rounded-md px-1.5 py-1 font-mono text-[11.5px] text-ink-soft hover:bg-surface"
                    >
                      <input
                        type="checkbox"
                        checked={selectedScopes.includes(scope)}
                        onChange={() => toggleScope(scope)}
                        className="size-3.5 accent-[#0f766e]"
                      />
                      {scope}
                    </label>
                  ))}
                </div>
              ) : (
                <p className="mt-1.5 text-xs leading-relaxed text-muted">
                  The key can use every permission granted to its role. Use custom scopes for
                  least-privilege CI keys.
                </p>
              )}
            </div>
            {error ? (
              <p className="flex items-start gap-1.5 rounded-lg border border-[#efc0ba] bg-danger-soft px-3 py-2 text-[12.5px] text-danger">
                <ShieldAlert className="mt-0.5 size-3.5 shrink-0" />
                {error}
              </p>
            ) : null}
            <DialogFooter>
              <Button type="button" variant="outline" size="sm" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" size="sm" disabled={busy}>
                {busy ? <Loader2 className="animate-spin" /> : <KeyRound />} Create key
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
