'use client';

import { useEffect } from 'react';
import { AlertTriangle, RotateCcw } from 'lucide-react';
import { Button } from '@/components/ui/button';

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <div className="flex min-h-[70vh] items-center justify-center px-6">
      <div className="max-w-md rounded-2xl border border-line bg-surface p-8 text-center shadow-card">
        <div className="mx-auto mb-4 flex size-12 items-center justify-center rounded-2xl bg-danger-soft text-danger">
          <AlertTriangle className="size-6" />
        </div>
        <h1 className="text-xl font-semibold tracking-tight">The control plane hit a snag</h1>
        <p className="mt-2 text-sm leading-relaxed text-muted">
          The page failed to load data from the DataSentinel API. Check that the API and PostgreSQL
          are running, then try again. Request ID:{' '}
          <span className="font-mono">{error.digest ?? 'n/a'}</span>
        </p>
        <Button className="mt-5" onClick={() => reset()}>
          <RotateCcw /> Try again
        </Button>
      </div>
    </div>
  );
}
