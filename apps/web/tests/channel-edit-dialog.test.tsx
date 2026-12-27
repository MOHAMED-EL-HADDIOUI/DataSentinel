import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const refresh = vi.fn();
vi.mock('next/navigation', () => ({ useRouter: () => ({ refresh }) }));

const toast = vi.fn();
vi.mock('@/components/toast', () => ({
  useToast: () => ({ toast }),
}));

const patch = vi.fn();
vi.mock('@/lib/api/client', () => ({
  api: { PATCH: (...args: unknown[]) => patch(...args) },
  toApiFailure: (error: { error?: { code: string; message: string } }, response?: Response) => ({
    code: error?.error?.code ?? 'request_failed',
    message: error?.error?.message ?? 'Request failed',
    status: response?.status ?? 0,
    fieldErrors: [],
  }),
  failureMessage: (failure: { message: string }) => failure.message,
}));

import { ChannelEditDialog } from '@/features/settings/channel-edit-dialog';
import type { ChannelOut } from '@/lib/api/types';

function channel(overrides: Partial<ChannelOut> = {}): ChannelOut {
  return {
    id: 'channel-1',
    name: 'ops-webhook',
    type: 'WEBHOOK',
    config_safe_json: { url: 'http://127.0.0.1:9/hook' },
    enabled: true,
    version: 1,
    circuit_open_until: null,
    created_at: '2026-12-21T10:00:00Z',
    updated_at: '2026-12-21T10:00:00Z',
    ...overrides,
  };
}

describe('ChannelEditDialog', () => {
  beforeEach(() => {
    refresh.mockReset();
    toast.mockReset();
    patch.mockReset();
  });

  it('saves a trimmed name, destination and replacement signing secret', async () => {
    patch.mockResolvedValue({
      data: { ...channel(), name: 'ops-renamed' },
      error: undefined,
      response: new Response(null, { status: 200 }),
    });
    const onOpenChange = vi.fn();
    render(<ChannelEditDialog channel={channel()} open onOpenChange={onOpenChange} />);
    expect(screen.getByRole('heading', { name: 'Edit notification channel' })).toBeVisible();
    expect(screen.getByLabelText('Name')).toHaveValue('ops-webhook');
    expect(screen.getByLabelText('Webhook URL')).toHaveValue('http://127.0.0.1:9/hook');
    expect(screen.getByLabelText('Signing secret (optional)')).toHaveValue('');

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: '  ops-renamed  ' } });
    fireEvent.change(screen.getByLabelText('Webhook URL'), {
      target: { value: '  http://127.0.0.1:9/hook-v2  ' },
    });
    fireEvent.change(screen.getByLabelText('Signing secret (optional)'), {
      target: { value: '  rotated-secret  ' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Save channel/ }));

    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith('/api/v1/notification-channels/{channel_id}', {
        params: { path: { channel_id: 'channel-1' } },
        body: {
          expected_version: 1,
          name: 'ops-renamed',
          config: { url: 'http://127.0.0.1:9/hook-v2' },
          secret: { signing_secret: 'rotated-secret' },
        },
      }),
    );
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'Notification channel updated',
          description: expect.stringContaining('stored secret was replaced'),
          variant: 'success',
        }),
      ),
    );
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(refresh).toHaveBeenCalled();
  });

  it('omits secret when left blank and sends null when clearing it', async () => {
    patch.mockResolvedValue({
      data: channel(),
      error: undefined,
      response: new Response(null, { status: 200 }),
    });
    const { rerender } = render(
      <ChannelEditDialog channel={channel()} open onOpenChange={vi.fn()} />,
    );
    fireEvent.click(screen.getByRole('button', { name: /Save channel/ }));
    await waitFor(() => expect(patch).toHaveBeenCalledTimes(1));
    expect(patch.mock.calls[0]?.[1]?.body).toEqual({
      expected_version: 1,
      name: 'ops-webhook',
      config: { url: 'http://127.0.0.1:9/hook' },
    });
    expect('secret' in (patch.mock.calls[0]?.[1]?.body ?? {})).toBe(false);

    patch.mockClear();
    rerender(<ChannelEditDialog key="clear" channel={channel()} open onOpenChange={vi.fn()} />);
    const clear = screen.getByLabelText('Remove stored signing secret');
    fireEvent.click(clear);
    expect(screen.getByLabelText('Signing secret (optional)')).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: /Save channel/ }));
    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith('/api/v1/notification-channels/{channel_id}', {
        params: { path: { channel_id: 'channel-1' } },
        body: {
          expected_version: 1,
          name: 'ops-webhook',
          config: { url: 'http://127.0.0.1:9/hook' },
          secret: null,
        },
      }),
    );
  });

  it('prefills email recipients and normalizes comma-separated input', async () => {
    patch.mockResolvedValue({
      data: channel(),
      error: undefined,
      response: new Response(null, { status: 200 }),
    });
    const email = channel({
      type: 'EMAIL',
      config_safe_json: { recipients: ['ops@example.com', 'oncall@example.com'] },
    });
    render(<ChannelEditDialog channel={email} open onOpenChange={vi.fn()} />);
    const input = screen.getByLabelText('Recipients');
    expect(input).toHaveValue('ops@example.com, oncall@example.com');
    fireEvent.change(input, { target: { value: ' Ops@Example.com , , second@example.com ' } });
    fireEvent.click(screen.getByRole('button', { name: /Save channel/ }));
    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith('/api/v1/notification-channels/{channel_id}', {
        params: { path: { channel_id: 'channel-1' } },
        body: {
          expected_version: 1,
          name: 'ops-webhook',
          config: { recipients: ['Ops@Example.com', 'second@example.com'] },
        },
      }),
    );
  });

  it('keeps the PagerDuty routing key when blank and can clear the optional events URL', async () => {
    patch.mockResolvedValue({
      data: channel(),
      error: undefined,
      response: new Response(null, { status: 200 }),
    });
    const pagerduty = channel({
      type: 'PAGERDUTY',
      config_safe_json: { events_url: 'http://127.0.0.1:9/pd-events' },
    });
    render(<ChannelEditDialog channel={pagerduty} open onOpenChange={vi.fn()} />);
    expect(screen.getByLabelText('Events API URL (optional)')).toHaveValue(
      'http://127.0.0.1:9/pd-events',
    );
    fireEvent.change(screen.getByLabelText('Events API URL (optional)'), {
      target: { value: '   ' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Save channel/ }));
    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith('/api/v1/notification-channels/{channel_id}', {
        params: { path: { channel_id: 'channel-1' } },
        body: { expected_version: 1, name: 'ops-webhook', config: {} },
      }),
    );
  });

  it('shows inline validation and API errors without closing', async () => {
    patch.mockResolvedValue({
      data: undefined,
      error: {
        error: {
          code: 'conflict',
          message: 'A notification channel with this name already exists',
        },
      },
      response: new Response(null, { status: 409 }),
    });
    const onOpenChange = vi.fn();
    render(<ChannelEditDialog channel={channel()} open onOpenChange={onOpenChange} />);

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: '   ' } });
    fireEvent.click(screen.getByRole('button', { name: /Save channel/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Channel name is required.');
    expect(patch).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'duplicate-name' } });
    fireEvent.click(screen.getByRole('button', { name: /Save channel/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'A notification channel with this name already exists',
    );
    expect(screen.getByLabelText('Name')).toHaveValue('duplicate-name');
    expect(onOpenChange).not.toHaveBeenCalledWith(false);
    expect(toast).not.toHaveBeenCalled();
    expect(refresh).not.toHaveBeenCalled();
  });
});
