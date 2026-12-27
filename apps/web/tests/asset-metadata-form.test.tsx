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

import { AssetMetadataForm } from '@/features/assets/asset-metadata-form';

const asset = {
  id: 'asset-1',
  qualified_name: 'customers.csv',
  owner: 'growth',
  tags: ['customer', 'pii-free-sample'],
  description: 'Customer dimension',
};

describe('AssetMetadataForm', () => {
  beforeEach(() => {
    refresh.mockReset();
    toast.mockReset();
    patch.mockReset();
  });

  it('opens prefilled, trims values and saves metadata', async () => {
    patch.mockResolvedValue({
      data: { ...asset, qualified_name: 'customers.csv' },
      error: undefined,
      response: new Response(null, { status: 200 }),
    });
    render(<AssetMetadataForm asset={asset} />);
    fireEvent.click(screen.getByRole('button', { name: /Edit metadata/ }));
    expect(await screen.findByRole('heading', { name: 'Edit asset metadata' })).toBeVisible();
    expect(screen.getByLabelText('Owner')).toHaveValue('growth');
    expect(screen.getByLabelText('Tags')).toHaveValue('customer, pii-free-sample');
    expect(screen.getByLabelText('Description')).toHaveValue('Customer dimension');

    fireEvent.change(screen.getByLabelText('Owner'), { target: { value: '  data-platform  ' } });
    fireEvent.change(screen.getByLabelText('Tags'), { target: { value: ' finance, , critical ' } });
    fireEvent.change(screen.getByLabelText('Description'), {
      target: { value: '  New description  ' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Save metadata/ }));

    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith('/api/v1/assets/{asset_id}', {
        params: { path: { asset_id: 'asset-1' } },
        body: {
          owner: 'data-platform',
          tags: ['finance', 'critical'],
          description: 'New description',
        },
      }),
    );
    await waitFor(() =>
      expect(toast).toHaveBeenCalledWith(
        expect.objectContaining({ title: 'Asset metadata updated', variant: 'success' }),
      ),
    );
    await waitFor(() => expect(refresh).toHaveBeenCalled());
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('sends null/empty values to clear optional metadata', async () => {
    patch.mockResolvedValue({
      data: { ...asset, owner: null, tags: [], description: null },
      error: undefined,
      response: new Response(null, { status: 200 }),
    });
    render(<AssetMetadataForm asset={asset} />);
    fireEvent.click(screen.getByRole('button', { name: /Edit metadata/ }));
    await screen.findByRole('heading', { name: 'Edit asset metadata' });
    fireEvent.change(screen.getByLabelText('Owner'), { target: { value: '   ' } });
    fireEvent.change(screen.getByLabelText('Tags'), { target: { value: '  ' } });
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: '   ' } });
    fireEvent.click(screen.getByRole('button', { name: /Save metadata/ }));

    await waitFor(() =>
      expect(patch).toHaveBeenCalledWith('/api/v1/assets/{asset_id}', {
        params: { path: { asset_id: 'asset-1' } },
        body: { owner: null, tags: [], description: null },
      }),
    );
  });

  it('shows the API error and keeps the dialog open with the entered values', async () => {
    patch.mockResolvedValue({
      data: undefined,
      error: {
        error: {
          code: 'rule_error',
          message: 'Tags must be 1-64 non-blank characters',
        },
      },
      response: new Response(null, { status: 422 }),
    });
    render(<AssetMetadataForm asset={asset} />);
    fireEvent.click(screen.getByRole('button', { name: /Edit metadata/ }));
    await screen.findByRole('heading', { name: 'Edit asset metadata' });
    fireEvent.change(screen.getByLabelText('Tags'), { target: { value: 'bad' } });
    fireEvent.click(screen.getByRole('button', { name: /Save metadata/ }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Tags must be 1-64 non-blank characters',
    );
    expect(screen.getByRole('dialog')).toBeVisible();
    expect(screen.getByLabelText('Tags')).toHaveValue('bad');
    expect(toast).not.toHaveBeenCalled();
    expect(refresh).not.toHaveBeenCalled();
  });
});
