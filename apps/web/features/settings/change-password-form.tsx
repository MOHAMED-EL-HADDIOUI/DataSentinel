'use client';

import * as React from 'react';
import { KeyRound, Loader2 } from 'lucide-react';
import { useToast } from '@/components/toast';
import { Button } from '@/components/ui/button';
import { Field, Input } from '@/components/ui/input';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';

export function ChangePasswordForm() {
  const { toast } = useToast();
  const [currentPassword, setCurrentPassword] = React.useState('');
  const [newPassword, setNewPassword] = React.useState('');
  const [confirmPassword, setConfirmPassword] = React.useState('');
  const [busy, setBusy] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (newPassword.length < 8) {
      setError('New password must be at least 8 characters.');
      return;
    }
    if (newPassword !== confirmPassword) {
      setError('New passwords do not match.');
      return;
    }
    setBusy(true);
    try {
      const { error: apiError, response } = await api.POST('/api/v1/auth/change-password', {
        body: { current_password: currentPassword, new_password: newPassword },
      });
      if (apiError) {
        const failure = toApiFailure(apiError, response);
        setError(failureMessage(failure));
        return;
      }
      setCurrentPassword('');
      setNewPassword('');
      setConfirmPassword('');
      toast({
        title: 'Password changed',
        description: 'Other active sessions for your account were signed out.',
        variant: 'success',
      });
    } catch {
      setError('Could not reach the DataSentinel API.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <Field label="Current password" htmlFor="current-password">
        <Input
          id="current-password"
          type="password"
          required
          maxLength={256}
          autoComplete="current-password"
          value={currentPassword}
          onChange={(e) => setCurrentPassword(e.target.value)}
        />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="New password" htmlFor="new-password" hint="At least 8 characters.">
          <Input
            id="new-password"
            type="password"
            required
            minLength={8}
            maxLength={256}
            autoComplete="new-password"
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
          />
        </Field>
        <Field label="Confirm new password" htmlFor="confirm-new-password">
          <Input
            id="confirm-new-password"
            type="password"
            required
            minLength={8}
            maxLength={256}
            autoComplete="new-password"
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
          />
        </Field>
      </div>
      {error ? (
        <p
          role="alert"
          className="rounded-lg border border-[#efc0ba] bg-danger-soft px-3 py-2 text-[12.5px] text-danger"
        >
          {error}
        </p>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" size="sm" disabled={busy}>
          {busy ? <Loader2 className="animate-spin" /> : <KeyRound />} Update password
        </Button>
        <span className="text-[12px] text-muted">
          Changing your password signs out every other active session for your account.
        </span>
      </div>
    </form>
  );
}
