import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { Loader3D } from '@/components/loader-3d';

describe('Loader3D', () => {
  it('renders an accessible 3D loading status with the default label', () => {
    render(<Loader3D />);
    const status = screen.getByRole('status');
    expect(status).toHaveAttribute('aria-live', 'polite');
    expect(status).toHaveTextContent('Loading workspace…');
    expect(status.querySelector('.ds-loader__cube')).toBeInTheDocument();
    expect(status.querySelectorAll('.ds-loader__face')).toHaveLength(6);
  });

  it('supports a custom loading label', () => {
    render(<Loader3D label="Loading DataSentinel…" />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading DataSentinel…');
  });
});
