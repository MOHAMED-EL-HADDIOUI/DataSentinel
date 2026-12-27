'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { Building2, Loader2 } from 'lucide-react';
import { useToast } from '@/components/toast';
import { Button } from '@/components/ui/button';
import { Field, Input } from '@/components/ui/input';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';

export function CreateOrganizationForm() {
  const router = useRouter();
  const { toast } = useToast();
  const [name, setName] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const [createdSlug, setCreatedSlug] = React.useState<string | null>(null);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    try {
      const { data, error, response } = await api.POST('/api/v1/organizations', {
        body: { name: name.trim() },
      });
      if (error || !data) {
        const failure = toApiFailure(error, response);
        toast({
          title: 'Could not create workspace',
          description: failureMessage(failure),
          variant: 'error',
        });
        return;
      }
      setCreatedSlug(data.slug);
      setName('');
      toast({
        title: 'Workspace created',
        description: `You are its OWNER. Use Switch next to “${data.name}” to open it without signing out.`,
        variant: 'success',
      });
      router.refresh();
    } catch {
      toast({
        title: 'Could not create workspace',
        description: 'Could not reach the DataSentinel API.',
        variant: 'error',
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <Field
        label="New workspace name"
        htmlFor="new-org-name"
        hint="Creates a new organization where you are the owner. Switch workspaces from the list above or the sidebar without signing out."
      >
        <Input
          id="new-org-name"
          required
          maxLength={120}
          placeholder="e.g. Marketing Analytics"
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </Field>
      {createdSlug ? (
        <div className="rounded-lg border border-[#b9e0d9] bg-ok-soft px-3.5 py-2.5 text-[12.5px] leading-relaxed text-ok">
          Workspace created (<span className="font-mono font-semibold">{createdSlug}</span>). Use
          Switch next to it in the Workspaces list to activate it.
        </div>
      ) : null}
      <Button type="submit" size="sm" disabled={busy || !name.trim()}>
        {busy ? <Loader2 className="animate-spin" /> : <Building2 />} Create workspace
      </Button>
    </form>
  );
}
