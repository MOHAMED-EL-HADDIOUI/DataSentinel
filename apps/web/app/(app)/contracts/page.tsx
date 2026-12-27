import type { Metadata } from 'next';
import Link from 'next/link';
import { ArrowRight, FileCheck2, FilePlus2, Search } from 'lucide-react';
import { EmptyState } from '@/components/empty-state';
import { PageHeader } from '@/components/page-header';
import { RefreshButton } from '@/components/refresh-button';
import { StatusBadge } from '@/components/status-badge';
import { Badge } from '@/components/ui/badge';
import { Button, buttonVariants } from '@/components/ui/button';
import { Input, Select } from '@/components/ui/input';
import { TBody, TD, TH, THead, Table, TableWrap } from '@/components/ui/table';
import { getMe, serverGet } from '@/lib/api/server';
import type { AssetOut, ContractOut } from '@/lib/api/types';
import { formatDateTime } from '@/lib/format';
import { can } from '@/lib/permissions';

export const metadata: Metadata = { title: 'Contracts & Checks' };

type PageProps = { searchParams: Promise<{ q?: string; status?: string }> };

export default async function ContractsPage({ searchParams }: PageProps) {
  const { q = '', status = '' } = await searchParams;
  const [me, contractsResp, assetsResp] = await Promise.all([
    getMe(),
    serverGet<{ items: ContractOut[] }>('/api/v1/contracts?limit=100'),
    serverGet<{ items: AssetOut[] }>('/api/v1/assets?limit=200&sort=name'),
  ]);
  const contracts = contractsResp.items;
  const assets = assetsResp.items;
  const assetNames = new Map(assets.map((a) => [a.id, a.qualified_name]));
  const query = q.trim().toLowerCase();
  const filtered = contracts.filter((contract) => {
    if (status && contract.status !== status) return false;
    if (!query) return true;
    return (
      contract.name.toLowerCase().includes(query) ||
      (assetNames.get(contract.asset_id) ?? '').toLowerCase().includes(query)
    );
  });
  const canWrite = can(me.permissions, 'contracts:write');

  return (
    <div>
      <PageHeader
        eyebrow="Quality as code"
        title="Contracts & checks"
        description="Versioned YAML contracts define the expected schema, completeness, validity, freshness and volume of each asset. Editing a contract creates a new immutable version."
        actions={
          <>
            <RefreshButton />
            {canWrite ? (
              <Link href="/contracts/new" className={buttonVariants({ size: 'sm' })}>
                <FilePlus2 /> New contract
              </Link>
            ) : null}
          </>
        }
      />

      <form
        action="/contracts"
        method="get"
        className="mb-4 flex flex-col gap-2.5 rounded-xl border border-line bg-surface p-3.5 shadow-card sm:flex-row sm:items-center"
      >
        <div className="relative flex-1">
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted" />
          <Input
            name="q"
            defaultValue={q}
            placeholder="Search contracts or assets…"
            className="pl-9"
            aria-label="Search contracts"
          />
        </div>
        <Select
          name="status"
          defaultValue={status}
          className="sm:w-[160px]"
          aria-label="Filter by status"
        >
          <option value="">All statuses</option>
          <option value="ACTIVE">Active</option>
          <option value="DISABLED">Disabled</option>
        </Select>
        <Button type="submit" variant="secondary" size="sm">
          Filter
        </Button>
        {q || status ? (
          <Link href="/contracts" className={buttonVariants({ variant: 'ghost', size: 'sm' })}>
            Clear
          </Link>
        ) : null}
      </form>

      {contracts.length === 0 ? (
        <EmptyState
          icon={<FileCheck2 />}
          title="No contracts yet"
          description={
            canWrite
              ? 'Author a YAML contract for a discovered asset to start validating row counts, nulls, uniqueness, accepted values, freshness and anomaly baselines.'
              : 'No contracts have been published in this workspace yet. Ask a data engineer or admin to create one.'
          }
          action={
            canWrite ? (
              <Link href="/contracts/new" className={buttonVariants({ size: 'sm' })}>
                Author your first contract <ArrowRight />
              </Link>
            ) : undefined
          }
        />
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={<Search />}
          title="No contracts match these filters"
          description="Try a different search term or status."
          action={
            <Link href="/contracts" className={buttonVariants({ variant: 'outline', size: 'sm' })}>
              Clear filters
            </Link>
          }
        />
      ) : (
        <TableWrap>
          <Table className="min-w-[900px]">
            <THead>
              <tr>
                <TH>Contract</TH>
                <TH>Asset</TH>
                <TH>Status</TH>
                <TH>Version</TH>
                <TH>Checks</TH>
                <TH>Schedule</TH>
                <TH>Updated</TH>
                <TH className="text-right"></TH>
              </tr>
            </THead>
            <TBody>
              {filtered.map((contract) => {
                const spec = contract.current?.spec_json as
                  | {
                      checks?: unknown[];
                      schedule?: { mode?: string; cron?: string; timezone?: string };
                    }
                  | undefined;
                const schedule = spec?.schedule;
                return (
                  <tr key={contract.id} className="hover:bg-paper/70">
                    <TD>
                      <Link
                        href={`/contracts/${contract.id}`}
                        className="font-medium text-ink hover:text-brand"
                      >
                        {contract.name}
                      </Link>
                      <div className="mt-0.5 font-mono text-[11px] text-muted">
                        {contract.id.slice(0, 8)}
                      </div>
                    </TD>
                    <TD>
                      <span className="font-mono text-[12.5px] text-ink-soft">
                        {assetNames.get(contract.asset_id) ?? '—'}
                      </span>
                    </TD>
                    <TD>
                      <StatusBadge status={contract.status} size="sm" />
                    </TD>
                    <TD>
                      <span className="font-mono text-[12.5px]">v{contract.current_version}</span>
                    </TD>
                    <TD>
                      <span className="font-mono text-[12.5px]">
                        {spec?.checks?.length ?? contract.current?.checks?.length ?? 0}
                      </span>
                    </TD>
                    <TD>
                      {schedule?.mode === 'datasentinel' ? (
                        <Badge variant="brand" size="sm" className="font-mono">
                          {schedule.cron} · {schedule.timezone ?? 'UTC'}
                        </Badge>
                      ) : (
                        <span className="text-[12px] text-muted">Orchestrator</span>
                      )}
                    </TD>
                    <TD>
                      <span className="whitespace-nowrap font-mono text-[12px] text-ink-soft">
                        {formatDateTime(contract.updated_at)}
                      </span>
                    </TD>
                    <TD className="text-right">
                      <Link
                        href={`/contracts/${contract.id}`}
                        className={buttonVariants({ variant: 'outline', size: 'sm' })}
                      >
                        Open <ArrowRight />
                      </Link>
                    </TD>
                  </tr>
                );
              })}
            </TBody>
          </Table>
        </TableWrap>
      )}
      <p className="mt-3 text-[12px] text-muted">
        Showing {filtered.length} of {contracts.length} contract{contracts.length === 1 ? '' : 's'}.
      </p>
    </div>
  );
}
