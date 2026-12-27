import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const toast = vi.fn();
vi.mock('@/components/toast', () => ({
  useToast: () => ({ toast }),
}));

const post = vi.fn();
vi.mock('@/lib/api/client', () => ({
  api: { POST: (...args: unknown[]) => post(...args) },
  toApiFailure: (error: { error?: { code: string; message: string } }, response?: Response) => ({
    code: error?.error?.code ?? 'request_failed',
    message: error?.error?.message ?? 'Request failed',
    status: response?.status ?? 0,
    fieldErrors: [],
  }),
  failureMessage: (failure: { message: string }) => failure.message,
}));

import { ChangePasswordForm } from '@/features/settings/change-password-form';

function fillPasswords(current: string, next: string, confirm: string) {
  fireEvent.change(screen.getByLabelText('Current password'), {
    target: { value: current },
  });
  fireEvent.change(screen.getByLabelText('New password'), { target: { value: next } });
  fireEvent.change(screen.getByLabelText('Confirm new password'), {
    target: { value: confirm },
  });
}

describe('ChangePasswordForm', () => {
  beforeEach(() => {
    toast.mockReset();
    post.mockReset();
  });

  it('rejects a mismatched confirmation without calling the API', async () => {
    render(<ChangePasswordForm />);
    fillPasswords('old-password-1', 'new-password-1', 'different-password-1');
    fireEvent.click(screen.getByRole('button', { name: /Update password/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('New passwords do not match.');
    expect(post).not.toHaveBeenCalled();
  });

  it('submits the rotation, clears the fields and shows a success toast', async () => {
    post.mockResolvedValue({
      data: undefined,
      error: undefined,
      response: new Response(null, { status: 204 }),
    });
    render(<ChangePasswordForm />);
    fillPasswords('old-password-1', 'new-password-1', 'new-password-1');
    fireEvent.click(screen.getByRole('button', { name: /Update password/ }));
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith('/api/v1/auth/change-password', {
        body: { current_password: 'old-password-1', new_password: 'new-password-1' },
      }),
    );
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Password changed', variant: 'success' }),
      ),
    );
    expect(screen.getByLabelText('Current password')).toHaveValue('');
    expect(screen.getByLabelText('New password')).toHaveValue('');
    expect(screen.getByLabelText('Confirm new password')).toHaveValue('');
  });

  it('shows the API error and keeps the entered values', async () => {
    post.mockResolvedValue({
      data: undefined,
      error: { error: { code: 'validation_error', message: 'Current password is incorrect' } },
      response: new Response(null, { status: 422 }),
    });
    render(<ChangePasswordForm />);
    fillPasswords('wrong-password-1', 'new-password-1', 'new-password-1');
    fireEvent.click(screen.getByRole('button', { name: /Update password/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Current password is incorrect');
    expect(screen.getByLabelText('Current password')).toHaveValue('wrong-password-1');
    expect(toast).not.toHaveBeenCalled();
  });
});
