/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 *
 * Mascot settings — the simple controls, rendered as a compact row under
 * the copilot header: size, glow, liveliness, sensitivity, palette.
 */

import { type ChangeEvent } from "react";
import { PALETTES } from "./mascot.config";
import type { MascotConfig, MascotPalette } from "./mascot.config";

type Props = {
  config: MascotConfig;
  onChange: (patch: Partial<MascotConfig>) => void;
  onReset: () => void;
};

const PALETTE_OPTIONS: { value: MascotPalette; label: string }[] = [
  { value: "cyan-violet", label: "Cyan / Violet" },
  { value: "ember", label: "Ember" },
  { value: "ocean", label: "Ocean" },
  { value: "mono", label: "Mono" },
];

type SliderProps = {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  onChange: (value: number) => void;
};

function Slider({ label, value, min, max, step, onChange }: SliderProps) {
  return (
    <label className="flex items-center gap-2 text-caption-xs-regular text-secondary">
      <span className="w-16 shrink-0">{label}</span>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(event: ChangeEvent<{ value: string }>) => onChange(Number(event.target.value))}
        className="w-20 accent-accent-primary"
      />
      <span className="w-8 shrink-0 text-right tabular-nums">{value}</span>
    </label>
  );
}

export function MascotSettings({ config, onChange, onReset }: Props) {
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 border-b border-subtle bg-layer-1 px-2 py-1.5">
      <Slider label="Size" value={config.size} min={24} max={120} step={2} onChange={(v) => onChange({ size: v })} />
      <Slider label="Glow" value={config.glow} min={0.3} max={2} step={0.1} onChange={(v) => onChange({ glow: v })} />
      <Slider
        label="Lively"
        value={config.liveliness}
        min={0}
        max={2}
        step={0.1}
        onChange={(v) => onChange({ liveliness: v })}
      />
      <Slider
        label="Sense"
        value={config.sensitivity}
        min={0}
        max={2}
        step={0.1}
        onChange={(v) => onChange({ sensitivity: v })}
      />
      <Slider label="Depth" value={config.depth} min={0} max={2} step={0.1} onChange={(v) => onChange({ depth: v })} />
      <Slider label="Variety" value={config.variety} min={0} max={2} step={0.1} onChange={(v) => onChange({ variety: v })} />
      <Slider
        label="Particles"
        value={config.particleCount}
        min={200}
        max={1200}
        step={50}
        onChange={(v) => onChange({ particleCount: v })}
      />
      <label className="flex items-center gap-2 text-caption-xs-regular text-secondary">
        <span className="w-16 shrink-0">Palette</span>
        <select
          value={config.palette}
          onChange={(event: ChangeEvent<{ value: string }>) => {
            const palette = event.target.value as MascotPalette;
            onChange({ palette, colors: PALETTES[palette] });
          }}
          className="rounded-sm border border-subtle bg-transparent px-1 py-0.5 text-secondary"
        >
          {PALETTE_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </label>
      <button
        type="button"
        onClick={onReset}
        className="rounded-sm px-1.5 py-0.5 text-caption-xs-regular text-tertiary hover:bg-layer-2"
      >
        Reset
      </button>
    </div>
  );
}
