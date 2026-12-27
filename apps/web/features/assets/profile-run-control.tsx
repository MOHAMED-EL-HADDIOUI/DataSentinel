'use client';

import * as React from 'react';
import { FlaskConical } from 'lucide-react';
import { TriggerRunButton } from '@/components/trigger-run-button';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog';
import { Field, Input, Select } from '@/components/ui/input';
import { Switch } from '@/components/ui/tabs';

export function ProfileRunControl({ assetId, disabled }: { assetId: string; disabled?: boolean }) {
  const [open, setOpen] = React.useState(false);
  const [strategy, setStrategy] = React.useState<'FULL' | 'SAMPLE' | 'INCREMENTAL'>('FULL');
  const [incrementalColumn, setIncrementalColumn] = React.useState('');
  const [samplePercent, setSamplePercent] = React.useState(10);
  const [includeTopValues, setIncludeTopValues] = React.useState(false);
  const [topValuesLimit, setTopValuesLimit] = React.useState(5);
  const [excluded, setExcluded] = React.useState('');
  const [timeout, setTimeoutValue] = React.useState(60);

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button size="sm" disabled={disabled}>
          <FlaskConical />
          Run profile
        </Button>
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Run profile</DialogTitle>
          <DialogDescription>
            Aggregate metrics are computed at the source. Raw rows are never copied into
            DataSentinel.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Strategy" htmlFor="profile-strategy">
              <Select
                id="profile-strategy"
                value={strategy}
                onChange={(e) => setStrategy(e.target.value as 'FULL' | 'SAMPLE' | 'INCREMENTAL')}
              >
                <option value="FULL">FULL — exact aggregates</option>
                <option value="SAMPLE">SAMPLE — Bernoulli sample (approximate)</option>
                <option value="INCREMENTAL">
                  INCREMENTAL — only new rows since last watermark
                </option>
              </Select>
            </Field>
            <Field label="Per-check timeout (seconds)" htmlFor="profile-timeout">
              <Input
                id="profile-timeout"
                type="number"
                min={5}
                max={600}
                value={timeout}
                onChange={(e) => setTimeoutValue(Number(e.target.value) || 60)}
              />
            </Field>
          </div>
          {strategy === 'INCREMENTAL' ? (
            <Field
              label="Incremental column"
              htmlFor="profile-incremental-column"
              hint="Monotonic numeric, date, or timestamp column. Only rows newer than the last watermark are profiled; the first run covers all rows and sets the watermark."
            >
              <Input
                id="profile-incremental-column"
                required
                placeholder="e.g. created_at or id"
                value={incrementalColumn}
                onChange={(e) => setIncrementalColumn(e.target.value)}
              />
            </Field>
          ) : null}
          {strategy === 'SAMPLE' ? (
            <Field
              label={`Sample percentage — ${samplePercent}%`}
              htmlFor="profile-sample"
              hint="Each aggregate runs on an independent Bernoulli sample; results are labelled approximate and never presented as exact."
            >
              <input
                id="profile-sample"
                type="range"
                min={1}
                max={100}
                step={1}
                value={samplePercent}
                onChange={(e) => setSamplePercent(Number(e.target.value))}
                className="w-full accent-[#0f766e]"
              />
            </Field>
          ) : null}
          <Field
            label="Excluded columns"
            htmlFor="profile-excluded"
            hint="Comma-separated column names to skip entirely (useful for sensitive or expensive columns)."
          >
            <Input
              id="profile-excluded"
              placeholder="e.g. email, notes"
              value={excluded}
              onChange={(e) => setExcluded(e.target.value)}
            />
          </Field>
          <div className="flex items-start justify-between gap-4 rounded-lg border border-line bg-paper px-3.5 py-3">
            <div>
              <div className="text-[13px] font-medium text-ink">Include top values</div>
              <p className="mt-0.5 text-xs leading-relaxed text-muted">
                Opt-in: stores up to {topValuesLimit} most frequent raw values per column (for the
                lowest-cardinality columns). Leave off for sensitive data.
              </p>
            </div>
            <Switch
              checked={includeTopValues}
              onCheckedChange={setIncludeTopValues}
              aria-label="Include top values"
            />
          </div>
          {includeTopValues ? (
            <Field label="Top values limit" htmlFor="profile-top-limit">
              <Input
                id="profile-top-limit"
                type="number"
                min={1}
                max={20}
                value={topValuesLimit}
                onChange={(e) =>
                  setTopValuesLimit(Math.min(20, Math.max(1, Number(e.target.value) || 5)))
                }
              />
            </Field>
          ) : null}
        </div>
        <DialogFooter>
          <Button variant="outline" size="sm" onClick={() => setOpen(false)}>
            Close
          </Button>
          <TriggerRunButton
            kind="profile"
            assetId={assetId}
            label="Start profile run"
            runningLabel="Profiling at source…"
            size="sm"
            profileOptions={{
              strategy,
              incremental_column: strategy === 'INCREMENTAL' ? incrementalColumn.trim() : undefined,
              sample_percent: samplePercent,
              include_top_values: includeTopValues,
              top_values_limit: topValuesLimit,
              excluded_columns: excluded
                .split(',')
                .map((s) => s.trim())
                .filter(Boolean),
              timeout_seconds: timeout,
            }}
            onFinished={() => setOpen(false)}
          />
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
