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

import { ProfileForm } from '@/features/settings/profile-form';

describe('ProfileForm', () => {
  beforeEach(() => {
    refresh.mockReset();
    toast.mockReset();
    patch.mockReset();
  });

  it('disables saving until the name changes', () => {
    render(<ProfileForm initialDisplayName="Owner" />);
    expect(screen.getByRole('button', { name: /Save display name/ })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Display name'), { target: { value: 'Ada Lovelace' } });
    expect(screen.getByRole('button', { name: /Save display name/ })).toBeEnabled();
  });

  it('rejects a blank name without calling the API', async () => {
    render(<ProfileForm initialDisplayName="Owner" />);
    fireEvent.change(screen.getByLabelText('Display name'), { target: { value: '   ' } });
    fireEvent.click(screen.getByRole('button', { name: /Save display name/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Display name is required.');
    expect(patch).not.toHaveBeenCalled();
  });

  it('trims and saves the new name, then refreshes the page data', async () => {
    patch.mockResolvedValue({
      data: { display_name: 'Ada Lovelace' },
      error: undefined,
      response: new Response(null, { status: 200 }),
    });
    render(<ProfileForm initialDisplayName="Owner" />);
    fireEvent.change(screen.getByLabelText('Display name'), {
      target: { value: '  Ada Lovelace  ' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Save display name/ }));
    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith('/api/v1/auth/me', {
        body: { display_name: 'Ada Lovelace' },
      }),
    );
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Display name updated', variant: 'success' }),
      ),
    );
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    expect(screen.getByLabelText('Display name')).toHaveValue('Ada Lovelace');
    expect(screen.getByRole('button', { name: /Save display name/ })).toBeDisabled();
  });

  it('shows the API error and keeps the entered value', async () => {
    patch.mockResolvedValue({
      data: undefined,
      error: {
        error: {
          code: 'rule_error',
          message: 'Display name is required and must be at most 120 characters',
        },
      },
      response: new Response(null, { status: 422 }),
    });
    render(<ProfileForm initialDisplayName="Owner" />);
    fireEvent.change(screen.getByLabelText('Display name'), { target: { value: 'Bad Name' } });
    fireEvent.click(screen.getByRole('button', { name: /Save display name/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Display name is required and must be at most 120 characters',
    );
    expect(screen.getByLabelText('Display name')).toHaveValue('Bad Name');
    expect(toast).not.toHaveBeenCalled();
    expect(refresh).not.toHaveBeenCalled();
  });
});
