'use client';

import * as React from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import {
  Blocks,
  Cable,
  ChevronDown,
  Database,
  FileCheck2,
  GitBranch,
  LayoutDashboard,
  ListChecks,
  LogOut,
  Menu,
  Settings,
  ShieldCheck,
  Siren,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { SidebarWorkspaceSwitcher } from '@/components/workspace-switcher';
import { Dialog, DialogContent, DialogTitle, DialogTrigger } from '@/components/ui/dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { api } from '@/lib/api/client';
import type { MeResponse } from '@/lib/api/types';
import { cn } from '@/lib/utils';

type NavItem = {
  href: string;
  label: string;
  icon: React.ComponentType<{ className?: string }>;
  badge?: number;
};
type NavGroup = { label: string; items: NavItem[] };

function buildNav(openIncidents: number): NavGroup[] {
  return [
    {
      label: 'Monitor',
      items: [
        { href: '/overview', label: 'Overview', icon: LayoutDashboard },
        { href: '/incidents', label: 'Incidents', icon: Siren, badge: openIncidents },
      ],
    },
    {
      label: 'Catalog',
      items: [
        { href: '/assets', label: 'Data Assets', icon: Database },
        { href: '/sources', label: 'Data Sources', icon: Cable },
        { href: '/lineage', label: 'Lineage', icon: GitBranch },
      ],
    },
    {
      label: 'Quality',
      items: [
        { href: '/contracts', label: 'Contracts & Checks', icon: FileCheck2 },
        { href: '/runs', label: 'Runs', icon: ListChecks },
      ],
    },
    {
      label: 'Configure',
      items: [
        { href: '/integrations', label: 'Integrations', icon: Blocks },
        { href: '/settings', label: 'Settings', icon: Settings },
      ],
    },
  ];
}

function BrandMark() {
  return (
    <Link href="/overview" className="flex items-center gap-3 rounded-lg px-2 py-1.5">
      <span className="flex size-9 items-center justify-center rounded-xl bg-brand text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.2)]">
        <ShieldCheck className="size-5" />
      </span>
      <span className="flex flex-col leading-tight">
        <span className="text-[15px] font-semibold tracking-tight text-white">DataSentinel</span>
        <span className="text-[11px] font-medium uppercase tracking-[0.16em] text-sidebar-muted">
          Quality control plane
        </span>
      </span>
    </Link>
  );
}

function NavLinks({
  groups,
  pathname,
  onNavigate,
}: {
  groups: NavGroup[];
  pathname: string;
  onNavigate?: () => void;
}) {
  return (
    <nav className="flex flex-1 flex-col gap-6 overflow-y-auto px-2 py-4" aria-label="Primary">
      {groups.map((group) => (
        <div key={group.label}>
          <div className="px-3 pb-2 text-[10px] font-semibold uppercase tracking-[0.18em] text-sidebar-muted/80">
            {group.label}
          </div>
          <ul className="space-y-0.5">
            {group.items.map((item) => {
              const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
              const Icon = item.icon;
              return (
                <li key={item.href}>
                  <Link
                    href={item.href}
                    onClick={onNavigate}
                    aria-current={active ? 'page' : undefined}
                    className={cn(
                      'group relative flex items-center gap-2.5 rounded-lg px-3 py-2 text-[13.5px] font-medium transition-colors',
                      active
                        ? 'bg-sidebar-raised text-white'
                        : 'text-sidebar-ink/80 hover:bg-sidebar-raised/60 hover:text-white',
                    )}
                  >
                    {active ? (
                      <span
                        className="absolute left-0 top-1/2 h-4 w-[3px] -translate-y-1/2 rounded-r bg-[#5eead4]"
                        aria-hidden
                      />
                    ) : null}
                    <Icon
                      className={cn(
                        'size-4 shrink-0',
                        active
                          ? 'text-[#5eead4]'
                          : 'text-sidebar-muted group-hover:text-sidebar-ink',
                      )}
                    />
                    <span className="flex-1">{item.label}</span>
                    {item.badge && item.badge > 0 ? (
                      <span className="rounded-full bg-danger px-1.5 py-0.5 font-mono text-[10px] font-semibold leading-none text-white">
                        {item.badge}
                      </span>
                    ) : null}
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );
}

const SECTION_TITLES: [string, string][] = [
  ['/overview', 'Overview'],
  ['/incidents', 'Incidents'],
  ['/assets', 'Data Assets'],
  ['/sources', 'Data Sources'],
  ['/lineage', 'Lineage'],
  ['/contracts', 'Contracts & Checks'],
  ['/runs', 'Runs'],
  ['/integrations', 'Integrations'],
  ['/settings', 'Settings'],
];

export function AppShell({
  me,
  openIncidents,
  children,
}: {
  me: MeResponse;
  openIncidents: number;
  children: React.ReactNode;
}) {
  const pathname = usePathname();
  const router = useRouter();
  const [mobileOpen, setMobileOpen] = React.useState(false);
  const groups = React.useMemo(() => buildNav(openIncidents), [openIncidents]);
  const section =
    SECTION_TITLES.find(
      ([prefix]) => pathname === prefix || pathname.startsWith(`${prefix}/`),
    )?.[1] ?? 'DataSentinel';

  async function logout() {
    await api.POST('/api/v1/auth/logout');
    router.push('/login');
    router.refresh();
  }

  return (
    <div className="min-h-screen lg:grid lg:grid-cols-[256px_1fr]">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[200] focus:rounded-lg focus:bg-paper focus:px-3 focus:py-2 focus:text-sm focus:shadow-pop"
      >
        Skip to content
      </a>
      {/* Desktop sidebar */}
      <aside className="sticky top-0 hidden h-screen flex-col bg-sidebar lg:flex">
        <div className="px-4 pt-5">
          <BrandMark />
        </div>
        <NavLinks groups={groups} pathname={pathname} />
        <div className="mx-4 mb-4 rounded-xl border border-sidebar-line bg-sidebar-raised/60 px-3.5 py-3">
          <SidebarWorkspaceSwitcher me={me} />
          <div className="mt-1 flex items-center justify-between text-[11px] text-sidebar-muted">
            <span>v0.1.0 · Apache-2.0</span>
            <span className="font-mono">{me.role.toLowerCase()}</span>
          </div>
        </div>
      </aside>

      <div className="flex min-w-0 flex-col">
        {/* Top bar */}
        <header className="sticky top-0 z-30 flex h-14 items-center justify-between gap-3 border-b border-line bg-canvas/85 px-4 backdrop-blur-md sm:px-6 lg:px-8">
          <div className="flex items-center gap-2.5">
            <Dialog open={mobileOpen} onOpenChange={setMobileOpen}>
              <DialogTrigger asChild>
                <Button
                  variant="outline"
                  size="icon"
                  className="lg:hidden"
                  aria-label="Open navigation"
                >
                  <Menu />
                </Button>
              </DialogTrigger>
              <DialogContent className="left-0 top-0 h-full max-h-full w-72 max-w-[80vw] translate-x-0 translate-y-0 grid-rows-[auto_1fr_auto] gap-0 rounded-none rounded-r-2xl border-y-0 border-l-0 bg-sidebar p-0 text-sidebar-ink">
                <DialogTitle className="sr-only">Navigation</DialogTitle>
                <div className="px-4 pt-5">
                  <BrandMark />
                </div>
                <NavLinks
                  groups={groups}
                  pathname={pathname}
                  onNavigate={() => setMobileOpen(false)}
                />
              </DialogContent>
            </Dialog>
            <div className="flex min-w-0 items-center gap-2 text-sm">
              <span className="hidden text-muted sm:inline">Workspace</span>
              <span className="hidden text-line-strong sm:inline">/</span>
              <span className="truncate font-medium text-ink">{section}</span>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <Badge
              variant="outline"
              className="hidden gap-1.5 font-mono text-[11px] sm:inline-flex"
            >
              <span className="size-1.5 rounded-full bg-ok" aria-hidden />
              {me.organization.slug}
            </Badge>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="sm" className="gap-2 px-2">
                  <span className="flex size-6 items-center justify-center rounded-full bg-ink text-[10px] font-semibold uppercase text-white">
                    {me.display_name.slice(0, 2)}
                  </span>
                  <span className="hidden max-w-32 truncate sm:inline">{me.display_name}</span>
                  <ChevronDown className="size-3.5 text-muted" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-60">
                <DropdownMenuLabel className="space-y-0.5">
                  <div className="text-[13px] font-medium text-ink">{me.display_name}</div>
                  <div className="truncate font-normal text-muted">{me.email}</div>
                  <div className="pt-1 font-mono text-[11px] uppercase tracking-wide text-brand">
                    {me.role} · {me.auth_type === 'api_key' ? 'API key' : 'Session'}
                  </div>
                </DropdownMenuLabel>
                <DropdownMenuSeparator />
                <DropdownMenuItem asChild>
                  <Link href="/settings">
                    <Settings />
                    Workspace settings
                  </Link>
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  onSelect={() => void logout()}
                  className="text-danger focus:text-danger"
                >
                  <LogOut />
                  Sign out
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </header>
        <main
          id="main-content"
          className="mx-auto w-full max-w-[1400px] flex-1 px-4 py-6 sm:px-6 lg:px-8 lg:py-8"
        >
          {children}
        </main>
      </div>
    </div>
  );
}
