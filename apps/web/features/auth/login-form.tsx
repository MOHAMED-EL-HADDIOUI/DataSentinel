'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { ArrowRight, Loader2, ShieldCheck } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Field, Input } from '@/components/ui/input';
import { api, failureMessage, toApiFailure, type ApiFailure } from '@/lib/api/client';

export function LoginForm() {
  const router = useRouter();
  const [email, setEmail] = React.useState('');
  const [password, setPassword] = React.useState('');
  const [orgSlug, setOrgSlug] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const [failure, setFailure] = React.useState<ApiFailure | null>(null);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setFailure(null);
    try {
      const { error, response } = await api.POST('/api/v1/auth/login', {
        body: { email, password, organization_slug: orgSlug.trim() || null },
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
          Welcome back
        </div>
        <h1 className="text-2xl font-semibold tracking-tight">Sign in to your workspace</h1>
        <p className="text-sm leading-relaxed text-muted">
          Use your DataSentinel account to inspect assets, contracts, runs and incidents.
        </p>
      </div>
      <form onSubmit={onSubmit} className="mt-7 space-y-4">
        <Field label="Email" htmlFor="email">
          <Input
            id="email"
            name="email"
            type="email"
            autoComplete="email"
            required
            placeholder="you@company.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </Field>
        <Field label="Password" htmlFor="password">
          <Input
            id="password"
            name="password"
            type="password"
            autoComplete="current-password"
            required
            placeholder="••••••••••••"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </Field>
        <details className="group rounded-lg border border-line bg-surface px-3.5 py-2.5">
          <summary className="cursor-pointer list-none text-[13px] font-medium text-ink-soft marker:hidden">
            Signing into a specific workspace?
          </summary>
          <div className="pt-3">
            <Field
              label="Workspace slug"
              htmlFor="org"
              hint="Optional. Leave empty to use your default workspace."
            >
              <Input
                id="org"
                name="organization_slug"
                placeholder="e.g. datasentinel-demo"
                value={orgSlug}
                onChange={(e) => setOrgSlug(e.target.value)}
              />
            </Field>
          </div>
        </details>
        {failure ? (
          <div
            role="alert"
            className="rounded-lg border border-[#efc0ba] bg-danger-soft px-3.5 py-2.5 text-[13px] leading-relaxed text-danger"
          >
            {failure.code === 'invalid_credentials'
              ? 'Invalid email or password.'
              : failureMessage(failure)}
          </div>
        ) : null}
        <Button type="submit" size="lg" className="w-full" disabled={busy}>
          {busy ? <Loader2 className="animate-spin" /> : null}
          Sign in
          {!busy ? <ArrowRight /> : null}
        </Button>
      </form>
      <p className="mt-6 text-[13px] leading-relaxed text-muted">
        Setting up a new instance? Open <span className="font-mono text-ink-soft">/setup</span> to
        create the first workspace owner.
      </p>
    </div>
  );
}
