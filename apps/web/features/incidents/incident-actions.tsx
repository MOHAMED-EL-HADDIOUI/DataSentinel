'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { CheckCircle2, Eye, Loader2 } from 'lucide-react';
import { useToast } from '@/components/toast';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Field, Textarea } from '@/components/ui/input';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';

export function IncidentActions({
  incidentId,
  state,
  canWrite,
}: {
  incidentId: string;
  state: string;
  canWrite: boolean;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const [ackOpen, setAckOpen] = React.useState(false);
  const [resolveOpen, setResolveOpen] = React.useState(false);
  const [ackNote, setAckNote] = React.useState('');
  const [resolveNote, setResolveNote] = React.useState('');
  const [busy, setBusy] = React.useState<'ack' | 'resolve' | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  if (!canWrite || state === 'RESOLVED') return null;

  async function acknowledge() {
    setBusy('ack');
    setError(null);
    try {
      const {
        data,
        error: apiError,
        response,
      } = await api.POST('/api/v1/incidents/{incident_id}/acknowledge', {
        params: { path: { incident_id: incidentId } },
        body: { note: ackNote.trim() || null },
      });
      if (apiError || !data) throw toApiFailure(apiError, response);
      toast({
        title: 'Incident acknowledged',
        description: 'Your name is recorded on the incident timeline and audit log.',
        variant: 'success',
      });
      setAckOpen(false);
      setAckNote('');
      router.refresh();
    } catch (err) {
      const failure = err as ReturnType<typeof toApiFailure>;
      setError(failure.message ? failureMessage(failure) : 'Unexpected error');
    } finally {
      setBusy(null);
    }
  }

  async function resolve() {
    if (!resolveNote.trim()) {
      setError('A resolution note is required.');
      return;
    }
    setBusy('resolve');
    setError(null);
    try {
      const {
        data,
        error: apiError,
        response,
      } = await api.POST('/api/v1/incidents/{incident_id}/resolve', {
        params: { path: { incident_id: incidentId } },
        body: { note: resolveNote.trim() },
      });
      if (apiError || !data) throw toApiFailure(apiError, response);
      toast({
        title: 'Incident resolved',
        description: 'Resolution note saved to the incident timeline.',
        variant: 'success',
      });
      setResolveOpen(false);
      setResolveNote('');
      router.refresh();
    } catch (err) {
      const failure = err as ReturnType<typeof toApiFailure>;
      setError(failure.message ? failureMessage(failure) : 'Unexpected error');
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="flex items-center gap-2">
      {state === 'OPEN' ? (
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            setError(null);
            setAckOpen(true);
          }}
        >
          <Eye /> Acknowledge
        </Button>
      ) : null}
      <Button
        size="sm"
        onClick={() => {
          setError(null);
          setResolveOpen(true);
        }}
      >
        <CheckCircle2 /> Resolve
      </Button>

      <Dialog open={ackOpen} onOpenChange={setAckOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Acknowledge incident</DialogTitle>
            <DialogDescription>
              Acknowledging tells the team someone is investigating. The incident stays open and
              recurring failures keep updating it.
            </DialogDescription>
          </DialogHeader>
          <Field label="Note (optional)" htmlFor="ack-note">
            <Textarea
              id="ack-note"
              maxLength={1000}
              placeholder="e.g. triaging upstream export with the data platform team"
              value={ackNote}
              onChange={(e) => setAckNote(e.target.value)}
            />
          </Field>
          {error ? <p className="text-[13px] text-danger">{error}</p> : null}
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setAckOpen(false)}>
              Cancel
            </Button>
            <Button size="sm" onClick={acknowledge} disabled={busy !== null}>
              {busy === 'ack' ? <Loader2 className="animate-spin" /> : <Eye />}
              Acknowledge
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={resolveOpen} onOpenChange={setResolveOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Resolve incident</DialogTitle>
            <DialogDescription>
              Resolving records what fixed or mitigated the problem. If the check fails again later,
              a new incident opens.
            </DialogDescription>
          </DialogHeader>
          <Field
            label="Resolution note"
            htmlFor="resolve-note"
            hint="Required. Describe the fix, backfill or mitigation."
          >
            <Textarea
              id="resolve-note"
              maxLength={1000}
              required
              placeholder="e.g. Backfilled missing order ids and added a NOT NULL guard at ingestion."
              value={resolveNote}
              onChange={(e) => setResolveNote(e.target.value)}
            />
          </Field>
          {error ? <p className="text-[13px] text-danger">{error}</p> : null}
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => setResolveOpen(false)}>
              Cancel
            </Button>
            <Button size="sm" onClick={resolve} disabled={busy !== null}>
              {busy === 'resolve' ? <Loader2 className="animate-spin" /> : <CheckCircle2 />}
              Resolve incident
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
