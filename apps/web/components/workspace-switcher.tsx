'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { Building2, Check, ChevronDown, Loader2 } from 'lucide-react';
import { useToast } from '@/components/toast';
import { Button } from '@/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';
import type { MeResponse } from '@/lib/api/types';

function useWorkspaceSwitcher(me: MeResponse) {
  const router = useRouter();
  const { toast } = useToast();
  const [busy, setBusy] = React.useState<string | null>(null);

  async function switchWorkspace(slug: string) {
    if (slug === me.organization.slug || busy) return;
    setBusy(slug);
    try {
      const { error, response } = await api.POST('/api/v1/auth/switch-organization', {
        body: { organization_slug: slug },
      });
      if (error) {
        const failure = toApiFailure(error, response);
        toast({
          title: 'Could not switch workspace',
          description: failureMessage(failure),
          variant: 'error',
        });
        return;
      }
      toast({
        title: 'Workspace switched',
        description: `Now viewing workspace ${slug}.`,
        variant: 'success',
      });
      router.push('/overview');
      router.refresh();
    } catch {
      toast({
        title: 'Could not switch workspace',
        description: 'Could not reach the DataSentinel API.',
        variant: 'error',
      });
    } finally {
      setBusy(null);
    }
  }

  return { busy, switchWorkspace };
}

export function SidebarWorkspaceSwitcher({ me }: { me: MeResponse }) {
  const { busy, switchWorkspace } = useWorkspaceSwitcher(me);
  if (me.auth_type !== 'session' || me.organizations.length <= 1) {
    return (
      <div className="flex items-center gap-2 text-[12px] font-medium text-sidebar-ink">
        <span className="size-1.5 shrink-0 rounded-full bg-[#5eead4]" aria-hidden />
        <span className="truncate">{me.organization.name}</span>
      </div>
    );
  }
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          className="flex w-full items-center justify-between gap-2 rounded-lg px-1 py-1 text-left text-[12px] font-medium text-sidebar-ink hover:bg-sidebar-raised focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
          aria-label="Switch workspace"
        >
          <span className="flex min-w-0 items-center gap-2">
            <span className="size-1.5 shrink-0 rounded-full bg-[#5eead4]" aria-hidden />
            <span className="truncate">{me.organization.name}</span>
          </span>
          <ChevronDown className="size-3.5 shrink-0 text-sidebar-muted" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-64">
        <DropdownMenuLabel>Switch workspace</DropdownMenuLabel>
        <DropdownMenuSeparator />
        {me.organizations.map((org) => (
          <DropdownMenuItem
            key={org.id}
            disabled={busy !== null || org.id === me.organization.id}
            onSelect={() => void switchWorkspace(org.slug)}
          >
            <Building2 />
            <span className="flex-1 truncate">{org.name}</span>
            {busy === org.slug ? (
              <Loader2 className="animate-spin" />
            ) : org.id === me.organization.id ? (
              <Check className="text-brand" />
            ) : (
              <span className="font-mono text-[10px] uppercase text-muted">{org.role}</span>
            )}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function WorkspaceSwitchButton({ me, slug }: { me: MeResponse; slug: string }) {
  const { busy, switchWorkspace } = useWorkspaceSwitcher(me);
  return (
    <Button
      variant="outline"
      size="sm"
      onClick={() => void switchWorkspace(slug)}
      disabled={busy !== null}
    >
      {busy === slug ? <Loader2 className="animate-spin" /> : null} Switch
    </Button>
  );
}
