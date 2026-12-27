'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { ArrowRight, Loader2, ShieldCheck } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Field, Input } from '@/components/ui/input';
import { api, failureMessage, toApiFailure, type ApiFailure } from '@/lib/api/client';

export function SetupForm() {
  const router = useRouter();
  const [organizationName, setOrganizationName] = React.useState('');
  const [displayName, setDisplayName] = React.useState('');
  const [email, setEmail] = React.useState('');
  const [password, setPassword] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const [failure, setFailure] = React.useState<ApiFailure | null>(null);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (password.length < 8) {
      setFailure({
        code: 'weak_password',
        message: 'Password must be at least 8 characters long.',
        status: 0,
        fieldErrors: [],
      });
      return;
    }
    setBusy(true);
    setFailure(null);
    try {
      const { error, response } = await api.POST('/api/v1/auth/bootstrap', {
        body: {
          organization_name: organizationName,
          display_name: displayName,
          email,
          password,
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
      <div className="space-y-2">
        <div className="text-[11px] font-semibold uppercase tracking-[0.16em] text-brand">
          First run
        </div>
        <h1 className="text-2xl font-semibold tracking-tight">Create your workspace</h1>
        <p className="text-sm leading-relaxed text-muted">
          This instance is not bootstrapped yet. The first account becomes the workspace owner and
          can invite the rest of the team later.
        </p>
      </div>
      <form onSubmit={onSubmit} className="mt-7 space-y-4">
        <Field label="Workspace name" htmlFor="org-name">
          <Input
            id="org-name"
            name="organization_name"
            required
            maxLength={120}
            placeholder="e.g. Acme Data Platform"
            value={organizationName}
            onChange={(e) => setOrganizationName(e.target.value)}
          />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Your name" htmlFor="display-name">
            <Input
              id="display-name"
              name="display_name"
              required
              autoComplete="name"
              placeholder="Alex Rivera"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
            />
          </Field>
          <Field label="Email" htmlFor="email">
            <Input
              id="email"
              name="email"
              type="email"
              required
              autoComplete="email"
              placeholder="you@company.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </Field>
        </div>
        <Field
          label="Password"
          htmlFor="password"
          hint="At least 8 characters. Stored as a salted scrypt hash."
        >
          <Input
            id="password"
            name="password"
            type="password"
            required
            minLength={8}
            autoComplete="new-password"
            placeholder="••••••••••••"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </Field>
        {failure ? (
          <div
            role="alert"
            className="rounded-lg border border-[#efc0ba] bg-danger-soft px-3.5 py-2.5 text-[13px] leading-relaxed text-danger"
          >
            {failure.code === 'conflict'
              ? 'This instance has already been bootstrapped. Sign in instead.'
              : failureMessage(failure)}
          </div>
        ) : null}
        <Button type="submit" size="lg" className="w-full" disabled={busy}>
          {busy ? <Loader2 className="animate-spin" /> : null}
          Create workspace
          {!busy ? <ArrowRight /> : null}
        </Button>
      </form>
      <p className="mt-6 text-[13px] leading-relaxed text-muted">
        No credit card, no external services. After setup you can register data sources, discover
        assets and run contracts.
      </p>
    </div>
  );
}
