'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { Loader2, Power } from 'lucide-react';
import { useToast } from '@/components/toast';
import { Button } from '@/components/ui/button';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';

export function ContractStatusToggle({
  contractId,
  status,
  canWrite,
}: {
  contractId: string;
  status: string;
  canWrite: boolean;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const [busy, setBusy] = React.useState(false);
  const next = status === 'ACTIVE' ? 'DISABLED' : 'ACTIVE';
  async function toggle() {
    setBusy(true);
    try {
      const { data, error, response } = await api.POST('/api/v1/contracts/{contract_id}/status', {
        params: { path: { contract_id: contractId } },
        body: { status: next },
      });
      if (error || !data) throw toApiFailure(error, response);
      toast({
        title: `Contract ${data.status.toLowerCase()}`,
        description:
          data.status === 'ACTIVE'
            ? 'Scheduled runs and manual runs are enabled.'
            : 'Runs are blocked until the contract is re-enabled.',
        variant: 'success',
      });
      router.refresh();
    } catch (error) {
      const failure = error as ReturnType<typeof toApiFailure>;
      toast({
        title: 'Could not update contract status',
        description: failure.message ? failureMessage(failure) : 'Unexpected error',
        variant: 'error',
      });
    } finally {
      setBusy(false);
    }
  }
  return (
    <Button variant="outline" size="sm" onClick={toggle} disabled={busy || !canWrite}>
      {busy ? <Loader2 className="animate-spin" /> : <Power />}
      {status === 'ACTIVE' ? 'Disable' : 'Enable'}
    </Button>
  );
}
