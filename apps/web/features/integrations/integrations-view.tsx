'use client';

import * as React from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import {
  CheckCircle2,
  FileJson,
  GitPullRequest,
  Loader2,
  Send,
  Upload,
  Workflow,
} from 'lucide-react';
import { useToast } from '@/components/toast';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Field, Textarea } from '@/components/ui/input';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { YamlBlock } from '@/components/yaml-editor';
import { api, failureMessage, toApiFailure } from '@/lib/api/client';

const DBT_SAMPLE_MANIFEST = JSON.stringify(
  {
    nodes: {
      'model.demo.raw_orders': {
        resource_type: 'model',
        database: 'analytics',
        schema: 'analytics',
        name: 'orders',
        alias: 'orders',
        depends_on: { nodes: ['source.demo.raw.orders'] },
      },
      'model.demo.fct_orders': {
        resource_type: 'model',
        database: 'analytics',
        schema: 'marts',
        name: 'fct_orders',
        alias: 'fct_orders',
        depends_on: { nodes: ['model.demo.raw_orders'] },
      },
      'test.demo.accepted_values_orders_status': {
        resource_type: 'test',
        database: 'analytics',
        schema: 'analytics',
        name: 'accepted_values_orders_status',
        depends_on: { nodes: ['model.demo.raw_orders'] },
        test_metadata: {
          name: 'accepted_values',
          kwargs: { column_name: 'status', model: 'orders' },
        },
        config: { severity: 'ERROR' },
      },
    },
    sources: {
      'source.demo.raw.orders': {
        resource_type: 'source',
        database: 'analytics',
        schema: 'raw',
        name: 'orders',
        identifier: 'raw_orders',
      },
    },
  },
  null,
  2,
);

const DBT_SAMPLE_RESULTS = JSON.stringify(
  {
    results: [
      { unique_id: 'model.demo.raw_orders', status: 'success', execution_time: 2.18, failures: 0 },
      { unique_id: 'model.demo.fct_orders', status: 'success', execution_time: 1.42, failures: 0 },
      {
        unique_id: 'test.demo.accepted_values_orders_status',
        status: 'fail',
        execution_time: 0.28,
        failures: 1,
        message: 'Got 1 result, configured to fail if != 0',
      },
    ],
  },
  null,
  2,
);

const CI_SNIPPET = `name: datasentinel-contracts

on:
  pull_request:
    paths: ['contracts/**', 'examples/contracts/**']

jobs:
  validate-contracts:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v6
      - run: uv sync --all-packages --frozen
      # Offline validation needs no server or credentials:
      - run: |
          for f in contracts/*.yml; do
            uv run datasentinel contract validate "$f"
          done
      # Server-backed checks (API key stored as a repository secret):
      - if: \${{ secrets.DATASENTINEL_API_KEY != '' }}
        env:
          DATASENTINEL_URL: \${{ vars.DATASENTINEL_URL }}
          DATASENTINEL_API_KEY: \${{ secrets.DATASENTINEL_API_KEY }}
        run: |
          uv run datasentinel check contracts/orders.yml --wait
`;

