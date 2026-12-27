'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { Loader2, PencilLine, Save } from 'lucide-react';
import { useToast } from '@/components/toast';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Field, Input, Textarea } from '@/components/ui/input';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';
import type { AssetOut } from '@/lib/api/types';

export function AssetMetadataForm({
  asset,
}: {
  asset: Pick<AssetOut, 'id' | 'qualified_name' | 'owner' | 'tags' | 'description'>;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const [open, setOpen] = React.useState(false);
  const [owner, setOwner] = React.useState(asset.owner ?? '');
  const [tags, setTags] = React.useState(asset.tags.join(', '));
  const [description, setDescription] = React.useState(asset.description ?? '');
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  function onOpenChange(next: boolean) {
    setOpen(next);
    if (next) {
      setOwner(asset.owner ?? '');
      setTags(asset.tags.join(', '));
      setDescription(asset.description ?? '');
      setError(null);
    }
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    const cleanedTags = tags
      .split(',')
      .map((tag) => tag.trim())
      .filter(Boolean);
    setBusy(true);
    try {
      const {
        data,
        error: apiError,
        response,
      } = await api.PATCH('/api/v1/assets/{asset_id}', {
        params: { path: { asset_id: asset.id } },
        body: {
          owner: owner.trim() || null,
          tags: cleanedTags,
          description: description.trim() || null,
        },
      });
      if (apiError || !data) {
        const failure = toApiFailure(apiError, response);
        setError(failureMessage(failure));
        return;
      }
      setOpen(false);
      toast({
        title: 'Asset metadata updated',
        description: `${data.qualified_name} metadata was saved.`,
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
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm">
          <PencilLine /> Edit metadata
        </Button>
      </DialogTrigger>
      <DialogContent>
        <form onSubmit={submit} className="grid gap-4">
          <DialogHeader>
            <DialogTitle>Edit asset metadata</DialogTitle>
            <DialogDescription>
              Ownership, tags and description for{' '}
              <span className="font-mono">{asset.qualified_name}</span>. These are catalogue
              metadata only; raw rows are never stored.
            </DialogDescription>
          </DialogHeader>
          <Field
            label="Owner"
            htmlFor="asset-owner"
            hint="Team or person responsible (1–128 chars). Leave blank to clear."
          >
            <Input
              id="asset-owner"
              maxLength={128}
              placeholder="e.g. data-platform"
              value={owner}
              onChange={(e) => setOwner(e.target.value)}
            />
          </Field>
          <Field
            label="Tags"
            htmlFor="asset-tags"
            hint="Comma-separated labels (up to 32 tags, 1–64 characters each). Clear to remove all tags."
          >
            <Input
              id="asset-tags"
              placeholder="e.g. finance, critical"
              value={tags}
              onChange={(e) => setTags(e.target.value)}
            />
          </Field>
          <Field
            label="Description"
            htmlFor="asset-description"
            hint="Up to 2000 characters. Leave blank to clear."
          >
            <Textarea
              id="asset-description"
              rows={3}
              maxLength={2000}
              placeholder="What this asset contains and who relies on it…"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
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
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={busy}>
              {busy ? <Loader2 className="animate-spin" /> : <Save />} Save metadata
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
