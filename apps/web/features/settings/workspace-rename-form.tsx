'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { Loader2, Save } from 'lucide-react';
import { useToast } from '@/components/toast';
import { Button } from '@/components/ui/button';
import { Field, Input } from '@/components/ui/input';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';

export function WorkspaceRenameForm({
  initialName,
  slug,
  canWrite,
}: {
  initialName: string;
  slug: string;
  canWrite: boolean;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const [name, setName] = React.useState(initialName);
  const [saved, setSaved] = React.useState(initialName);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  if (!canWrite) {
    return (
      <p className="text-[13px] text-muted">
        Only a workspace OWNER can rename this workspace. Current name:{' '}
        <span className="font-medium text-ink">{initialName}</span> (
        <span className="font-mono">{slug}</span>).
      </p>
    );
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    const trimmed = name.trim();
    if (!trimmed) {
      setError('Workspace name is required.');
      return;
    }
    setBusy(true);
    try {
      const {
        data,
        error: apiError,
        response,
      } = await api.PATCH('/api/v1/workspace', {
        body: { name: trimmed },
      });
      if (apiError || !data) {
        const failure = toApiFailure(apiError, response);
        setError(failureMessage(failure));
        return;
      }
      setName(data.name);
      setSaved(data.name);
      toast({
        title: 'Workspace renamed',
        description: `This workspace is now called “${data.name}”. Its slug ${data.slug} is unchanged.`,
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
        label="Workspace name"
        htmlFor="workspace-name"
        hint={`Shown across the dashboard and in exports. The URL slug ${slug} stays unchanged (1–120 characters).`}
      >
        <Input
          id="workspace-name"
          required
          maxLength={120}
          value={name}
          onChange={(e) => setName(e.target.value)}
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
        <Button type="submit" size="sm" disabled={busy || name.trim() === saved}>
          {busy ? <Loader2 className="animate-spin" /> : <Save />} Save workspace name
        </Button>
        <span className="text-[12px] text-muted">
          Renaming a workspace does not change its members, data, or audit history.
        </span>
      </div>
    </form>
  );
}
