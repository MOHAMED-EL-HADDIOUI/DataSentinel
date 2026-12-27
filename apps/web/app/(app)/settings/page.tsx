import type { Metadata } from 'next';
import { Building2, KeyRound, PencilLine, ScrollText, UserRound } from 'lucide-react';
import { KeyValueGrid } from '@/components/json-block';
import { LinkTabs } from '@/components/link-tabs';
import { PageHeader } from '@/components/page-header';
import { RefreshButton } from '@/components/refresh-button';
import { WorkspaceSwitchButton } from '@/components/workspace-switcher';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { TBody, TD, TH, THead, Table, TableWrap } from '@/components/ui/table';
import { ApiKeysManager } from '@/features/settings/api-keys-manager';
import { ChangePasswordForm } from '@/features/settings/change-password-form';
import { CreateOrganizationForm } from '@/features/settings/create-organization-form';
import { MembersManager } from '@/features/settings/members-manager';
import { NotificationsManager } from '@/features/settings/notifications-manager';
import { ProfileForm } from '@/features/settings/profile-form';
import { RetentionManager } from '@/features/settings/retention-manager';
import { WorkspaceRenameForm } from '@/features/settings/workspace-rename-form';
import { InvitationsManager } from '@/features/settings/invitations-manager';
import { getMe, serverGet } from '@/lib/api/server';
import type {
  ApiKeyOut,
  AuditEventOut,
  ChannelOut,
  DeliveryOut,
  MemberOut,
  InvitationOut,
  WorkspaceOut,
} from '@/lib/api/types';
import { formatDateTime, shortId } from '@/lib/format';
import { can } from '@/lib/permissions';

export const metadata: Metadata = { title: 'Settings' };

type TabKey = 'workspace' | 'members' | 'api-keys' | 'notifications' | 'audit';

