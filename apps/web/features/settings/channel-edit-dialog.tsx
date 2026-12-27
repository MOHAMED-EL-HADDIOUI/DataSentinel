'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { Loader2, Save } from 'lucide-react';
import { useToast } from '@/components/toast';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Field, Input } from '@/components/ui/input';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';
import type { ChannelOut } from '@/lib/api/types';

export function ChannelEditDialog({
  channel,
  open,
  onOpenChange,
}: {
  channel: ChannelOut;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const cfg = channel.config_safe_json as Record<string, unknown>;
  const [name, setName] = React.useState(channel.name);
  const [url, setUrl] = React.useState(typeof cfg.url === 'string' ? cfg.url : '');
  const [recipients, setRecipients] = React.useState(
    Array.isArray(cfg.recipients) ? (cfg.recipients as unknown[]).map(String).join(', ') : '',
  );
  const [eventsUrl, setEventsUrl] = React.useState(
    typeof cfg.events_url === 'string' ? cfg.events_url : '',
  );
  const [secret, setSecret] = React.useState('');
  const [clearSecret, setClearSecret] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  const isEmail = channel.type === 'EMAIL';
  const isPagerDuty = channel.type === 'PAGERDUTY';
  const hasOptionalSecret =
    channel.type === 'WEBHOOK' || channel.type === 'SLACK' || channel.type === 'TEAMS';
  const urlLabel =
    channel.type === 'SLACK'
      ? 'Slack webhook URL'
      : channel.type === 'TEAMS'
        ? 'Microsoft Teams webhook URL'
        : 'Webhook URL';
  const secretLabel =
    channel.type === 'TEAMS'
      ? 'Action token (optional)'
      : isPagerDuty
        ? 'Routing key'
        : 'Signing secret (optional)';
  const secretKey =
    channel.type === 'TEAMS' ? 'action_token' : isPagerDuty ? 'routing_key' : 'signing_secret';

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (!name.trim()) {
      setError('Channel name is required.');
      return;
    }
    let config: Record<string, unknown>;
    if (isEmail) {
      config = {
        recipients: recipients
          .split(',')
          .map((recipient) => recipient.trim())
          .filter(Boolean),
      };
    } else if (isPagerDuty) {
      config = eventsUrl.trim() ? { events_url: eventsUrl.trim() } : {};
    } else {
      config = { url: url.trim() };
    }
    const body: {
      expected_version: number;
      name: string;
      config: Record<string, unknown>;
      secret?: Record<string, unknown> | null;
    } = { expected_version: channel.version, name: name.trim(), config };
    if (hasOptionalSecret) {
      if (clearSecret) {
        body.secret = null;
      } else if (secret.trim()) {
        body.secret = { [secretKey]: secret.trim() };
      }
    } else if (isPagerDuty && secret.trim()) {
      body.secret = { routing_key: secret.trim() };
    }

    setBusy(true);
    try {
      const {
        data,
        error: apiError,
        response,
      } = await api.PATCH('/api/v1/notification-channels/{channel_id}', {
        params: { path: { channel_id: channel.id } },
        body,
      });
      if (apiError || !data) {
        const failure = toApiFailure(apiError, response);
        setError(failureMessage(failure));
        return;
      }
      const secretNote =
        hasOptionalSecret && clearSecret
          ? ' The stored secret was removed.'
          : body.secret
            ? ' The stored secret was replaced.'
            : '';
      toast({
        title: 'Notification channel updated',
        description: `${data.name} was saved.${secretNote}`,
        variant: 'success',
      });
      onOpenChange(false);
      router.refresh();
    } catch {
      setError('Could not reach the DataSentinel API.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <form onSubmit={submit} className="grid gap-4">
          <DialogHeader>
            <DialogTitle>Edit notification channel</DialogTitle>
            <DialogDescription>
              Update this {channel.type} channel’s name and destination. Channel type is immutable;
              create a new channel to switch providers.
            </DialogDescription>
          </DialogHeader>
          <Field
            label="Name"
            htmlFor="edit-channel-name"
            hint="Shown in channel lists and delivery history (1–120 characters)."
          >
            <Input
              id="edit-channel-name"
              required
              maxLength={120}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </Field>
          {isEmail ? (
            <Field
              label="Recipients"
              htmlFor="edit-channel-recipients"
              hint="Comma-separated email addresses (up to 20). Replaces the current recipient list; email channels do not accept secrets."
            >
              <Input
                id="edit-channel-recipients"
                required
                placeholder="oncall@example.com, data-team@example.com"
                value={recipients}
                onChange={(e) => setRecipients(e.target.value)}
              />
            </Field>
          ) : isPagerDuty ? (
            <>
              <Field
                label={secretLabel}
                htmlFor="edit-channel-secret"
                hint="Leave blank to keep the current encrypted key. Enter a new key to rotate it; routing keys are never returned."
              >
                <Input
                  id="edit-channel-secret"
                  type="password"
                  autoComplete="new-password"
                  placeholder="Leave blank to keep current key"
                  value={secret}
                  onChange={(e) => setSecret(e.target.value)}
                />
              </Field>
              <Field
                label="Events API URL (optional)"
                htmlFor="edit-channel-events-url"
                hint="Leave blank to use the default PagerDuty Events API endpoint."
              >
                <Input
                  id="edit-channel-events-url"
                  type="url"
                  placeholder="https://events.pagerduty.com/v2/enqueue"
                  value={eventsUrl}
                  onChange={(e) => setEventsUrl(e.target.value)}
                />
              </Field>
            </>
          ) : (
            <>
              <Field
                label={urlLabel}
                htmlFor="edit-channel-url"
                hint="Validated against SSRF rules when saved and again at delivery time."
              >
                <Input
                  id="edit-channel-url"
                  required
                  type="url"
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                />
              </Field>
              <Field
                label={secretLabel}
                htmlFor="edit-channel-secret"
                hint={
                  channel.type === 'TEAMS'
                    ? 'Leave blank to keep the current action token, or enter a new token to replace it. Stored encrypted.'
                    : 'Leave blank to keep the current signing secret, or enter a new secret to replace it. Stored encrypted.'
                }
              >
                <Input
                  id="edit-channel-secret"
                  type="password"
                  autoComplete="new-password"
                  placeholder="Leave blank to keep current secret"
                  disabled={clearSecret}
                  value={secret}
                  onChange={(e) => setSecret(e.target.value)}
                />
              </Field>
              <label className="flex items-center gap-2 text-[13px] font-medium text-ink">
                <input
                  type="checkbox"
                  checked={clearSecret}
                  onChange={(e) => {
                    setClearSecret(e.target.checked);
                    if (e.target.checked) setSecret('');
                  }}
                  className="size-4 accent-[#0f766e]"
                />
                {channel.type === 'TEAMS'
                  ? 'Remove stored action token'
                  : 'Remove stored signing secret'}
              </label>
            </>
          )}
          {error ? (
            <p
              role="alert"
              className="rounded-lg border border-[#efc0ba] bg-danger-soft px-3 py-2 text-[12.5px] text-danger"
            >
              {error}
            </p>
          ) : null}
          <DialogFooter>
            <Button type="button" variant="outline" size="sm" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={busy}>
              {busy ? <Loader2 className="animate-spin" /> : <Save />} Save channel
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
