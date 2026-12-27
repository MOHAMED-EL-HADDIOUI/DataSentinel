'use client';

import * as React from 'react';
import Link from 'next/link';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  Cable,
  CheckCircle2,
  Database,
  Loader2,
  MoreHorizontal,
  Pencil,
  PlugZap,
  Plus,
  Search,
  XCircle,
} from 'lucide-react';
import { EmptyState } from '@/components/empty-state';
import { TriggerRunButton } from '@/components/trigger-run-button';
import { useToast } from '@/components/toast';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Field, Input, Select } from '@/components/ui/input';
import { TBody, TD, TH, THead, Table, TableSkeleton, TableWrap } from '@/components/ui/table';
import { StatusBadge } from '@/components/status-badge';
import { api, failureMessage, toApiFailure, type ApiFailure } from '@/lib/api/client';
import type { ConnectionTestOut, SourceOut } from '@/lib/api/types';
import { formatDateTime, formatDurationFromMs } from '@/lib/format';

type SourceType = 'postgres' | 'mysql' | 's3' | 'csv' | 'parquet' | 'jsonl' | 'duckdb' | 'sqlite';

type FormState = {
  name: string;
  type: SourceType;
  host: string;
  port: string;
  database: string;
  user: string;
  sslmode: string;
  sslCa: string;
  password: string;
  path: string;
  bucket: string;
  prefix: string;
  region: string;
  endpointUrl: string;
  accessKeyId: string;
  secretAccessKey: string;
  sessionToken: string;
};

const EMPTY_FORM: FormState = {
  name: '',
  type: 'csv',
  host: 'localhost',
  port: '5432',
  database: '',
  user: '',
  sslmode: 'prefer',
  sslCa: '',
  password: '',
  path: 'examples/sample-data',
  bucket: '',
  prefix: '',
  region: 'us-east-1',
  endpointUrl: '',
  accessKeyId: '',
  secretAccessKey: '',
  sessionToken: '',
};

function configSummary(source: SourceOut): string {
  const cfg = source.config_safe_json as Record<string, unknown>;
  if (source.type === 'postgres' || source.type === 'mysql') {
    const defaultPort = source.type === 'mysql' ? 3306 : 5432;
    return `${String(cfg.host ?? '')}:${String(cfg.port ?? defaultPort)}/${String(cfg.database ?? '')} · ${String(cfg.user ?? '')} · ssl=${String(cfg.sslmode ?? 'prefer')}`;
  }
  if (source.type === 's3') {
    const prefix = String(cfg.prefix ?? '');
    return `s3://${String(cfg.bucket ?? '')}/${prefix}`.replace(/\/$/, '');
  }
  return String(cfg.path ?? '—');
}

function sourceTypeLabel(type: string) {
  if (type === 'postgres') return 'PostgreSQL';
  if (type === 'mysql') return 'MySQL';
  if (type === 'jsonl') return 'JSON Lines';
  if (type === 'duckdb') return 'DuckDB';
  if (type === 's3') return 'S3 (CSV/Parquet/JSONL)';
  if (type === 'sqlite') return 'SQLite';
  if (type === 'csv') return 'CSV files';
  if (type === 'parquet') return 'Parquet files';
  return type;
}