export default async function SettingsPage({
  searchParams,
}: {
  searchParams: Promise<{ tab?: string }>;
}) {
  const { tab: rawTab } = await searchParams;
  const me = await getMe();
  const canMembers = can(me.permissions, 'members:read');
  const canKeys = can(me.permissions, 'apikeys:read');
  const canNotifications = can(me.permissions, 'notifications:read');
  const canAudit = can(me.permissions, 'audit:read');
  const tabs: { key: TabKey; label: string; href: string }[] = [
    { key: 'workspace', label: 'Workspace', href: '/settings?tab=workspace' },
    ...(canMembers
      ? [{ key: 'members' as TabKey, label: 'Members', href: '/settings?tab=members' }]
      : []),
    ...(canKeys
      ? [{ key: 'api-keys' as TabKey, label: 'API keys', href: '/settings?tab=api-keys' }]
      : []),
    ...(canNotifications
      ? [
          {
            key: 'notifications' as TabKey,
            label: 'Notifications',
            href: '/settings?tab=notifications',
          },
        ]
      : []),
    ...(canAudit
      ? [{ key: 'audit' as TabKey, label: 'Audit log', href: '/settings?tab=audit' }]
      : []),
  ];
  const requested = (rawTab as TabKey | undefined) ?? 'workspace';
  const active: TabKey = tabs.some((t) => t.key === requested) ? requested : 'workspace';

  const members = active === 'members' ? await serverGet<MemberOut[]>('/api/v1/members') : [];
  const apiKeys =
    active === 'api-keys'
      ? (await serverGet<{ items: ApiKeyOut[] }>('/api/v1/api-keys?limit=100')).items
      : [];
  const channels =
    active === 'notifications'
      ? (await serverGet<{ items: ChannelOut[] }>('/api/v1/notification-channels?limit=100')).items
      : [];
  const deliveries =
    active === 'notifications'
      ? (await serverGet<{ items: DeliveryOut[] }>('/api/v1/notification-deliveries?limit=50'))
          .items
      : [];
  const auditEvents =
    active === 'audit'
      ? (await serverGet<{ items: AuditEventOut[] }>('/api/v1/audit-events?limit=50')).items
      : [];
  const workspace =
    active === 'workspace' ? await serverGet<WorkspaceOut>('/api/v1/workspace') : null;
  const invitations =
    active === 'members' ? await serverGet<InvitationOut[]>('/api/v1/invitations?limit=100') : [];

  return (
    <div>
      <PageHeader
        eyebrow="Administration"
        title="Settings"
        description="Workspace identity, roles, machine access, alerting channels and the audit trail of sensitive actions."
        actions={<RefreshButton />}
      />
      <LinkTabs active={active} tabs={tabs} />

      <div className="mt-6">
        {active === 'workspace' ? (
          <div className="grid gap-5 xl:grid-cols-[1.25fr_1fr]">
            <div className="space-y-5">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <UserRound className="size-4 text-brand" /> Your identity
                  </CardTitle>
                  <CardDescription>Authentication details for the current session.</CardDescription>
                </CardHeader>
                <CardContent className="space-y-5">
                  <KeyValueGrid
                    columns={2}
                    items={[
                      { label: 'Display name', value: me.display_name },
                      { label: 'Email', value: me.email },
                      { label: 'Workspace', value: me.organization.name },
                      {
                        label: 'Workspace slug',
                        value: <span className="font-mono">{me.organization.slug}</span>,
                      },
                      {
                        label: 'Role',
                        value: (
                          <Badge variant="outline" className="font-mono">
                            {me.role}
                          </Badge>
                        ),
                      },
                      {
                        label: 'Auth method',
                        value:
                          me.auth_type === 'api_key'
                            ? 'API key (Bearer)'
                            : 'Session cookie + CSRF token',
                      },
                      {
                        label: 'User ID',
                        value: <span className="font-mono text-[12px]">{me.user_id}</span>,
                      },
                      { label: 'Permissions', value: `${me.permissions.length} granted` },
                    ]}
                  />
                  <div>
                    <div className="mb-2 text-[10.5px] font-semibold uppercase tracking-[0.12em] text-muted">
                      Granted permissions
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {me.permissions.map((permission) => (
                        <Badge
                          key={permission}
                          variant="neutral"
                          size="sm"
                          className="font-mono font-normal"
                        >
                          {permission}
                        </Badge>
                      ))}
                    </div>
                  </div>
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <PencilLine className="size-4 text-brand" /> Your profile
                  </CardTitle>
                  <CardDescription>
                    How your name appears to other members of your workspaces.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {me.auth_type === 'session' ? (
                    <ProfileForm key={me.display_name} initialDisplayName={me.display_name} />
                  ) : (
                    <p className="text-[13px] text-muted">
                      API keys cannot update a user profile. Sign in with your account to change
                      your display name.
                    </p>
                  )}
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <KeyRound className="size-4 text-brand" /> Change password
                  </CardTitle>
                  <CardDescription>
                    Rotate your account password. Other active sessions for your account are signed
                    out; the current session stays signed in.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {me.auth_type === 'session' ? (
                    <ChangePasswordForm />
                  ) : (
                    <p className="text-[13px] text-muted">
                      API keys cannot change the account password. Sign in with your email and
                      password to rotate it.
                    </p>
                  )}
                </CardContent>
              </Card>
            </div>
            <div className="space-y-5">
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <Building2 className="size-4 text-brand" /> Workspaces
                  </CardTitle>
                  <CardDescription>
                    Every workspace your account belongs to. Switch between workspaces without
                    signing out; the active session is re-scoped to the selected workspace.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <ul className="divide-y divide-line">
                    {me.organizations.map((org) => (
                      <li
                        key={org.id}
                        className="flex items-center justify-between gap-3 py-2.5 first:pt-0 last:pb-0"
                      >
                        <div className="min-w-0">
                          <div className="truncate text-[13.5px] font-medium text-ink">
                            {org.name}
                          </div>
                          <div className="font-mono text-[11.5px] text-muted">{org.slug}</div>
                        </div>
                        <div className="flex items-center gap-2">
                          {org.id === me.organization.id ? (
                            <Badge variant="brand" size="sm">
                              current
                            </Badge>
                          ) : me.auth_type === 'session' ? (
                            <WorkspaceSwitchButton me={me} slug={org.slug} />
                          ) : null}
                          <Badge variant="outline" size="sm" className="font-mono">
                            {org.role}
                          </Badge>
                        </div>
                      </li>
                    ))}
                  </ul>
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <PencilLine className="size-4 text-brand" /> Rename workspace
                  </CardTitle>
                  <CardDescription>
                    Change the name shown in the dashboard and exports without changing the
                    workspace slug.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  <WorkspaceRenameForm
                    key={`${workspace?.name ?? me.organization.name}:${workspace?.slug ?? me.organization.slug}`}
                    initialName={workspace?.name ?? me.organization.name}
                    slug={workspace?.slug ?? me.organization.slug}
                    canWrite={can(me.permissions, 'organization:write')}
                  />
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle className="flex items-center gap-2">
                    <ScrollText className="size-4 text-brand" /> Data retention & export
                  </CardTitle>
                  <CardDescription>
                    Configure how long completed runs, profiles, observations, resolved incidents
                    and audit events are kept. Empty means kept indefinitely; the hourly worker
                    purges only expired rows. Export downloads a secret-free JSON snapshot.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {workspace ? (
                    <RetentionManager
                      retention={workspace.retention}
                      canWrite={can(me.permissions, 'organization:write')}
                      canExport={can(me.permissions, 'audit:read')}
                    />
                  ) : null}
                </CardContent>
              </Card>
              <Card>
                <CardHeader>
                  <CardTitle>Create a workspace</CardTitle>
                  <CardDescription>
                    Available to signed-in users. The creator becomes the workspace OWNER.
                  </CardDescription>
                </CardHeader>
                <CardContent>
                  {me.auth_type === 'session' ? (
                    <CreateOrganizationForm />
                  ) : (
                    <p className="text-[13px] text-muted">
                      API keys cannot create organizations. Sign in with a user account to create
                      one.
                    </p>
                  )}
                </CardContent>
              </Card>
            </div>
          </div>
        ) : null}

        {active === 'members' ? (
          <>
            <MembersManager
              members={members}
              canWrite={can(me.permissions, 'members:write')}
              currentUserId={me.user_id}
              myRole={me.role}
            />
            <InvitationsManager
              invitations={invitations}
              canWrite={can(me.permissions, 'members:write')}
              myRole={me.role}
            />
          </>
        ) : null}

        {active === 'api-keys' ? (
          <ApiKeysManager
            keys={apiKeys}
            scopes={me.permissions}
            myRole={me.role}
            canWrite={can(me.permissions, 'apikeys:write')}
          />
        ) : null}

        {active === 'notifications' ? (
          <NotificationsManager
            channels={channels}
            deliveries={deliveries}
            canWrite={can(me.permissions, 'notifications:write')}
          />
        ) : null}

        {active === 'audit' ? (
          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <ScrollText className="size-4 text-brand" /> Audit log
              </CardTitle>
              <CardDescription>
                The 50 most recent sensitive actions in this workspace. Metadata never contains
                secrets or raw data.
              </CardDescription>
            </CardHeader>
            <CardContent className="px-0 pb-0">
              {auditEvents.length === 0 ? (
                <p className="px-5 pb-5 text-[13px] text-muted">No audit events recorded yet.</p>
              ) : (
                <TableWrap className="rounded-none border-x-0 border-b-0 shadow-none">
                  <Table className="min-w-[860px]">
                    <THead>
                      <tr>
                        <TH>Timestamp</TH>
                        <TH>Action</TH>
                        <TH>Target</TH>
                        <TH>Actor</TH>
                        <TH>Safe metadata</TH>
                      </tr>
                    </THead>
                    <TBody>
                      {auditEvents.map((event) => (
                        <tr key={event.id} className="align-top hover:bg-paper/70">
                          <TD>
                            <span className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
                              {formatDateTime(event.created_at)}
                            </span>
                          </TD>
                          <TD>
                            <Badge variant="outline" className="font-mono">
                              {event.action}
                            </Badge>
                          </TD>
                          <TD>
                            <span className="font-mono text-[12px] text-ink-soft">
                              {event.target_type}
                            </span>
                            <div className="font-mono text-[10.5px] text-muted">
                              {shortId(event.target_id, 14)}
                            </div>
                          </TD>
                          <TD>
                            <span className="font-mono text-[11.5px] text-muted">
                              {event.actor_id ? shortId(event.actor_id, 12) : 'system'}
                            </span>
                          </TD>
                          <TD>
                            <span className="block max-w-[320px] break-words font-mono text-[11.5px] text-ink-soft">
                              {Object.keys(event.metadata_safe_json ?? {}).length > 0
                                ? JSON.stringify(event.metadata_safe_json)
                                : '—'}
                            </span>
                          </TD>
                        </tr>
                      ))}
                    </TBody>
                  </Table>
                </TableWrap>
              )}
            </CardContent>
          </Card>
        ) : null}
      </div>
    </div>
  );
}
