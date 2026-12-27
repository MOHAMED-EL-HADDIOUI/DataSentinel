import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const refresh = vi.fn();
vi.mock('next/navigation', () => ({ useRouter: () => ({ refresh }) }));

const toast = vi.fn();
vi.mock('@/components/toast', () => ({
  useToast: () => ({ toast }),
}));

const post = vi.fn();
vi.mock('@/lib/api/client', () => ({
  api: {
    POST: (...args: unknown[]) => post(...args),
    PATCH: vi.fn(),
    DELETE: vi.fn(),
  },
  toApiFailure: () => ({ code: 'conflict', message: 'Conflict', status: 409, fieldErrors: [] }),
  failureMessage: (failure: { message: string }) => failure.message,
}));

import { NotificationsManager } from '@/features/settings/notifications-manager';
import type { ChannelOut, DeliveryOut } from '@/lib/api/types';

const channel: ChannelOut = {
  id: 'ch1',
  name: 'ops-webhook',
  type: 'WEBHOOK',
  config_safe_json: { url: 'http://127.0.0.1:9/hook' },
  enabled: true,
  version: 1,
  circuit_open_until: null,
  created_at: '2026-12-21T10:00:00Z',
  updated_at: '2026-12-21T10:00:00Z',
};

const failedDelivery: DeliveryOut = {
  id: 'del-1',
  incident_id: 'inc-1',
  channel_id: 'ch1',
  event_type: 'OPENED',
  status: 'FAILED',
  attempt_count: 3,
  last_error: 'Webhook responded HTTP 500',
  created_at: '2026-12-21T10:00:00Z',
  sent_at: null,
};

describe('NotificationsManager delivery retry', () => {
  beforeEach(() => {
    refresh.mockReset();
    toast.mockReset();
    post.mockReset();
    post.mockResolvedValue({
      data: { ...failedDelivery, status: 'PENDING', attempt_count: 0, last_error: null },
      error: undefined,
      response: new Response(null, { status: 200 }),
    });
  });

  it('requeues a failed delivery from the recent deliveries table', async () => {
    render(<NotificationsManager channels={[channel]} deliveries={[failedDelivery]} canWrite />);
    const button = screen.getByRole('button', { name: /Retry/ });
    fireEvent.click(button);
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith('/api/v1/notification-deliveries/{delivery_id}/retry', {
        params: { path: { delivery_id: 'del-1' } },
      }),
    );
    expect(toast).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Delivery requeued', variant: 'success' }),
    );
    expect(refresh).toHaveBeenCalled();
  });

  it('does not show retry for non-failed deliveries or when read-only', () => {
    const sent: DeliveryOut = {
      ...failedDelivery,
      status: 'SENT',
      last_error: null,
      sent_at: '2026-12-21T10:00:01Z',
    };
    const { rerender } = render(
      <NotificationsManager channels={[channel]} deliveries={[sent]} canWrite />,
    );
    expect(screen.queryByRole('button', { name: /Retry/ })).not.toBeInTheDocument();
    rerender(
      <NotificationsManager channels={[channel]} deliveries={[failedDelivery]} canWrite={false} />,
    );
    expect(screen.queryByRole('button', { name: /Retry/ })).not.toBeInTheDocument();
  });
});
