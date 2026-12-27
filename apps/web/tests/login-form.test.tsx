import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const push = vi.fn();
const refresh = vi.fn();
vi.mock('next/navigation', () => ({ useRouter: () => ({ push, refresh }) }));
const post = vi.fn();
vi.mock('@/lib/api/client', () => ({
  api: { POST: (...args: unknown[]) => post(...args) },
  toApiFailure: (
    error: { error?: { code: string; message: string; field_errors?: never[] } },
    response?: Response,
  ) => ({
    code: error?.error?.code ?? 'request_failed',
    message: error?.error?.message ?? 'Request failed',
    status: response?.status ?? 0,
    fieldErrors: [],
  }),
  failureMessage: (failure: { message: string }) => failure.message,
}));

import { LoginForm } from '@/features/auth/login-form';

describe('LoginForm', () => {
  beforeEach(() => {
    push.mockReset();
    refresh.mockReset();
    post.mockReset();
  });

  it('submits credentials and navigates to the overview on success', async () => {
    post.mockResolvedValue({
      data: { role: 'OWNER' },
      error: undefined,
      response: new Response(null, { status: 200 }),
    });
    render(<LoginForm />);
    fireEvent.change(screen.getByLabelText('Email'), {
      target: { value: 'demo@datasentinel.local' },
    });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'datasentinel-demo' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign in/ }));
    await waitFor(() => expect(push).toHaveBeenCalledWith('/overview'));
    expect(post).toHaveBeenCalledWith('/api/v1/auth/login', {
      body: {
        email: 'demo@datasentinel.local',
        password: 'datasentinel-demo',
        organization_slug: null,
      },
    });
    expect(refresh).toHaveBeenCalled();
  });

  it('shows a safe error for invalid credentials without navigating', async () => {
    post.mockResolvedValue({
      data: undefined,
      error: { error: { code: 'invalid_credentials', message: 'Invalid email or password' } },
      response: new Response(null, { status: 401 }),
    });
    render(<LoginForm />);
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'bad@example.com' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'wrong-password' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign in/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Invalid email or password.');
    expect(push).not.toHaveBeenCalled();
  });

  it('handles network errors without crashing', async () => {
    post.mockRejectedValue(new Error('network down'));
    render(<LoginForm />);
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'a@b.co' } });
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'password123' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign in/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Could not reach the DataSentinel API',
    );
  });
});
