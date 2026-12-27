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

import { WorkspaceRenameForm } from '@/features/settings/workspace-rename-form';

describe('WorkspaceRenameForm', () => {
  beforeEach(() => {
    refresh.mockReset();
    toast.mockReset();
    patch.mockReset();
  });

  it('shows a read-only explanation without a form for non-owners', () => {
    render(<WorkspaceRenameForm initialName="Test Org" slug="test-org" canWrite={false} />);
    expect(screen.getByText(/Only a workspace OWNER can rename/)).toBeInTheDocument();
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    expect(patch).not.toHaveBeenCalled();
  });

  it('disables saving until the name changes and rejects a blank name', async () => {
    render(<WorkspaceRenameForm initialName="Test Org" slug="test-org" canWrite />);
    const button = screen.getByRole('button', { name: /Save workspace name/ });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Workspace name'), { target: { value: '   ' } });
    expect(button).toBeEnabled();
    fireEvent.click(button);
    expect(await screen.findByRole('alert')).toHaveTextContent('Workspace name is required.');
    expect(patch).not.toHaveBeenCalled();
  });

  it('trims and saves the new name, then refreshes server data', async () => {
    patch.mockResolvedValue({
      data: { name: 'Renamed Org', slug: 'test-org' },
      error: undefined,
      response: new Response(null, { status: 200 }),
    });
    render(<WorkspaceRenameForm initialName="Test Org" slug="test-org" canWrite />);
    fireEvent.change(screen.getByLabelText('Workspace name'), {
      target: { value: '  Renamed Org  ' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Save workspace name/ }));
    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith('/api/v1/workspace', {
        body: { name: 'Renamed Org' },
      }),
    );
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Workspace renamed', variant: 'success' }),
      ),
    );
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(screen.getByLabelText('Workspace name')).toHaveValue('Renamed Org');
    expect(screen.getByRole('button', { name: /Save workspace name/ })).toBeDisabled();
  });

  it('shows the API error and keeps the entered value', async () => {
    patch.mockResolvedValue({
      data: undefined,
      error: {
        error: {
          code: 'rule_error',
          message: 'Organization name is required and must be at most 120 characters',
        },
      },
      response: new Response(null, { status: 422 }),
    });
    render(<WorkspaceRenameForm initialName="Test Org" slug="test-org" canWrite />);
    fireEvent.change(screen.getByLabelText('Workspace name'), { target: { value: 'Bad Name' } });
    fireEvent.click(screen.getByRole('button', { name: /Save workspace name/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Organization name is required and must be at most 120 characters',
    );
    expect(screen.getByLabelText('Workspace name')).toHaveValue('Bad Name');
    expect(toast).not.toHaveBeenCalled();
    expect(refresh).not.toHaveBeenCalled();
  });
});
