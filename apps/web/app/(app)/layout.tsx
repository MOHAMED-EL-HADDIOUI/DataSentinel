import type { ReactNode } from 'react';
import { AppShell } from '@/components/app-shell';
import { getMe, serverGet } from '@/lib/api/server';
import { Providers } from './providers';

export default async function AppLayout({ children }: { children: ReactNode }) {
  const me = await getMe();
  let openIncidents = 0;
  try {
    const overview = await serverGet<{ incidents: { open_total: number } }>('/api/v1/overview');
    openIncidents = overview.incidents.open_total ?? 0;
  } catch {
    openIncidents = 0;
  }
  return (
    <Providers>
      <AppShell me={me} openIncidents={openIncidents}>
        {children}
      </AppShell>
    </Providers>
  );
}
