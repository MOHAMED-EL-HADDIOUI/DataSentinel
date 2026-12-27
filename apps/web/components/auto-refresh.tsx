'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';

/**
 * Periodically refreshes server components while a run is in a non-terminal state.
 */
export function AutoRefresh({
  active,
  intervalMs = 1500,
}: {
  active: boolean;
  intervalMs?: number;
}) {
  const router = useRouter();
  React.useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => {
      router.refresh();
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [active, intervalMs, router]);
  return null;
}
