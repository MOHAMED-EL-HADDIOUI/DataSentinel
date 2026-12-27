import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const push = vi.fn();
const refresh = vi.fn();
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push, refresh }),
}));

const toast = vi.fn();
vi.mock('@/components/toast', () => ({
  useToast: () => ({ toast }),
}));

const post = vi.fn();
const get = vi.fn();
vi.mock('@/lib/api/client', () => ({
  api: { POST: (...args: unknown[]) => post(...args), GET: (...args: unknown[]) => get(...args) },
  toApiFailure: (error: unknown, response?: Response) => ({
    code: 'request_failed',
    message: 'Request failed',
    status: response?.status ?? 0,
    fieldErrors: [],
  }),
  failureMessage: (failure: { message: string }) => failure.message,
}));

import { TriggerRunButton } from '@/components/trigger-run-button';

describe('TriggerRunButton', () => {
  beforeEach(() => {
    push.mockReset();
    refresh.mockReset();
    toast.mockReset();
    post.mockReset();
    get.mockReset();
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('queues a discovery run, polls to completion and reports the real summary', async () => {
    post.mockResolvedValue({
      data: { run_id: 'run-123', status: 'QUEUED' },
      error: undefined,
      response: new Response(null, { status: 202 }),
    });
    get
      .mockResolvedValueOnce({ data: { id: 'run-123', status: 'RUNNING' }, error: undefined })
      .mockResolvedValueOnce({
        data: {
          id: 'run-123',
          status: 'SUCCEEDED',
          summary_json: { discovered: 3, created: 2, updated: 1, schema_changes: 1 },
        },
        error: undefined,
      });
    const onFinished = vi.fn();
    render(
      <TriggerRunButton
        kind="discover"
        sourceId="src-1"
        label="Discover"
        runningLabel="Discovering…"
        onFinished={onFinished}
      />,
    );
    const button = screen.getByRole('button', { name: /Discover/ });
    fireEvent.click(button);
    expect(
      await screen.findByRole('button', { name: /Discovering/ }, { timeout: 10000 }),
    ).toBeDisabled();
    await waitFor(
      () =>
        expect(toast).toHaveBeenCalledWith(
          expect.objectContaining({ title: 'Run succeeded', variant: 'success' }),
        ),
      { timeout: 10000 },
    );
    expect(post).toHaveBeenCalledWith('/api/v1/data-sources/{source_id}/discover', {
      params: { path: { source_id: 'src-1' } },
    });
    expect(get).toHaveBeenCalledWith('/api/v1/runs/{run_id}', {
      params: { path: { run_id: 'run-123' } },
    });
    expect(toast.mock.calls[0]?.[0]?.description).toContain('Discovered 3 assets');
    expect(onFinished).toHaveBeenCalled();
    expect(refresh).toHaveBeenCalled();
  }, 10000);

  it('navigates straight to the run page for contract runs', async () => {
    post.mockResolvedValue({
      data: { run_id: 'run-456', status: 'QUEUED' },
      error: undefined,
      response: new Response(null, { status: 202 }),
    });
    render(
      <TriggerRunButton kind="contract-run" contractId="c-1" label="Run checks" redirectToRun />,
    );
    fireEvent.click(screen.getByRole('button', { name: /Run checks/ }));
    await waitFor(() => expect(push).toHaveBeenCalledWith('/runs/run-456'));
    expect(post).toHaveBeenCalledWith('/api/v1/contracts/{contract_id}/runs', {
      params: { path: { contract_id: 'c-1' } },
    });
    expect(get).not.toHaveBeenCalled();
  });

  it('surfaces API errors as an error toast and re-enables the button', async () => {
    post.mockResolvedValue({
      data: undefined,
      error: { error: { code: 'conflict', message: 'Contract is disabled' } },
      response: new Response(null, { status: 409 }),
    });
    render(<TriggerRunButton kind="contract-run" contractId="c-1" label="Run checks" />);
    fireEvent.click(screen.getByRole('button', { name: /Run checks/ }));
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Could not start the run', variant: 'error' }),
      ),
    );
    expect(screen.getByRole('button', { name: /Run checks/ })).not.toBeDisabled();
  });

  it('does nothing when disabled', () => {
    render(<TriggerRunButton kind="contract-run" contractId="c-1" label="Run checks" disabled />);
    const button = screen.getByRole('button', { name: /Run checks/ });
    expect(button).toBeDisabled();
    fireEvent.click(button);
    expect(post).not.toHaveBeenCalled();
  });
});
