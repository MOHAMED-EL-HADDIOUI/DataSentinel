'use client';

import * as React from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import {
  BellRing,
  Loader2,
  Mail,
  MessageSquare,
  PencilLine,
  Plus,
  RotateCcw,
  Send,
  Siren,
  Trash2,
  Webhook,
} from 'lucide-react';
import { ChannelEditDialog } from '@/features/settings/channel-edit-dialog';
import { useToast } from '@/components/toast';
import { StatusBadge } from '@/components/status-badge';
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
import { Switch } from '@/components/ui/tabs';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';
import type { ChannelOut, DeliveryOut } from '@/lib/api/types';
import { formatDateTime, shortId } from '@/lib/format';

export function NotificationsManager({
  channels,
  deliveries,
  canWrite,
}: {
  channels: ChannelOut[];
  deliveries: DeliveryOut[];
  canWrite: boolean;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const [open, setOpen] = React.useState(false);
  const [editing, setEditing] = React.useState<ChannelOut | null>(null);
  type ChannelType = 'WEBHOOK' | 'EMAIL' | 'SLACK' | 'TEAMS' | 'PAGERDUTY';
  const [channelType, setChannelType] = React.useState<ChannelType>('WEBHOOK');
  const [name, setName] = React.useState('');
  const [url, setUrl] = React.useState('');
  const [signingSecret, setSigningSecret] = React.useState('');
  const [actionToken, setActionToken] = React.useState('');
  const [recipients, setRecipients] = React.useState('');
  const [pagerdutyRoutingKey, setPagerdutyRoutingKey] = React.useState('');
  const [pagerdutyEventsUrl, setPagerdutyEventsUrl] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const [rowBusy, setRowBusy] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);
  const channelNames = new Map(channels.map((c) => [c.id, c.name]));

  async function createChannel(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const config =
        channelType === 'EMAIL'
          ? {
              recipients: recipients
                .split(',')
                .map((r) => r.trim())
                .filter(Boolean),
            }
          : channelType === 'PAGERDUTY'
            ? pagerdutyEventsUrl.trim()
              ? { events_url: pagerdutyEventsUrl.trim() }
              : {}
            : { url: url.trim() };
      const secret =
        (channelType === 'WEBHOOK' || channelType === 'SLACK') && signingSecret.trim()
          ? { signing_secret: signingSecret.trim() }
          : channelType === 'TEAMS' && actionToken.trim()
            ? { action_token: actionToken.trim() }
            : channelType === 'PAGERDUTY'
              ? { routing_key: pagerdutyRoutingKey.trim() }
              : null;
      const { error: apiError, response } = await api.POST('/api/v1/notification-channels', {
        body: { name: name.trim(), type: channelType, config, secret },
      });
      if (apiError) {
        const failure = toApiFailure(apiError, response);
        setError(failureMessage(failure));
        return;
      }
      toast({
        title: 'Notification channel created',
        description: 'New incidents will notify this channel once when they open.',
        variant: 'success',
      });
      setOpen(false);
      setName('');
      setUrl('');
      setSigningSecret('');
      setActionToken('');
      setRecipients('');
      setPagerdutyRoutingKey('');
      setPagerdutyEventsUrl('');
      router.refresh();
    } catch {
      setError('Could not reach the DataSentinel API.');
    } finally {
      setBusy(false);
    }
  }

  async function toggleEnabled(channel: ChannelOut, enabled: boolean) {
    setRowBusy(channel.id);
    try {
      const { error, response } = await api.PATCH('/api/v1/notification-channels/{channel_id}', {
        params: { path: { channel_id: channel.id } },
        body: { expected_version: channel.version, enabled },
      });
      if (error) {
        const failure = toApiFailure(error, response);
        toast({
          title: 'Could not update channel',
          description: failureMessage(failure),
          variant: 'error',
        });
        return;
      }
      toast({ title: enabled ? 'Channel enabled' : 'Channel disabled', variant: 'success' });
      router.refresh();
    } catch {
      toast({
        title: 'Could not update channel',
        description: 'Could not reach the DataSentinel API.',
        variant: 'error',
      });
    } finally {
      setRowBusy(null);
    }
  }

  async function removeChannel(channel: ChannelOut) {
    setRowBusy(channel.id);
    try {
      const { error, response } = await api.DELETE('/api/v1/notification-channels/{channel_id}', {
        params: { path: { channel_id: channel.id } },
      });
      if (error) {
        const failure = toApiFailure(error, response);
        toast({
          title: 'Could not delete channel',
          description: failureMessage(failure),
          variant: 'error',
        });
        return;
      }
      toast({ title: 'Channel deleted', variant: 'success' });
      router.refresh();
    } catch {
      toast({
        title: 'Could not delete channel',
        description: 'Could not reach the DataSentinel API.',
        variant: 'error',
      });
    } finally {
      setRowBusy(null);
    }
  }

  async function testChannel(channel: ChannelOut) {
    setRowBusy(channel.id);
    try {
      const { data, error, response } = await api.POST(
        '/api/v1/notification-channels/{channel_id}/test',
        { params: { path: { channel_id: channel.id } } },
      );
      if (error || !data) {
        const failure = toApiFailure(error, response);
        toast({ title: 'Test failed', description: failureMessage(failure), variant: 'error' });
        return;
      }
      toast({
        title: data.ok ? 'Test notification delivered' : 'Test notification failed',
        description: `${data.message}${data.status_code ? ` (HTTP ${data.status_code})` : ''}`,
        variant: data.ok ? 'success' : 'error',
      });
    } catch {
      toast({
        title: 'Test failed',
        description: 'Could not reach the DataSentinel API.',
        variant: 'error',
      });
    } finally {
      setRowBusy(null);
    }
  }

  async function retryDelivery(delivery: DeliveryOut) {
    setRowBusy(delivery.id);
    try {
      const { error, response } = await api.POST(
        '/api/v1/notification-deliveries/{delivery_id}/retry',
        { params: { path: { delivery_id: delivery.id } } },
      );
      if (error) {
        const failure = toApiFailure(error, response);
        toast({
          title: 'Could not retry delivery',
          description: failureMessage(failure),
          variant: 'error',
        });
        return;
      }
      toast({
        title: 'Delivery requeued',
        description: 'The delivery task will retry shortly.',
        variant: 'success',
      });
      router.refresh();
    } catch {
      toast({
        title: 'Could not retry delivery',
        description: 'Could not reach the DataSentinel API.',
        variant: 'error',
      });
    } finally {
      setRowBusy(null);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-[15px] font-semibold text-ink">Notification channels</h2>
          <p className="text-[13px] text-muted">
            Enabled channels receive one notification per newly opened incident via signed webhook,
            email, Slack, Microsoft Teams or PagerDuty. Deliveries retry transient errors up to
            three attempts and never include raw data or secrets.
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
            <Plus /> Add channel
          </Button>
        ) : null}
      </div>

      {channels.length === 0 ? (
        <div className="rounded-xl border border-dashed border-line-strong bg-surface/60 px-5 py-8 text-center">
          <div className="text-sm font-semibold text-ink">No notification channels</div>
          <p className="mx-auto mt-1 max-w-lg text-[13px] leading-relaxed text-muted">
            Add a webhook (optionally HMAC-signed), an email channel, a Slack or Microsoft Teams
            incoming webhook, or a PagerDuty Events API v2 integration. Email delivery uses the
            server’s SMTP configuration.
          </p>
        </div>
      ) : (
        <TableWrap>
          <Table className="min-w-[840px]">
            <THead>
              <tr>
                <TH>Channel</TH>
                <TH>Type</TH>
                <TH>Destination</TH>
                <TH>Enabled</TH>
                <TH>Created</TH>
                <TH className="text-right">Actions</TH>
              </tr>
            </THead>
            <TBody>
              {channels.map((channel) => {
                const cfg = channel.config_safe_json as Record<string, unknown>;
                const destination =
                  channel.type === 'EMAIL'
                    ? Array.isArray(cfg.recipients)
                      ? (cfg.recipients as string[]).join(', ')
                      : '—'
                    : channel.type === 'PAGERDUTY'
                      ? String(cfg.events_url ?? 'PagerDuty Events API v2 (default)')
                      : String(cfg.url ?? '—');
                return (
                  <tr key={channel.id} className="hover:bg-paper/70">
                    <TD>
                      <div className="flex items-center gap-2 font-medium text-ink">
                        {channel.type === 'WEBHOOK' ? (
                          <Webhook className="size-3.5 text-brand" />
                        ) : channel.type === 'EMAIL' ? (
                          <Mail className="size-3.5 text-info" />
                        ) : channel.type === 'PAGERDUTY' ? (
                          <Siren className="size-3.5 text-danger" />
                        ) : (
                          <MessageSquare className="size-3.5 text-info" />
                        )}
                        {channel.name}
                      </div>
                      <div className="mt-0.5 font-mono text-[10.5px] text-muted">
                        {shortId(channel.id, 10)}
                      </div>
                    </TD>
                    <TD>
                      <Badge
                        variant={
                          channel.type === 'EMAIL'
                            ? 'neutral'
                            : channel.type === 'PAGERDUTY'
                              ? 'warn'
                              : 'info'
                        }
                        className="font-mono"
                      >
                        {channel.type}
                      </Badge>
                    </TD>
                    <TD>
                      <span
                        className="block max-w-[300px] truncate font-mono text-[12px] text-ink-soft"
                        title={destination}
                      >
                        {destination}
                      </span>
                    </TD>
                    <TD>
                      <div className="flex items-center gap-2">
                        <Switch
                          checked={channel.enabled}
                          disabled={!canWrite || rowBusy === channel.id}
                          onCheckedChange={(checked) => void toggleEnabled(channel, checked)}
                          aria-label={`Enable ${channel.name}`}
                        />
                        <span className="text-[12px] text-muted">
                          {channel.enabled ? 'On' : 'Off'}
                        </span>
                      </div>
                    </TD>
                    <TD>
                      <span className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
                        {formatDateTime(channel.created_at)}
                      </span>
                      {channel.updated_at !== channel.created_at ? (
                        <div className="mt-0.5 whitespace-nowrap font-mono text-[10.5px] text-muted">
                          updated {formatDateTime(channel.updated_at)}
                        </div>
                      ) : null}
                    </TD>
                    <TD>
                      <div className="flex items-center justify-end gap-1.5">
                        {canWrite ? (
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={() => setEditing(channel)}
                            disabled={rowBusy === channel.id}
                          >
                            <PencilLine /> Edit
                          </Button>
                        ) : null}
                        {canWrite ? (
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={() => void testChannel(channel)}
                            disabled={rowBusy === channel.id}
                          >
                            {rowBusy === channel.id ? (
                              <Loader2 className="animate-spin" />
                            ) : (
                              <Send />
                            )}{' '}
                            Test
                          </Button>
                        ) : null}
                        {canWrite ? (
                          <Button
                            variant="destructive-outline"
                            size="sm"
                            onClick={() => void removeChannel(channel)}
                            disabled={rowBusy === channel.id}
                          >
                            <Trash2 /> Delete
                          </Button>
                        ) : null}
                      </div>
                    </TD>
                  </tr>
                );
              })}
            </TBody>
          </Table>
        </TableWrap>
      )}

      <div>
        <div className="mb-2.5 flex items-center justify-between gap-2">
          <div>
            <h3 className="text-[14px] font-semibold text-ink">Recent deliveries</h3>
            <p className="text-[12.5px] text-muted">
              Outbox-backed delivery attempts with safe error messages.
            </p>
          </div>
          <Badge variant="outline" className="font-mono">
            {deliveries.length} attempts
          </Badge>
        </div>
        {deliveries.length === 0 ? (
          <div className="rounded-xl border border-dashed border-line-strong bg-surface/60 px-5 py-6 text-center text-[13px] text-muted">
            No notification deliveries yet. They are created when an incident opens while a channel
            is enabled.
          </div>
        ) : (
          <TableWrap>
            <Table className="min-w-[860px]">
              <THead>
                <tr>
                  <TH>Created</TH>
                  <TH>Incident</TH>
                  <TH>Channel</TH>
                  <TH>Event</TH>
                  <TH>Status</TH>
                  <TH className="text-right">Attempts</TH>
                  <TH>Last error</TH>
                  <TH>Sent</TH>
                  <TH className="text-right">Actions</TH>
                </tr>
              </THead>
              <TBody>
                {deliveries.map((delivery) => (
                  <tr key={delivery.id} className="hover:bg-paper/70">
                    <TD>
                      <span className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
                        {formatDateTime(delivery.created_at)}
                      </span>
                    </TD>
                    <TD>
                      <Link
                        href={`/incidents/${delivery.incident_id}`}
                        className="font-mono text-[12px] text-brand hover:underline"
                      >
                        {shortId(delivery.incident_id, 10)}
                      </Link>
                    </TD>
                    <TD>
                      <span className="text-[12.5px] text-ink-soft">
                        {channelNames.get(delivery.channel_id) ?? shortId(delivery.channel_id, 8)}
                      </span>
                    </TD>
                    <TD>
                      <Badge variant="outline" size="sm" className="font-mono">
                        {delivery.event_type}
                      </Badge>
                    </TD>
                    <TD>
                      <StatusBadge status={delivery.status} size="sm" />
                    </TD>
                    <TD className="text-right">
                      <span className="font-mono text-[12px]">{delivery.attempt_count}</span>
                    </TD>
                    <TD>
                      <span
                        className="block max-w-[220px] truncate text-[12px] text-muted"
                        title={delivery.last_error ?? ''}
                      >
                        {delivery.last_error ?? '—'}
                      </span>
                    </TD>
                    <TD>
                      <span className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
                        {delivery.sent_at ? formatDateTime(delivery.sent_at) : '—'}
                      </span>
                    </TD>
                    <TD>
                      <div className="flex justify-end">
                        {delivery.status === 'FAILED' && canWrite ? (
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={() => void retryDelivery(delivery)}
                            disabled={rowBusy === delivery.id}
                          >
                            {rowBusy === delivery.id ? (
                              <Loader2 className="animate-spin" />
                            ) : (
                              <RotateCcw />
                            )}{' '}
                            Retry
                          </Button>
                        ) : (
                          <span className="text-[12px] text-muted">—</span>
                        )}
                      </div>
                    </TD>
                  </tr>
                ))}
              </TBody>
            </Table>
          </TableWrap>
        )}
      </div>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Add notification channel</DialogTitle>
            <DialogDescription>
              Destinations are validated against SSRF rules when created and again at delivery time.
              Webhook signing uses HMAC-SHA256 over the raw request body; PagerDuty routing keys are
              encrypted at rest and never returned by the API.
            </DialogDescription>
          </DialogHeader>
          <form onSubmit={createChannel} className="grid gap-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Name" htmlFor="channel-name">
                <Input
                  id="channel-name"
                  required
                  maxLength={120}
                  placeholder="e.g. data-oncall"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </Field>
              <Field label="Type" htmlFor="channel-type">
                <Select
                  id="channel-type"
                  value={channelType}
                  onChange={(e) => setChannelType(e.target.value as ChannelType)}
                >
                  <option value="WEBHOOK">Webhook (HTTP/HTTPS)</option>
                  <option value="EMAIL">Email (SMTP)</option>
                  <option value="SLACK">Slack incoming webhook</option>
                  <option value="TEAMS">Microsoft Teams incoming webhook</option>
                  <option value="PAGERDUTY">PagerDuty Events API v2</option>
                </Select>
              </Field>
            </div>
            {channelType === 'WEBHOOK' || channelType === 'SLACK' || channelType === 'TEAMS' ? (
              <>
                <Field
                  label={
                    channelType === 'SLACK'
                      ? 'Slack webhook URL'
                      : channelType === 'TEAMS'
                        ? 'Microsoft Teams webhook URL'
                        : 'Webhook URL'
                  }
                  htmlFor="channel-url"
                  hint={
                    channelType === 'SLACK'
                      ? 'Create an Incoming Webhook in your Slack app. Private and loopback destinations require DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=true on the server.'
                      : channelType === 'TEAMS'
                        ? 'Use a Microsoft Teams Workflows or Incoming Webhook URL. Private and loopback destinations require server opt-in; metadata endpoints are always blocked.'
                        : 'Private and loopback destinations require DATASENTINEL_ALLOW_PRIVATE_SOURCE_HOSTS=true on the server. Metadata endpoints are always blocked.'
                  }
                >
                  <Input
                    id="channel-url"
                    required
                    type="url"
                    placeholder={
                      channelType === 'SLACK'
                        ? 'https://hooks.slack.com/services/T00000000/B00000000/XXXXXXXX'
                        : channelType === 'TEAMS'
                          ? 'https://outlook.office.com/webhook/…'
                          : 'https://hooks.example.com/datasentinel'
                    }
                    value={url}
                    onChange={(e) => setUrl(e.target.value)}
                  />
                </Field>
                {channelType === 'TEAMS' ? (
                  <Field
                    label="Action token (optional)"
                    htmlFor="channel-action-token"
                    hint="Enables card Acknowledge/Resolve buttons. Your Power Automate flow must call POST /api/v1/integrations/teams/actions with Authorization: Bearer <token>. Stored encrypted."
                  >
                    <Input
                      id="channel-action-token"
                      type="password"
                      autoComplete="new-password"
                      placeholder="Shared secret between the flow and DataSentinel"
                      value={actionToken}
                      onChange={(e) => setActionToken(e.target.value)}
                    />
                  </Field>
                ) : null}
                {channelType === 'WEBHOOK' || channelType === 'SLACK' ? (
                  <Field
                    label="Signing secret (optional)"
                    htmlFor="channel-secret"
                    hint={
                      channelType === 'SLACK'
                        ? 'Slack app signing secret. Enables Acknowledge/Resolve buttons; point your Slack app Interactivity Request URL to /api/v1/integrations/slack/interactions. Stored encrypted.'
                        : 'If set, requests include X-DataSentinel-Signature: sha256=<hmac>. Stored encrypted and never displayed again.'
                    }
                  >
                    <Input
                      id="channel-secret"
                      type="password"
                      autoComplete="new-password"
                      placeholder="Optional shared secret"
                      value={signingSecret}
                      onChange={(e) => setSigningSecret(e.target.value)}
                    />
                  </Field>
                ) : null}
              </>
            ) : channelType === 'EMAIL' ? (
              <Field
                label="Recipients"
                htmlFor="channel-recipients"
                hint="Comma-separated email addresses (up to 20). SMTP credentials come from the server environment."
              >
                <Input
                  id="channel-recipients"
                  required
                  placeholder="oncall@example.com, data-team@example.com"
                  value={recipients}
                  onChange={(e) => setRecipients(e.target.value)}
                />
              </Field>
            ) : (
              <>
                <Field
                  label="Routing key"
                  htmlFor="channel-routing-key"
                  hint="PagerDuty Events API v2 integration key. Stored encrypted and never displayed again."
                >
                  <Input
                    id="channel-routing-key"
                    required
                    type="password"
                    autoComplete="new-password"
                    placeholder="32-character routing key"
                    value={pagerdutyRoutingKey}
                    onChange={(e) => setPagerdutyRoutingKey(e.target.value)}
                  />
                </Field>
                <Field
                  label="Events API URL (optional)"
                  htmlFor="channel-events-url"
                  hint="Defaults to https://events.pagerduty.com/v2/enqueue. Override for EU-region or proxied Events API endpoints."
                >
                  <Input
                    id="channel-events-url"
                    type="url"
                    placeholder="https://events.pagerduty.com/v2/enqueue"
                    value={pagerdutyEventsUrl}
                    onChange={(e) => setPagerdutyEventsUrl(e.target.value)}
                  />
                </Field>
              </>
            )}
            {error ? (
              <p className="rounded-lg border border-[#efc0ba] bg-danger-soft px-3 py-2 text-[12.5px] text-danger">
                {error}
              </p>
            ) : null}
            <DialogFooter>
              <Button type="button" variant="outline" size="sm" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" size="sm" disabled={busy}>
                {busy ? <Loader2 className="animate-spin" /> : <BellRing />} Create channel
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      {editing ? (
        <ChannelEditDialog
          key={editing.id}
          channel={editing}
          open
          onOpenChange={(next) => {
            if (!next) setEditing(null);
          }}
        />
      ) : null}
    </div>
  );
}
