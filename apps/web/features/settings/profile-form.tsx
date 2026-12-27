'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { Loader2, Save } from 'lucide-react';
import { useToast } from '@/components/toast';
import { Button } from '@/components/ui/button';
import { Field, Input } from '@/components/ui/input';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';

export function ProfileForm({ initialDisplayName }: { initialDisplayName: string }) {
  const router = useRouter();
  const { toast } = useToast();
  const [displayName, setDisplayName] = React.useState(initialDisplayName);
  const [saved, setSaved] = React.useState(initialDisplayName);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    const trimmed = displayName.trim();
    if (!trimmed) {
      setError('Display name is required.');
      return;
    }
    setBusy(true);
    try {
      const {
        data,
        error: apiError,
        response,
      } = await api.PATCH('/api/v1/auth/me', {
        body: { display_name: trimmed },
      });
      if (apiError || !data) {
        const failure = toApiFailure(apiError, response);
        setError(failureMessage(failure));
        return;
      }
      setDisplayName(data.display_name);
      setSaved(data.display_name);
      toast({
        title: 'Display name updated',
        description: 'Your new name is visible to members of your workspaces.',
        variant: 'success',
      });
      router.refresh();
    } catch {
      setError('Could not reach the DataSentinel API.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <Field
        label="Display name"
        htmlFor="profile-display-name"
        hint="Shown to workspace members and in audit metadata (1–120 characters)."
      >
        <Input
          id="profile-display-name"
          required
          maxLength={120}
          autoComplete="name"
          value={displayName}
          onChange={(e) => setDisplayName(e.target.value)}
        />
      </Field>
      {error ? (
        <p
          role="alert"
          className="rounded-lg border border-[#efc0ba] bg-danger-soft px-3 py-2 text-[12.5px] text-danger"
        >
          {error}
        </p>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" size="sm" disabled={busy || displayName.trim() === saved}>
          {busy ? <Loader2 className="animate-spin" /> : <Save />} Save display name
        </Button>
        <span className="text-[12px] text-muted">
          Changing your display name does not affect your email or sign-in password.
        </span>
      </div>
    </form>
  );
}