export function IntegrationsView({
  canWrite,
  sampleEvent,
}: {
  canWrite: boolean;
  sampleEvent: Record<string, unknown>;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const [eventText, setEventText] = React.useState(() => JSON.stringify(sampleEvent, null, 2));
  const [eventResult, setEventResult] = React.useState<{ ok: boolean; text: string } | null>(null);
  const [eventBusy, setEventBusy] = React.useState(false);
  const [manifestText, setManifestText] = React.useState(DBT_SAMPLE_MANIFEST);
  const [resultsText, setResultsText] = React.useState(DBT_SAMPLE_RESULTS);
  const [dbtResult, setDbtResult] = React.useState<{ ok: boolean; text: string } | null>(null);
  const [dbtRunId, setDbtRunId] = React.useState<string | null>(null);
  const [dbtBusy, setDbtBusy] = React.useState(false);

  async function sendOpenLineage() {
    let payload: unknown;
    try {
      payload = JSON.parse(eventText);
    } catch (error) {
      setEventResult({
        ok: false,
        text: `Invalid JSON: ${error instanceof Error ? error.message : 'parse error'}`,
      });
      return;
    }
    setEventBusy(true);
    setEventResult(null);
    try {
      const { data, error, response } = await api.POST('/api/v1/integrations/openlineage/events', {
        body: payload as never,
      });
      if (error || !data) {
        const failure = toApiFailure(error, response);
        setEventResult({ ok: false, text: `${failure.code}: ${failureMessage(failure)}` });
        return;
      }
      setEventResult({ ok: true, text: JSON.stringify(data, null, 2) });
      toast({
        title: 'OpenLineage event accepted',
        description: `${(data as { edges_touched?: number }).edges_touched ?? 0} lineage edges touched.`,
        variant: 'success',
      });
      router.refresh();
    } catch {
      setEventResult({ ok: false, text: 'Could not reach the DataSentinel API.' });
    } finally {
      setEventBusy(false);
    }
  }

  async function sendDbt() {
    let manifest: unknown;
    let runResults: unknown = null;
    try {
      manifest = JSON.parse(manifestText);
    } catch (error) {
      setDbtResult({
        ok: false,
        text: `Manifest JSON error: ${error instanceof Error ? error.message : 'parse error'}`,
      });
      return;
    }
    if (resultsText.trim()) {
      try {
        runResults = JSON.parse(resultsText);
      } catch (error) {
        setDbtResult({
          ok: false,
          text: `run_results JSON error: ${error instanceof Error ? error.message : 'parse error'}`,
        });
        return;
      }
    }
    setDbtBusy(true);
    setDbtResult(null);
    setDbtRunId(null);
    try {
      const { data, error, response } = await api.POST('/api/v1/integrations/dbt/artifacts', {
        body: {
          manifest: manifest as Record<string, unknown>,
          run_results: runResults as Record<string, unknown> | null,
        },
      });
      if (error || !data) {
        const failure = toApiFailure(error, response);
        setDbtResult({ ok: false, text: `${failure.code}: ${failureMessage(failure)}` });
        return;
      }
      setDbtResult({ ok: true, text: JSON.stringify(data, null, 2) });
      const ingested = data as {
        nodes?: number;
        edges?: number;
        run_id?: string;
        test_results?: { failed?: number; total?: number };
      };
      setDbtRunId(ingested.run_id ?? null);
      toast({
        title: 'dbt artifacts ingested',
        description: `${ingested.nodes ?? 0} nodes, ${ingested.edges ?? 0} edges and ${ingested.test_results?.failed ?? 0} failing test(s) processed.`,
        variant: 'success',
      });
      router.refresh();
    } catch {
      setDbtResult({ ok: false, text: 'Could not reach the DataSentinel API.' });
    } finally {
      setDbtBusy(false);
    }
  }

  async function loadFile(
    event: React.ChangeEvent<HTMLInputElement>,
    target: 'manifest' | 'results',
  ) {
    const file = event.target.files?.[0];
    if (!file) return;
    const text = await file.text();
    if (target === 'manifest') setManifestText(text);
    else setResultsText(text);
    event.target.value = '';
  }

  return (
    <Tabs defaultValue="openlineage">
      <TabsList>
        <TabsTrigger value="openlineage">
          <GitPullRequest className="size-3.5" /> OpenLineage
        </TabsTrigger>
        <TabsTrigger value="dbt">
          <FileJson className="size-3.5" /> dbt artifacts
        </TabsTrigger>
        <TabsTrigger value="ci">
          <Workflow className="size-3.5" /> CI / GitHub Actions
        </TabsTrigger>
      </TabsList>

      <TabsContent value="openlineage">
        <div className="grid gap-5 xl:grid-cols-[1.25fr_1fr]">
          <Card>
            <CardHeader>
              <CardTitle>Ingest an OpenLineage-shaped RunEvent</CardTitle>
              <CardDescription>
                Supported subset: <span className="font-mono">eventType</span>,{' '}
                <span className="font-mono">eventTime</span> (ISO-8601 with timezone),{' '}
                <span className="font-mono">run.runId</span>, <span className="font-mono">job</span>
                , <span className="font-mono">inputs[]</span> and{' '}
                <span className="font-mono">outputs[]</span>. Events are validated strictly; extra
                facets are ignored safely.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <Field label="Event JSON" htmlFor="ol-event">
                <Textarea
                  id="ol-event"
                  value={eventText}
                  onChange={(e) => setEventText(e.target.value)}
                  className="min-h-[360px] font-mono text-[12px] leading-relaxed"
                  spellCheck={false}
                />
              </Field>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setEventText(JSON.stringify(sampleEvent, null, 2))}
                >
                  Reset to sample event
                </Button>
                <Button size="sm" onClick={sendOpenLineage} disabled={eventBusy || !canWrite}>
                  {eventBusy ? <Loader2 className="animate-spin" /> : <Send />} Send event
                </Button>
              </div>
              {!canWrite ? (
                <p className="text-[12.5px] text-muted">
                  Your role can view lineage but not ingest events (requires lineage:write).
                </p>
              ) : null}
              {eventResult ? (
                <ResultBox
                  ok={eventResult.ok}
                  title={eventResult.ok ? 'Event accepted' : 'Event rejected'}
                  text={eventResult.text}
                />
              ) : null}
            </CardContent>
          </Card>
          <div className="space-y-5">
            <Card>
              <CardHeader>
                <CardTitle>Endpoint</CardTitle>
                <CardDescription>
                  Authenticate with an API key that has the{' '}
                  <span className="font-mono">lineage:write</span> scope.
                </CardDescription>
              </CardHeader>
              <CardContent>
                <YamlBlock
                  maxHeight="300px"
                  code={`POST /api/v1/integrations/openlineage/events
Authorization: Bearer ds_…
Content-Type: application/json

# How nodes map
DATASET node: namespace + name
JOB node:     job.namespace + job.name
EDGES:        each input → job
              job → each output

# Auto-created asset nodes use:
namespace = <source.type>://<source.name>
name      = <asset.qualified_name>
# e.g. csv://files + orders.csv`}
                />
              </CardContent>
            </Card>
            <Card className="bg-gradient-to-br from-surface to-brand-soft/40">
              <CardHeader>
                <CardTitle className="text-[13.5px]">Idempotent by design</CardTitle>
              </CardHeader>
              <CardContent className="text-[12.5px] leading-relaxed text-muted">
                Re-sending the same event updates the last run id and observation time on existing
                edges instead of creating duplicates. A later run over the same datasets refreshes
                the edge metadata.
              </CardContent>
            </Card>
          </div>
        </div>
      </TabsContent>

      <TabsContent value="dbt">
        <div className="grid gap-5 xl:grid-cols-[1.25fr_1fr]">
          <Card>
            <CardHeader>
              <CardTitle>Import dbt artifacts</CardTitle>
              <CardDescription>
                Paste or load <span className="font-mono">target/manifest.json</span> and optionally{' '}
                <span className="font-mono">target/run_results.json</span>. Models, seeds, snapshots
                and sources become dataset nodes; <span className="font-mono">depends_on</span>{' '}
                becomes lineage edges. dbt test results become checks on a completed validation run.
              </CardDescription>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[13px] font-medium text-ink-soft">manifest.json</span>
                <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-line-strong bg-paper px-2.5 py-1 text-[12px] font-medium text-ink-soft hover:bg-canvas">
                  <Upload className="size-3.5" /> Load file
                  <input
                    type="file"
                    accept="application/json,.json"
                    className="hidden"
                    onChange={(e) => void loadFile(e, 'manifest')}
                  />
                </label>
              </div>
              <Textarea
                aria-label="dbt manifest JSON"
                value={manifestText}
                onChange={(e) => setManifestText(e.target.value)}
                className="min-h-[220px] font-mono text-[12px] leading-relaxed"
                spellCheck={false}
              />
              <div className="flex items-center justify-between gap-2">
                <span className="text-[13px] font-medium text-ink-soft">
                  run_results.json (optional)
                </span>
                <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-md border border-line-strong bg-paper px-2.5 py-1 text-[12px] font-medium text-ink-soft hover:bg-canvas">
                  <Upload className="size-3.5" /> Load file
                  <input
                    type="file"
                    accept="application/json,.json"
                    className="hidden"
                    onChange={(e) => void loadFile(e, 'results')}
                  />
                </label>
              </div>
              <Textarea
                aria-label="dbt run_results JSON"
                value={resultsText}
                onChange={(e) => setResultsText(e.target.value)}
                className="min-h-[140px] font-mono text-[12px] leading-relaxed"
                spellCheck={false}
              />
              <div className="flex flex-wrap items-center justify-between gap-2">
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setManifestText(DBT_SAMPLE_MANIFEST);
                    setResultsText(DBT_SAMPLE_RESULTS);
                  }}
                >
                  Load sample artifacts
                </Button>
                <Button size="sm" onClick={sendDbt} disabled={dbtBusy || !canWrite}>
                  {dbtBusy ? <Loader2 className="animate-spin" /> : <Send />} Ingest artifacts
                </Button>
              </div>
              {!canWrite ? (
                <p className="text-[12.5px] text-muted">
                  Your role can view lineage but not ingest artifacts (requires lineage:write).
                </p>
              ) : null}
              {dbtResult ? (
                <ResultBox
                  ok={dbtResult.ok}
                  title={dbtResult.ok ? 'Artifacts ingested' : 'Ingestion rejected'}
                  text={dbtResult.text}
                />
              ) : null}
              {dbtRunId ? (
                <Link
                  href={`/runs/${dbtRunId}`}
                  className="inline-flex items-center gap-1.5 text-[12.5px] font-medium text-brand hover:underline"
                >
                  Open ingested validation run{' '}
                  <span className="font-mono">{dbtRunId.slice(0, 8)}</span>
                </Link>
              ) : null}
            </CardContent>
          </Card>
          <div className="space-y-5">
            <Card>
              <CardHeader>
                <CardTitle>Mapping rules</CardTitle>
                <CardDescription>
                  Entities are stored under the <span className="font-mono">dbt://</span> namespace
                  so they stay distinct from warehouse-native OpenLineage nodes until linked.
                </CardDescription>
              </CardHeader>
              <CardContent className="space-y-2 text-[12.5px] leading-relaxed text-ink-soft">
                <p>
                  <Badge variant="outline" className="mr-1.5 font-mono">
                    namespace
                  </Badge>{' '}
                  <span className="font-mono">dbt://&lt;database&gt;</span> (defaults to{' '}
                  <span className="font-mono">dbt://default</span>)
                </p>
                <p>
                  <Badge variant="outline" className="mr-1.5 font-mono">
                    name
                  </Badge>{' '}
                  <span className="font-mono">
                    &lt;schema&gt;.&lt;alias | identifier | name&gt;
                  </span>
                </p>
                <p>
                  <Badge variant="outline" className="mr-1.5 font-mono">
                    edges
                  </Badge>{' '}
                  upstream dataset → downstream dataset for every{' '}
                  <span className="font-mono">depends_on.nodes</span> entry that resolves to another
                  dataset.
                </p>
                <p>
                  <Badge variant="outline" className="mr-1.5 font-mono">
                    run_results
                  </Badge>{' '}
                  dbt tests become a completed validation run with{' '}
                  <span className="font-mono">rule_type=dbt_test</span>. Failing tests whose model
                  matches a workspace asset open or update incidents; passing tests auto-resolve
                  them.
                </p>
              </CardContent>
            </Card>
            <Card>
              <CardHeader>
                <CardTitle>Endpoint</CardTitle>
              </CardHeader>
              <CardContent>
                <YamlBlock
                  maxHeight="200px"
                  code={`POST /api/v1/integrations/dbt/artifacts
Authorization: Bearer ds_…
Content-Type: application/json

{ "manifest": { ... }, "run_results": { ... } }`}
                />
              </CardContent>
            </Card>
          </div>
        </div>
      </TabsContent>

      <TabsContent value="ci">
        <div className="grid gap-5 xl:grid-cols-[1.25fr_1fr]">
          <Card>
            <CardHeader>
              <CardTitle>Validate contracts in CI</CardTitle>
              <CardDescription>
                <span className="font-mono">datasentinel contract validate</span> runs offline with
                no credentials and exits 1 on invalid YAML, 2 on usage errors.{' '}
                <span className="font-mono">datasentinel check</span> runs server-backed checks and
                exits 1 when any check fails.
              </CardDescription>
            </CardHeader>
            <CardContent>
              <YamlBlock code={CI_SNIPPET} maxHeight="520px" />
            </CardContent>
          </Card>
          <div className="space-y-5">
            <Card>
              <CardHeader>
                <CardTitle>Exit codes</CardTitle>
              </CardHeader>
              <CardContent>
                <ul className="space-y-2 text-[12.5px] text-ink-soft">
                  <li>
                    <Badge variant="ok" size="sm" className="mr-2 font-mono">
                      0
                    </Badge>{' '}
                    Success — contract valid or all checks passed.
                  </li>
                  <li>
                    <Badge variant="danger" size="sm" className="mr-2 font-mono">
                      1
                    </Badge>{' '}
                    Validation or check failure.
                  </li>
                  <li>
                    <Badge variant="warn" size="sm" className="mr-2 font-mono">
                      2
                    </Badge>{' '}
                    Configuration or usage error (auth, missing asset, bad flags).
                  </li>
                  <li>
                    <Badge variant="outline" size="sm" className="mr-2 font-mono">
                      3
                    </Badge>{' '}
                    Infrastructure or connection error (API unreachable, source failed).
                  </li>
                </ul>
              </CardContent>
            </Card>
            <Card className="bg-gradient-to-br from-surface to-brand-soft/40">
              <CardHeader>
                <CardTitle className="text-[13.5px]">Local &amp; server modes</CardTitle>
              </CardHeader>
              <CardContent className="space-y-2 text-[12.5px] leading-relaxed text-muted">
                <p>
                  <CheckCircle2 className="mr-1.5 inline size-3.5 text-brand" />
                  <span className="font-mono text-ink">
                    datasentinel check contract.yml --offline --source-type csv --source-path
                    data/orders.csv
                  </span>{' '}
                  executes deterministic checks locally against CSV, Parquet, JSON Lines or DuckDB.
                  Anomaly checks are reported as SKIPPED because they need server-side metric
                  history.
                </p>
                <p>
                  <CheckCircle2 className="mr-1.5 inline size-3.5 text-brand" />
                  <span className="font-mono text-ink">
                    datasentinel check contract.yml --wait
                  </span>{' '}
                  matches the contract on the server (creating or versioning it if needed), triggers
                  a validation run and streams the outcome to your terminal.
                </p>
                <p>
                  The repository ships an example workflow at{' '}
                  <span className="font-mono">.github/workflows/datasentinel-contracts.yml</span>.
                </p>
              </CardContent>
            </Card>
          </div>
        </div>
      </TabsContent>
    </Tabs>
  );
}

function ResultBox({ ok, title, text }: { ok: boolean; title: string; text: string }) {
  return (
    <div
      className={`rounded-xl border px-4 py-3 ${ok ? 'border-[#b9e0d9] bg-ok-soft' : 'border-[#efc0ba] bg-danger-soft'}`}
      role="status"
    >
      <div className={`text-[13px] font-semibold ${ok ? 'text-ok' : 'text-danger'}`}>{title}</div>
      <pre className="scrollbar-thin mt-2 max-h-64 overflow-auto rounded-lg border border-line bg-paper p-3 font-mono text-[11.5px] leading-relaxed text-ink">
        {text}
      </pre>
    </div>
  );
}
