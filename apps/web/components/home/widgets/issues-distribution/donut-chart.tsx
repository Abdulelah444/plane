/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

export type TDistributionDatum = {
  key: string;
  label: string;
  count: number;
  color: string;
};

const SIZE = 96;
const STROKE_WIDTH = 12;
const RADIUS = (SIZE - STROKE_WIDTH) / 2;
const CIRCUMFERENCE = 2 * Math.PI * RADIUS;
const CENTER = SIZE / 2;

export function DistributionDonutChart({ data }: { data: TDistributionDatum[] }) {
  const total = data.reduce((sum, datum) => sum + datum.count, 0);

  let cumulative = 0;
  const segments = data
    .filter((datum) => datum.count > 0)
    .map((datum) => {
      const length = total > 0 ? (datum.count / total) * CIRCUMFERENCE : 0;
      const segment = {
        key: datum.key,
        label: datum.label,
        count: datum.count,
        color: datum.color,
        dasharray: `${length} ${CIRCUMFERENCE - length}`,
        offset: -cumulative,
      };
      cumulative += length;
      return segment;
    });

  return (
    <div className="flex items-center gap-5">
      <svg viewBox={`0 0 ${SIZE} ${SIZE}`} className="size-24 shrink-0" role="img" aria-hidden="true">
        <circle
          cx={CENTER}
          cy={CENTER}
          r={RADIUS}
          fill="none"
          stroke="var(--text-color-tertiary)"
          strokeOpacity={0.25}
          strokeWidth={STROKE_WIDTH}
        />
        {segments.map((segment) => (
          <circle
            key={segment.key}
            cx={CENTER}
            cy={CENTER}
            r={RADIUS}
            fill="none"
            stroke={segment.color}
            strokeWidth={STROKE_WIDTH}
            strokeDasharray={segment.dasharray}
            strokeDashoffset={segment.offset}
            transform={`rotate(-90 ${CENTER} ${CENTER})`}
          />
        ))}
      </svg>

      <ul className="flex min-w-0 flex-1 flex-col gap-1.5">
        {data.map((datum) => (
          <li key={datum.key} className="flex items-center gap-2 text-body-xs-regular">
            <span className="size-2.5 shrink-0 rounded-xs" style={{ backgroundColor: datum.color }} />
            <span className="truncate text-secondary">{datum.label}</span>
            <span className="ml-auto text-primary tabular-nums">{datum.count}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