function SourceFormDialog({
  open,
  onOpenChange,
  editing,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  editing: SourceOut | null;
  onSaved: () => void;
}) {
  const { toast } = useToast();
  const [form, setForm] = React.useState<FormState>(() => {
    if (!editing) return EMPTY_FORM;
    const cfg = editing.config_safe_json as Record<string, unknown>;
    const defaultPort = editing.type === 'mysql' ? 3306 : 5432;
    return {
      name: editing.name,
      type: editing.type as SourceType,
      host: String(cfg.host ?? 'localhost'),
      port: String(cfg.port ?? defaultPort),
      database: String(cfg.database ?? ''),
      user: String(cfg.user ?? ''),
      sslmode: String(cfg.sslmode ?? 'prefer'),
      sslCa: String(cfg.ssl_ca ?? ''),
      password: '',
      path: String(cfg.path ?? ''),
      bucket: String(cfg.bucket ?? ''),
      prefix: String(cfg.prefix ?? ''),
      region: String(cfg.region ?? 'us-east-1'),
      endpointUrl: String(cfg.endpoint_url ?? ''),
      accessKeyId: '',
      secretAccessKey: '',
      sessionToken: '',
    };
  });
  const [busy, setBusy] = React.useState(false);
  const [failure, setFailure] = React.useState<ApiFailure | null>(null);

  function update<K extends keyof FormState>(key: K, value: FormState[K]) {
    setForm((current) => ({ ...current, [key]: value }));
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setFailure(null);
    try {
      let configSafe: Record<string, unknown>;
      let secret: Record<string, string> | null = null;
      if (form.type === 'postgres' || form.type === 'mysql') {
        const isMysql = form.type === 'mysql';
        configSafe = {
          host: form.host.trim(),
          port: Number(form.port) || (isMysql ? 3306 : 5432),
          database: form.database.trim(),
          user: form.user.trim(),
          sslmode: form.sslmode,
          ...(isMysql && form.sslCa.trim() ? { ssl_ca: form.sslCa.trim() } : {}),
        };
        if (form.password) secret = { password: form.password };
        if (!editing && !form.password) {
          setFailure({
            code: 'missing_secret',
            message: `Enter the ${isMysql ? 'MySQL' : 'PostgreSQL'} password. It is encrypted at rest and never returned by the API.`,
            status: 0,
            fieldErrors: [],
          });
          setBusy(false);
          return;
        }
      } else if (form.type === 's3') {
        configSafe = {
          bucket: form.bucket.trim(),
          prefix: form.prefix.trim(),
          region: form.region.trim() || 'us-east-1',
          ...(form.endpointUrl.trim() ? { endpoint_url: form.endpointUrl.trim() } : {}),
        };
        const hasCredentialPair = Boolean(form.accessKeyId.trim() || form.secretAccessKey.trim());
        if (hasCredentialPair && (!form.accessKeyId.trim() || !form.secretAccessKey.trim())) {
          setFailure({
            code: 'missing_secret',
            message: 'Enter both the access key ID and secret access key.',
            status: 0,
            fieldErrors: [],
          });
          setBusy(false);
          return;
        }
        if (!editing && !hasCredentialPair) {
          setFailure({
            code: 'missing_secret',
            message:
              'Enter the S3 access key ID and secret access key. They are encrypted at rest and never returned by the API.',
            status: 0,
            fieldErrors: [],
          });
          setBusy(false);
          return;
        }
        if (hasCredentialPair) {
          secret = {
            access_key_id: form.accessKeyId.trim(),
            secret_access_key: form.secretAccessKey.trim(),
            ...(form.sessionToken.trim() ? { session_token: form.sessionToken.trim() } : {}),
          };
        }
      } else {
        configSafe = { path: form.path.trim() };
      }
      if (editing) {
        const { error, response } = await api.PATCH('/api/v1/data-sources/{source_id}', {
          params: { path: { source_id: editing.id } },
          body: {
            expected_version: editing.version,
            name: form.name.trim(),
            config_safe: configSafe,
            secret,
          },
        });
        if (error) {
          setFailure(toApiFailure(error, response));
          return;
        }
        toast({
          title: 'Data source updated',
          description: 'Connection settings were saved and the status reset to UNTESTED.',
          variant: 'success',
        });
      } else {
        const { error, response } = await api.POST('/api/v1/data-sources', {
          body: { name: form.name.trim(), type: form.type, config_safe: configSafe, secret },
        });
        if (error) {
          setFailure(toApiFailure(error, response));
          return;
        }
        toast({
          title: 'Data source registered',
          description: 'Test the connection, then run discovery to catalogue assets.',
          variant: 'success',
        });
      }
      onOpenChange(false);
      onSaved();
    } catch {
      setFailure({
        code: 'network_error',
        message: 'Could not reach the DataSentinel API.',
        status: 0,
        fieldErrors: [],
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle>{editing ? 'Edit data source' : 'Add a data source'}</DialogTitle>
          <DialogDescription>
            Credentials are encrypted with Fernet before storage and are never returned by the API
            or written to logs.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="grid gap-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Name" htmlFor="source-name" hint="Unique within this workspace.">
              <Input
                id="source-name"
                required
                maxLength={120}
                placeholder="e.g. warehouse"
                value={form.name}
                onChange={(e) => update('name', e.target.value)}
              />
            </Field>
            <Field label="Source type" htmlFor="source-type">
              <Select
                id="source-type"
                value={form.type}
                disabled={Boolean(editing)}
                onChange={(e) => {
                  const next = e.target.value as SourceType;
                  setForm((current) => ({
                    ...current,
                    type: next,
                    port:
                      next === 'mysql' && (current.port === '' || current.port === '5432')
                        ? '3306'
                        : next === 'postgres' && (current.port === '' || current.port === '3306')
                          ? '5432'
                          : current.port,
                  }));
                }}
              >
                <option value="postgres">PostgreSQL</option>
                <option value="mysql">MySQL</option>
                <option value="csv">Local CSV files</option>
                <option value="parquet">Local Parquet files</option>
                <option value="jsonl">Local JSON Lines files</option>
                <option value="duckdb">DuckDB database file</option>
                <option value="sqlite">SQLite database file</option>
                <option value="s3">S3 object storage (CSV/Parquet/JSONL)</option>
              </Select>
            </Field>
          </div>

          {form.type === 's3' ? (
            <>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Bucket" htmlFor="s3-bucket">
                  <Input
                    id="s3-bucket"
                    required
                    placeholder="analytics-exports"
                    value={form.bucket}
                    onChange={(e) => update('bucket', e.target.value)}
                  />
                </Field>
                <Field
                  label="Prefix (optional)"
                  htmlFor="s3-prefix"
                  hint="Only objects under this prefix are catalogued."
                >
                  <Input
                    id="s3-prefix"
                    placeholder="data/"
                    value={form.prefix}
                    onChange={(e) => update('prefix', e.target.value)}
                  />
                </Field>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Region" htmlFor="s3-region">
                  <Input
                    id="s3-region"
                    placeholder="us-east-1"
                    value={form.region}
                    onChange={(e) => update('region', e.target.value)}
                  />
                </Field>
                <Field
                  label="Endpoint URL (optional)"
                  htmlFor="s3-endpoint"
                  hint="For S3-compatible storage (MinIO, R2, Spaces…). Leave empty for AWS S3."
                >
                  <Input
                    id="s3-endpoint"
                    type="url"
                    placeholder="https://s3.example.com"
                    value={form.endpointUrl}
                    onChange={(e) => update('endpointUrl', e.target.value)}
                  />
                </Field>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field
                  label="Access key ID"
                  htmlFor="s3-access-key"
                  hint={
                    editing
                      ? 'Leave blank (with secret) to keep stored credentials.'
                      : 'Encrypted at rest; never displayed again.'
                  }
                >
                  <Input
                    id="s3-access-key"
                    autoComplete="off"
                    placeholder={editing ? '•••••••• (unchanged)' : 'AKIA…'}
                    value={form.accessKeyId}
                    onChange={(e) => update('accessKeyId', e.target.value)}
                  />
                </Field>
                <Field label="Secret access key" htmlFor="s3-secret-key">
                  <Input
                    id="s3-secret-key"
                    type="password"
                    autoComplete="new-password"
                    placeholder={editing ? '•••••••• (unchanged)' : 'Required'}
                    value={form.secretAccessKey}
                    onChange={(e) => update('secretAccessKey', e.target.value)}
                  />
                </Field>
              </div>
              <Field
                label="Session token (optional, for temporary credentials)"
                htmlFor="s3-session-token"
              >
                <Input
                  id="s3-session-token"
                  type="password"
                  autoComplete="new-password"
                  value={form.sessionToken}
                  onChange={(e) => update('sessionToken', e.target.value)}
                />
              </Field>
              <p className="rounded-lg border border-line bg-paper px-3 py-2 text-xs leading-relaxed text-muted">
                Scans run through short-lived presigned URLs generated with these credentials;
                secrets never enter SQL or DuckDB. Grant the key read-only access to this
                bucket/prefix only.
              </p>
            </>
          ) : form.type === 'postgres' || form.type === 'mysql' ? (
            <>
              <div className="grid gap-4 sm:grid-cols-[1fr_120px]">
                <Field label="Host" htmlFor="pg-host">
                  <Input
                    id="pg-host"
                    required
                    placeholder={
                      form.type === 'mysql'
                        ? 'mysql.internal or localhost'
                        : 'db.internal or localhost'
                    }
                    value={form.host}
                    onChange={(e) => update('host', e.target.value)}
                  />
                </Field>
                <Field label="Port" htmlFor="pg-port">
                  <Input
                    id="pg-port"
                    type="number"
                    min={1}
                    max={65535}
                    required
                    value={form.port}
                    onChange={(e) => update('port', e.target.value)}
                  />
                </Field>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="Database" htmlFor="pg-database">
                  <Input
                    id="pg-database"
                    required
                    placeholder="analytics"
                    value={form.database}
                    onChange={(e) => update('database', e.target.value)}
                  />
                </Field>
                <Field label="User (read-only recommended)" htmlFor="pg-user">
                  <Input
                    id="pg-user"
                    required
                    placeholder="datasentinel_ro"
                    value={form.user}
                    onChange={(e) => update('user', e.target.value)}
                  />
                </Field>
              </div>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field
                  label="Password"
                  htmlFor="pg-password"
                  hint={
                    editing
                      ? 'Leave blank to keep the stored secret.'
                      : 'Encrypted at rest; never displayed again.'
                  }
                >
                  <Input
                    id="pg-password"
                    type="password"
                    autoComplete="new-password"
                    placeholder={editing ? '•••••••• (unchanged)' : 'Required'}
                    value={form.password}
                    onChange={(e) => update('password', e.target.value)}
                  />
                </Field>
                <Field label="TLS mode" htmlFor="pg-sslmode">
                  <Select
                    id="pg-sslmode"
                    value={form.sslmode}
                    onChange={(e) => update('sslmode', e.target.value)}
                  >
                    <option value="prefer">prefer</option>
                    <option value="require">require</option>
                    <option value="verify-ca">verify-ca</option>
                    <option value="verify-full">verify-full</option>
                    <option value="disable">disable (local dev only)</option>
                  </Select>
                </Field>
              </div>
              {form.type === 'mysql' &&
              (form.sslmode === 'verify-ca' || form.sslmode === 'verify-full') ? (
                <Field
                  label="CA certificate path (optional)"
                  htmlFor="mysql-ssl-ca"
                  hint="PEM CA bundle on the DataSentinel worker filesystem. Leave empty to use system CAs."
                >
                  <Input
                    id="mysql-ssl-ca"
                    placeholder="/etc/ssl/certs/mysql-ca.pem"
                    value={form.sslCa}
                    onChange={(e) => update('sslCa', e.target.value)}
                  />
                </Field>
              ) : null}
              <p className="rounded-lg border border-line bg-paper px-3 py-2 text-xs leading-relaxed text-muted">
                {form.type === 'mysql' ? (
                  <>
                    Best-effort read-only session (
                    <span className="font-mono">SET SESSION TRANSACTION READ ONLY</span>) and
                    per-query <span className="font-mono">max_execution_time</span> timeouts. Use a
                    database account with only <span className="font-mono">SELECT</span> grants as
                    the security boundary. Loopback and private hosts are blocked unless explicitly
                    allowed by the server configuration.
                  </>
                ) : (
                  <>
                    Sessions are forced read-only (
                    <span className="font-mono">default_transaction_read_only=on</span>) with a
                    statement timeout. Loopback and private hosts are blocked unless explicitly
                    allowed by the server configuration.
                  </>
                )}
              </p>
            </>
          ) : (
            <Field
              label={
                form.type === 'duckdb'
                  ? 'DuckDB database path'
                  : form.type === 'sqlite'
                    ? 'SQLite database path'
                    : 'File or directory path'
              }
              htmlFor="file-path"
              hint={
                form.type === 'duckdb' || form.type === 'sqlite'
                  ? 'Path on the DataSentinel server filesystem, inside the configured allowed file roots. Opened read-only.'
                  : 'Directory containing files of the selected type, or a single file — inside the server’s allowed file roots (e.g. examples/sample-data).'
              }
            >
              <Input
                id="file-path"
                required
                placeholder={
                  form.type === 'duckdb'
                    ? 'examples/sample-data/analytics.duckdb'
                    : form.type === 'sqlite'
                      ? 'examples/sample-data/app.db'
                      : 'examples/sample-data'
                }
                value={form.path}
                onChange={(e) => update('path', e.target.value)}
              />
            </Field>
          )}

          {failure ? (
            <div
              role="alert"
              className="rounded-lg border border-[#efc0ba] bg-danger-soft px-3.5 py-2.5 text-[13px] leading-relaxed text-danger"
            >
              {failureMessage(failure)}
            </div>
          ) : null}
          <DialogFooter>
            <Button variant="outline" size="sm" type="button" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" size="sm" disabled={busy}>
              {busy ? <Loader2 className="animate-spin" /> : null}
              {editing ? 'Save changes' : 'Add data source'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function TestSourceButton({ source, onDone }: { source: SourceOut; onDone: () => void }) {
  const { toast } = useToast();
  const [busy, setBusy] = React.useState(false);
  async function test() {
    setBusy(true);
    try {
      const { data, error, response } = await api.POST('/api/v1/data-sources/{source_id}/test', {
        params: { path: { source_id: source.id } },
      });
      if (error || !data) throw toApiFailure(error, response);
      const result = data as ConnectionTestOut;
      toast({
        title: result.ok ? 'Connection OK' : 'Connection failed',
        description: `${result.message}${result.ok ? ` · ${formatDurationFromMs(result.latency_ms)}` : ''}`,
        variant: result.ok ? 'success' : 'error',
      });
      onDone();
    } catch (error) {
      const failure = error as unknown as ReturnType<typeof toApiFailure>;
      toast({
        title: 'Could not test the connection',
        description: failure.message ?? 'Unexpected error',
        variant: 'error',
      });
    } finally {
      setBusy(false);
    }
  }
  return (
    <Button variant="outline" size="sm" onClick={test} disabled={busy}>
      {busy ? <Loader2 className="animate-spin" /> : <PlugZap />}
      Test
    </Button>
  );
}

export function SourcesView({ canWrite }: { canWrite: boolean }) {
  const queryClient = useQueryClient();
  const [dialogOpen, setDialogOpen] = React.useState(false);
  const [editing, setEditing] = React.useState<SourceOut | null>(null);
  const [search, setSearch] = React.useState('');

  const sourcesQuery = useQuery({
    queryKey: ['sources'],
    queryFn: async () => {
      const { data, error, response } = await api.GET('/api/v1/data-sources', {
        params: { query: { limit: 200 } },
      });
      if (error || !data) throw toApiFailure(error, response);
      return data.items;
    },
  });

  function refresh() {
    void queryClient.invalidateQueries({ queryKey: ['sources'] });
  }

  const sources = (sourcesQuery.data ?? []).filter((s) => {
    const q = search.trim().toLowerCase();
    if (!q) return true;
    return (
      s.name.toLowerCase().includes(q) ||
      s.type.includes(q) ||
      configSummary(s).toLowerCase().includes(q)
    );
  });

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 rounded-xl border border-line bg-surface p-3.5 shadow-card sm:flex-row sm:items-center">
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted" />
          <Input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter sources…"
            className="pl-9"
            aria-label="Filter sources"
          />
        </div>
        {canWrite ? (
          <Button
            size="sm"
            onClick={() => {
              setEditing(null);
              setDialogOpen(true);
            }}
          >
            <Plus /> Add data source
          </Button>
        ) : null}
      </div>

      {sourcesQuery.isError ? (
        <div className="rounded-xl border border-[#efc0ba] bg-danger-soft p-5 text-sm text-danger">
          <p className="font-medium">Could not load data sources</p>
          <p className="mt-1 text-[13px]">
            {failureMessage(sourcesQuery.error as unknown as ReturnType<typeof toApiFailure>)}
          </p>
          <Button
            size="sm"
            variant="outline"
            className="mt-3"
            onClick={() => sourcesQuery.refetch()}
          >
            Retry
          </Button>
        </div>
      ) : sourcesQuery.isLoading ? (
        <TableSkeleton rows={4} cols={5} />
      ) : sources.length === 0 ? (
        <EmptyState
          icon={<Cable />}
          title={search ? 'No sources match your filter' : 'No data sources yet'}
          description={
            search
              ? 'Try a different name or type.'
              : canWrite
                ? 'Register a PostgreSQL or MySQL database, a DuckDB/SQLite file or a folder of CSV / Parquet / JSON Lines files. DataSentinel profiles and validates at the source without copying raw rows.'
                : 'Ask a data engineer or admin to register a data source in this workspace.'
          }
          action={
            canWrite && !search ? (
              <Button
                size="sm"
                onClick={() => {
                  setEditing(null);
                  setDialogOpen(true);
                }}
              >
                <Plus /> Add data source
              </Button>
            ) : undefined
          }
        />
      ) : (
        <TableWrap>
          <Table className="min-w-[900px]">
            <THead>
              <tr>
                <TH>Source</TH>
                <TH>Type</TH>
                <TH>Connection</TH>
                <TH>Status</TH>
                <TH>Last tested</TH>
                <TH className="text-right">Actions</TH>
              </tr>
            </THead>
            <TBody>
              {sources.map((source) => (
                <tr key={source.id} className="hover:bg-paper/70">
                  <TD>
                    <div className="font-medium text-ink">{source.name}</div>
                    <div className="mt-0.5 font-mono text-[11px] text-muted">
                      v{source.version} · {source.id.slice(0, 8)}
                    </div>
                  </TD>
                  <TD>
                    <Badge
                      variant={
                        source.type === 'postgres' || source.type === 'mysql' ? 'info' : 'brand'
                      }
                      className="font-mono"
                    >
                      {source.type}
                    </Badge>
                    <div className="mt-1 text-[11.5px] text-muted">
                      {sourceTypeLabel(source.type)}
                    </div>
                  </TD>
                  <TD>
                    <span
                      className="block max-w-[280px] truncate font-mono text-[12px] text-ink-soft"
                      title={configSummary(source)}
                    >
                      {configSummary(source)}
                    </span>
                  </TD>
                  <TD>
                    <StatusBadge status={source.status} size="sm" />
                  </TD>
                  <TD>
                    <span className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
                      {source.last_tested_at ? formatDateTime(source.last_tested_at) : 'Never'}
                    </span>
                  </TD>
                  <TD>
                    <div className="flex items-center justify-end gap-1.5">
                      {canWrite ? (
                        <>
                          <TestSourceButton source={source} onDone={refresh} />
                          <TriggerRunButton
                            kind="discover"
                            sourceId={source.id}
                            label="Discover"
                            runningLabel="Discovering…"
                            variant="default"
                            size="sm"
                            onFinished={refresh}
                          />
                          <DropdownMenu>
                            <DropdownMenuTrigger asChild>
                              <Button
                                variant="ghost"
                                size="icon-sm"
                                aria-label={`More actions for ${source.name}`}
                              >
                                <MoreHorizontal />
                              </Button>
                            </DropdownMenuTrigger>
                            <DropdownMenuContent align="end">
                              <DropdownMenuItem
                                onSelect={() => {
                                  // Defer opening the modal until the dropdown's
                                  // dismissable layer has released pointer events.
                                  window.setTimeout(() => {
                                    setEditing(source);
                                    setDialogOpen(true);
                                  }, 0);
                                }}
                              >
                                <Pencil /> Edit configuration
                              </DropdownMenuItem>
                              <DropdownMenuItem asChild>
                                <Link href="/assets">
                                  <Database /> Browse assets
                                </Link>
                              </DropdownMenuItem>
                            </DropdownMenuContent>
                          </DropdownMenu>
                        </>
                      ) : (
                        <span className="text-[12px] text-muted">Read only</span>
                      )}
                    </div>
                  </TD>
                </tr>
              ))}
            </TBody>
          </Table>
        </TableWrap>
      )}

      {!canWrite ? (
        <Card className="bg-surface">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <XCircle className="size-4 text-muted" /> Read-only access
            </CardTitle>
            <CardDescription>
              Your role can view sources but cannot register, test or discover them. Ask an owner or
              admin for the DATA_ENGINEER role.
            </CardDescription>
          </CardHeader>
          <CardContent />
        </Card>
      ) : (
        <div className="flex items-start gap-2.5 rounded-xl border border-line bg-surface/70 px-4 py-3 text-[12.5px] leading-relaxed text-muted">
          <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-brand" />
          <p>
            <span className="font-medium text-ink-soft">Discovery runs asynchronously.</span> After
            clicking Discover, the run is queued through the durable outbox and executed by a Celery
            worker. Assets, schema fingerprints and lineage nodes appear in the catalogue when it
            finishes.
          </p>
        </div>
      )}

      {canWrite && dialogOpen ? (
        <SourceFormDialog
          key={editing ? `edit-${editing.id}` : `new-${dialogOpen}`}
          open={dialogOpen}
          onOpenChange={setDialogOpen}
          editing={editing}
          onSaved={refresh}
        />
      ) : null}
    </div>
  );
}
