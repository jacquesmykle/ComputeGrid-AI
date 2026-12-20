import React, { useId, useMemo } from "react";
import {
  Area,
  AreaChart,
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { EnergySnapshot } from "../../types";
import { formatTimeLtr } from "../../types";
import { Ltr } from "./Ltr";

interface PowerChartProps {
  snapshots: EnergySnapshot[];
  powerCapWatts?: number | null;
  heightClass?: string;
}

interface ChartPoint {
  timeFull: string;
  timeShort: string;
  actual: number | null;
  baseline: number | null;
}

function PowerTooltip({ active, payload }: any) {
  if (!active || !payload?.length) return null;
  const row: ChartPoint | undefined = payload[0]?.payload;
  if (!row) return null;

  return (
    <div
      dir="rtl"
      className="rounded-[7px] px-[13px] py-[9px] text-[13px] leading-[1.65]"
      style={{
        backgroundColor: "var(--ink)",
        color: "var(--paper)",
        boxShadow: "0 4px 16px rgba(8, 23, 46, 0.18)",
      }}
    >
      <div className="font-medium opacity-90">
        <Ltr>{row.timeFull}</Ltr>
      </div>
      <div>
        בפועל{" "}
        <Ltr className="font-semibold">
          {row.actual !== null ? `${Math.round(row.actual)} W` : "—"}
        </Ltr>
      </div>
      <div>
        ללא ניהול{" "}
        <Ltr className="font-semibold">
          {row.baseline !== null ? `${Math.round(row.baseline)} W` : "—"}
        </Ltr>
      </div>
    </div>
  );
}

/**
 * Shared Recharts cluster power timeline styled directly from ComputeGrid-Reference.html:
 * - Chronological left-to-right time axis (dir="ltr") with Hebrew RTL tooltip
 * - Solid cobalt actual line + soft tint fill, dashed neutral unmanaged baseline
 * - Clean horizontal dashed gridlines, 12px ticks, glowing live endpoint marker
 */
export const PowerChart: React.FC<PowerChartProps> = ({
  snapshots,
  powerCapWatts,
  heightClass = "h-[196px] 2xl:h-[222px]",
}) => {
  const gradId = useId();

  const { data, maxY, yTicks } = useMemo(() => {
    const slice = snapshots.slice(-45);

    // Determine whether the visible window spans >= 10 minutes for uniform X-axis formatting
    let useMinutesOnly = false;
    if (slice.length >= 2) {
      const parseUtc = (iso: string) => {
        const hasZone = /([Zz]|[+-]\d{2}:\d{2})$/.test(iso);
        return new Date(hasZone ? iso : `${iso}Z`).getTime();
      };
      const spanMs = Math.abs(parseUtc(slice[slice.length - 1].timestamp) - parseUtc(slice[0].timestamp));
      useMinutesOnly = Number.isFinite(spanMs) && spanMs >= 10 * 60 * 1000;
    }

    const points: ChartPoint[] = slice.map((s) => {
      const full = formatTimeLtr(s.timestamp);
      return {
        timeFull: full,
        timeShort: useMinutesOnly ? full.slice(0, 5) : full,
        actual: Number.isFinite(s.actual_watts) ? Math.round(s.actual_watts) : null,
        baseline: Number.isFinite(s.baseline_watts) ? Math.round(s.baseline_watts) : null,
      };
    });

    let highest = 0;
    for (const p of points) {
      if (p.actual && p.actual > highest) highest = p.actual;
      if (p.baseline && p.baseline > highest) highest = p.baseline;
    }
    if (powerCapWatts && powerCapWatts > highest) highest = powerCapWatts;

    // Always choose clean whole-integer 4-interval scales so Y ticks never produce decimals or clip
    let top = 600;
    if (highest > 600) {
      top = Math.ceil(highest / 200) * 200;
    }
    const step = top / 4;
    const ticks = [0, step, step * 2, step * 3, top];
    return { data: points, maxY: top, yTicks: ticks };
  }, [snapshots, powerCapWatts]);

  if (data.length === 0) {
    return (
      <div
        className={`cg-graph-wrap flex items-center justify-center rounded-[10px] border border-dashed border-[var(--line)] text-[14px] text-[var(--muted)] ${heightClass}`}
        dir="rtl"
      >
        ממתין לדגימות הספק חיות מהאשכול...
      </div>
    );
  }

  const lastIndex = data.length - 1;

  return (
    <figure
      className={`cg-graph-wrap ${heightClass}`}
      aria-label="הספק בפועל בהשוואה להספק ללא ניהול"
    >
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 10, right: 14, left: 0, bottom: 2 }}>
          <defs>
            <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--graph-fill)" stopOpacity={0.75} />
              <stop offset="100%" stopColor="var(--graph-fill)" stopOpacity={0.32} />
            </linearGradient>
          </defs>

          <CartesianGrid vertical={false} stroke="var(--line)" strokeDasharray="3 4" />

          <XAxis
            dataKey="timeShort"
            tick={{ fill: "var(--soft)", fontSize: 12 }}
            axisLine={{ stroke: "var(--line)", strokeWidth: 1 }}
            tickLine={false}
            tickMargin={10}
            minTickGap={64}
            interval="preserveStartEnd"
          />

          <YAxis
            domain={[0, maxY]}
            ticks={yTicks}
            width={42}
            tick={{ fill: "var(--soft)", fontSize: 12 }}
            axisLine={false}
            tickLine={false}
            tickMargin={10}
          />

          <Tooltip
            content={<PowerTooltip />}
            cursor={{ stroke: "var(--soft)", strokeWidth: 1 }}
            isAnimationActive={false}
          />

          {powerCapWatts != null && (
            <ReferenceLine
              y={powerCapWatts}
              stroke="var(--warn)"
              strokeDasharray="5 4"
              strokeWidth={1.5}
              label={{
                value: `${powerCapWatts} W`,
                position: "insideTopRight",
                fill: "var(--warn)",
                fontSize: 12,
                fontWeight: 600,
              }}
            />
          )}

          <Area
            type="monotone"
            dataKey="baseline"
            name="ללא ניהול"
            stroke="var(--base)"
            strokeWidth={1.8}
            strokeDasharray="6 6"
            fill="none"
            dot={false}
            activeDot={false}
            connectNulls={false}
            isAnimationActive={false}
          />

          <Area
            type="monotone"
            dataKey="actual"
            name="בפועל"
            stroke="var(--graph)"
            strokeWidth={2.6}
            fill={`url(#${gradId})`}
            connectNulls={false}
            isAnimationActive={false}
            activeDot={{
              r: 5,
              fill: "var(--graph)",
              stroke: "var(--paper)",
              strokeWidth: 2,
            }}
            dot={(props: any) => {
              if (props.index !== lastIndex || typeof props.cx !== "number" || typeof props.cy !== "number") {
                return <g key={`dot-${props.index}`} />;
              }
              return (
                <g key={`live-dot-${props.index}`}>
                  <circle cx={props.cx} cy={props.cy} r={8} fill="var(--graph)" fillOpacity={0.14} />
                  <circle
                    cx={props.cx}
                    cy={props.cy}
                    r={4.5}
                    fill="var(--graph)"
                    stroke="var(--paper)"
                    strokeWidth={2}
                  />
                </g>
              );
            }}
          />
        </AreaChart>
      </ResponsiveContainer>
    </figure>
  );
};
