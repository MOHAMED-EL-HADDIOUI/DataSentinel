'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { ArrowRight, Loader2, ShieldCheck } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Field, Input } from '@/components/ui/input';
import { api, failureMessage, toApiFailure, type ApiFailure } from '@/lib/api/client';

export function AcceptInviteForm({ token }: { token: string }) {
  const router = useRouter();
  const [displayName, setDisplayName] = React.useState('');
  const [password, setPassword] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const [failure, setFailure] = React.useState<ApiFailure | null>(null);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setFailure(null);
    try {
      const { error, response } = await api.POST('/api/v1/invitations/accept', {
        body: {
          token,
          display_name: displayName.trim() || null,
          password: password || null,
        },
      });
      if (error) {
        setFailure(toApiFailure(error, response));
        return;
      }
      router.push('/overview');
      router.refresh();
    } catch {
      setFailure({
        code: 'network_error',
        message: 'Could not reach the DataSentinel API. Is it running?',
        status: 0,
        fieldErrors: [],
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="animate-fade-in">
      <div className="mb-8 flex items-center gap-2.5 lg:hidden">
        <span className="flex size-9 items-center justify-center rounded-xl bg-brand text-white">
          <ShieldCheck className="size-5" />
        </span>
        <span className="text-[15px] font-semibold tracking-tight">DataSentinel</span>
      </div>
      <h1 className="text-2xl font-semibold tracking-tight">Accept your invitation</h1>
      <p className="mt-2 text-sm leading-relaxed text-muted">
        You were invited to a DataSentinel workspace. If you already have an account with the
        invited email address, sign in first, then open this link again — your session will join the
        workspace. Otherwise set your display name and password to create your account.
      </p>
      {!token ? (
        <p
          className="mt-5 rounded-lg border border-[#efc0ba] bg-danger-soft px-3 py-2 text-[13px] text-danger"
          role="alert"
        >
          This invitation link is missing its token. Ask the workspace owner to resend it.
        </p>
      ) : (
        <form onSubmit={onSubmit} className="mt-6 space-y-4">
          <Field
            label="Display name"
            htmlFor="display-name"
            hint="Required only for a new account."
          >
            <Input
              id="display-name"
              autoComplete="name"
              placeholder="Alex Rivera"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
            />
          </Field>
          <Field
            label="Password"
            htmlFor="password"
            hint="Required only for a new account (minimum 8 characters)."
          >
            <Input
              id="password"
              type="password"
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </Field>
          {failure ? (
            <p
              className="rounded-lg border border-[#efc0ba] bg-danger-soft px-3 py-2 text-[13px] text-danger"
              role="alert"
            >
              {failureMessage(failure)}
            </p>
          ) : null}
          <Button type="submit" className="w-full" disabled={busy}>
            {busy ? <Loader2 className="animate-spin" /> : null} Accept invitation <ArrowRight />
          </Button>
        </form>
      )}
    </div>
  );
}
