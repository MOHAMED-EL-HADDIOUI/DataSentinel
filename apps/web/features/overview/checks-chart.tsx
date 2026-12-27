'use client';

import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';

type Point = { date: string; passed: number; failed: number; errors: number; skipped: number };

function shortDate(iso: string) {
  return iso.slice(5);
}

export function ChecksTimelineChart({ data }: { data: Point[] }) {
  const chartData = data.map((d) => ({ ...d, label: shortDate(d.date) }));
  return (
    <div
      className="h-[260px] w-full"
      role="img"
      aria-label="Stacked bar chart of passed, failed and errored checks per day over the last 14 days"
    >
      <ResponsiveContainer width="100%" height="100%">
        <BarChart
          data={chartData}
          margin={{ top: 8, right: 6, left: -14, bottom: 0 }}
          barCategoryGap="28%"
        >
          <CartesianGrid stroke="#e3dfd5" vertical={false} strokeDasharray="3 3" />
          <XAxis
            dataKey="label"
            tick={{ fill: '#667085', fontSize: 11, fontFamily: 'var(--font-geist-mono)' }}
            tickLine={false}
            axisLine={{ stroke: '#cfc9bb' }}
            interval="preserveStartEnd"
            minTickGap={18}
          />
          <YAxis
            allowDecimals={false}
            tick={{ fill: '#667085', fontSize: 11, fontFamily: 'var(--font-geist-mono)' }}
            tickLine={false}
            axisLine={false}
            width={46}
          />
          <Tooltip
            cursor={{ fill: 'rgba(15, 118, 110, 0.06)' }}
            contentStyle={{
              borderRadius: 12,
              border: '1px solid #e3dfd5',
              boxShadow: '0 12px 32px -16px rgba(17,24,28,0.35)',
              fontSize: 12,
              fontFamily: 'var(--font-geist-mono)',
            }}
            labelFormatter={(label) => `Day ${label}`}
          />
          <Bar
            dataKey="passed"
            name="Passed"
            stackId="checks"
            fill="#0f766e"
            radius={[0, 0, 0, 0]}
            maxBarSize={26}
            isAnimationActive={false}
          />
          <Bar
            dataKey="failed"
            name="Failed"
            stackId="checks"
            fill="#b42318"
            maxBarSize={26}
            isAnimationActive={false}
          />
          <Bar
            dataKey="errors"
            name="Errors"
            stackId="checks"
            fill="#d97706"
            radius={[3, 3, 0, 0]}
            maxBarSize={26}
            isAnimationActive={false}
          />
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function ChecksTimelineLegend() {
  return (
    <div className="flex flex-wrap items-center gap-4 text-[12px] text-muted">
      <span className="inline-flex items-center gap-1.5">
        <span className="size-2 rounded-sm bg-ok" aria-hidden /> Passed
      </span>
      <span className="inline-flex items-center gap-1.5">
        <span className="size-2 rounded-sm bg-danger" aria-hidden /> Failed
      </span>
      <span className="inline-flex items-center gap-1.5">
        <span className="size-2 rounded-sm bg-[#d97706]" aria-hidden /> Errors
      </span>
    </div>
  );
}
