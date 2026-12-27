'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { Loader2, Square } from 'lucide-react';
import { Button, type ButtonProps } from '@/components/ui/button';
import { useToast } from '@/components/toast';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';

export function CancelRunButton({
  runId,
  size = 'sm',
  variant = 'destructive-outline',
  className,
}: {
  runId: string;
  size?: ButtonProps['size'];
  variant?: ButtonProps['variant'];
  className?: string;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const [busy, setBusy] = React.useState(false);

  async function cancel() {
    setBusy(true);
    try {
      const { data, error, response } = await api.POST('/api/v1/runs/{run_id}/cancel', {
        params: { path: { run_id: runId } },
      });
      if (error || !data) throw toApiFailure(error, response);
      toast({ title: `Run ${data.status.toLowerCase()}`, variant: 'success' });
      router.refresh();
    } catch (error) {
      const failure =
        error && typeof error === 'object' && 'code' in error && 'status' in error
          ? (error as ReturnType<typeof toApiFailure>)
          : null;
      toast({
        title: 'Could not cancel run',
        description: failure ? failureMessage(failure) : 'Unexpected error',
        variant: 'error',
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Button
      type="button"
      variant={variant}
      size={size}
      onClick={cancel}
      disabled={busy}
      className={className}
    >
      {busy ? <Loader2 className="animate-spin" /> : <Square />}
      Cancel run
    </Button>
  );
}
