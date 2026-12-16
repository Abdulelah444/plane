/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { useMemo, useState } from "react";
import type { NodeViewProps } from "@tiptap/react";
import { NodeViewWrapper } from "@tiptap/react";
// plane imports
import { Button } from "@makeplane/propel/components/button";
// local imports
import type { TRelationEdge, TRelationNode } from "./types";

type RelationsData = { kind: "relations"; nodes: TRelationNode[]; edges: TRelationEdge[] };

type Props = {
  data: RelationsData;
  editable: boolean;
  /** The module this document describes, drawn as the centre. */
  self?: string;
  onChange: (data: RelationsData) => void;
  onDelete: () => void;
};

const NODE_W = 150;
const NODE_H = 38;
const RADIUS = 150;
const CENTER = 190;
const SIZE = RADIUS * 2 + NODE_W + 40;

/**
 * Build a relations payload from a "Needs and gives" table: each row names
 * another module and what flows in or out. Our code does this; the model never
 * draws the diagram.
 */
export const relationsFromTable = (args: {
  self: string;
  needs: { to: string; what?: string }[];
  gives: { to: string; what?: string }[];
}): RelationsData => {
  const nodes: TRelationNode[] = [];
  const edges: TRelationEdge[] = [];
  const seen = new Set<string>([args.self]);

  const addNode = (label: string): string => {
    if (!seen.has(label)) {
      seen.add(label);
      nodes.push({ id: label, label });
    }
    return label;
  };

  // A module cannot need from or give to itself: that would draw a loop.
  for (const need of args.needs) {
    const target = need?.to?.trim();
    if (!target || target === args.self) continue;
    addNode(target);
    edges.push({ from: target, to: args.self, label: need.what?.trim() || "needs" });
  }
  for (const give of args.gives) {
    const target = give?.to?.trim();
    if (!target || target === args.self) continue;
    addNode(target);
    edges.push({ from: args.self, to: target, label: give.what?.trim() || "gives" });
  }

  return { kind: "relations", nodes: [{ id: args.self, label: args.self }, ...nodes], edges };
};

/** Position nodes on a circle, the described module in the middle. */
export const layoutNodes = (nodes: TRelationNode[], self?: string) => {
  const others = nodes.filter((node) => node.id !== self);
  return nodes.map((node) => {
    if (node.id === self) {
      return { ...node, x: CENTER - NODE_W / 2, y: CENTER - NODE_H / 2, isSelf: true };
    }
    const index = others.findIndex((other) => other.id === node.id);
    const angle = (2 * Math.PI * index) / Math.max(others.length, 1) - Math.PI / 2;
    return {
      ...node,
      x: CENTER + RADIUS * Math.cos(angle) - NODE_W / 2,
      y: CENTER + RADIUS * Math.sin(angle) - NODE_H / 2,
      isSelf: false,
    };
  });
};

/**
 * Relations diagram: a node diagram drawn by our code from a table that names
 * other modules. No model-written drawing — the positions and the arrows are
 * computed from the data, so the picture can only show what the table says.
 */
export const RelationsDiagram = (props: Props) => {
  const { data, editable, self, onChange, onDelete } = props;
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [hovered, setHovered] = useState<string | null>(null);

  const laidOut = useMemo(() => layoutNodes(data.nodes, self), [data.nodes, self]);
  const position = useMemo(() => {
    const map = new Map<string, { x: number; y: number }>();
    laidOut.forEach((node) => map.set(node.id, { x: node.x, y: node.y }));
    return map;
  }, [laidOut]);

  if (data.nodes.length === 0) {
    return (
      <NodeViewWrapper className="data-block data-block-relations my-3" data-block-kind="relations">
        <div className="rounded-md border border-subtle p-2 text-caption-sm-regular text-tertiary">
          Relations needs a table naming other modules (for example &quot;Needs and gives&quot;).
        </div>
      </NodeViewWrapper>
    );
  }

  const removeEdge = (index: number) => {
    onChange({ ...data, edges: data.edges.filter((_, i) => i !== index) });
  };

  return (
    <NodeViewWrapper className="data-block data-block-relations my-3" data-block-kind="relations">
      <div className="min-w-0 rounded-md border border-subtle">
        <div className="flex flex-wrap items-center gap-2 border-b border-subtle p-2">
          <span className="text-body-sm-medium text-primary">Relations</span>
          <span className="text-caption-sm-regular text-tertiary">
            {data.nodes.length} module{data.nodes.length === 1 ? "" : "s"} · {data.edges.length} link
            {data.edges.length === 1 ? "" : "s"}
          </span>
        </div>

        <div className="max-w-full overflow-x-auto">
          <svg
            viewBox={`0 0 ${SIZE} ${SIZE}`}
            width="100%"
            className="mx-auto block h-auto max-w-[420px]"
            role="img"
            aria-label={`Relations: ${data.edges.map((edge) => `${edge.from} to ${edge.to}`).join(", ")}`}
          >
            <defs>
              <marker id="db-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
                <path d="M0,0 L8,4 L0,8 z" style={{ fill: "var(--text-color-tertiary, #6b7280)" }} />
              </marker>
            </defs>

            {data.edges.map((edge, index) => {
              const from = position.get(edge.from);
              const to = position.get(edge.to);
              if (!from || !to) return null;
              const x1 = from.x + NODE_W / 2;
              const y1 = from.y + NODE_H / 2;
              const x2 = to.x + NODE_W / 2;
              const y2 = to.y + NODE_H / 2;
              // Shorten the line so it stops at the node's edge, not its centre.
              const dx = x2 - x1;
              const dy = y2 - y1;
              const length = Math.hypot(dx, dy) || 1;
              const ux = dx / length;
              const uy = dy / length;
              const sx = x1 + ux * (NODE_W / 2.4);
              const sy = y1 + uy * (NODE_H / 2);
              const ex = x2 - ux * (NODE_W / 2.4);
              const ey = y2 - uy * (NODE_H / 2);
              const highlighted = hovered === edge.from || hovered === edge.to;
              return (
                <g key={`${edge.from}->${edge.to}-${edge.label ?? ""}`}>
                  <line
                    x1={sx}
                    y1={sy}
                    x2={ex}
                    y2={ey}
                    strokeWidth={highlighted ? 2 : 1}
                    style={{
                      stroke: highlighted
                        ? "var(--border-color-accent-strong, #3e78ff)"
                        : "var(--border-color-subtle, #e5e7eb)",
                    }}
                    markerEnd="url(#db-arrow)"
                  />
                  <title>{`${edge.from} → ${edge.to}${edge.label ? `: ${edge.label}` : ""}`}</title>
                  {editable && (
                    <text
                      x={(sx + ex) / 2}
                      y={(sy + ey) / 2 - 3}
                      textAnchor="middle"
                      className="cursor-pointer"
                      style={{ fill: "var(--text-color-tertiary, #6b7280)", fontSize: 11 }}
                      onClick={() => removeEdge(index)}
                    >
                      ×
                    </text>
                  )}
                </g>
              );
            })}

            {laidOut.map((node) => (
              <g
                key={node.id}
                onMouseEnter={() => setHovered(node.id)}
                onMouseLeave={() => setHovered(null)}
                className="cursor-default"
              >
                <rect
                  x={node.x}
                  y={node.y}
                  width={NODE_W}
                  height={NODE_H}
                  rx={6}
                  // fill/stroke are set from theme variables: fill="currentColor"
                  // would take the dark TEXT colour and render solid black boxes.
                  style={{
                    fill: node.isSelf
                      ? "var(--background-color-accent-subtle, #eef2ff)"
                      : "var(--background-color-layer-1, #ffffff)",
                    stroke: node.isSelf
                      ? "var(--border-color-accent-strong, #3e78ff)"
                      : "var(--border-color-subtle, #e5e7eb)",
                  }}
                  strokeWidth={node.isSelf ? 2 : 1}
                />
                <text
                  x={node.x + NODE_W / 2}
                  y={node.y + NODE_H / 2 + 4}
                  textAnchor="middle"
                  style={{ fill: "var(--text-color-primary, #1f2329)", fontSize: 12, fontWeight: 500 }}
                >
                  {node.label.length > 18 ? `${node.label.slice(0, 17)}…` : node.label}
                </text>
                <title>{node.label}</title>
              </g>
            ))}
          </svg>
        </div>

        <ul className="m-0 flex list-none flex-col divide-y divide-subtle border-t border-subtle p-0">
          {data.edges.map((edge, index) => (
            <li
              key={`${edge.from}->${edge.to}-${edge.label ?? ""}`}
              className="flex min-w-0 items-center gap-1.5 px-2 py-1"
            >
              <span className="shrink-0 text-caption-sm-regular text-tertiary">{edge.from}</span>
              <span className="shrink-0 text-caption-sm-regular text-tertiary">→</span>
              <span className="shrink-0 text-caption-sm-regular text-primary">{edge.to}</span>
              {edge.label && (
                <span className="min-w-0 truncate text-caption-sm-regular text-tertiary">{edge.label}</span>
              )}
              {editable && (
                <button
                  type="button"
                  className="ml-auto shrink-0 rounded-sm px-1 text-caption-sm-regular text-tertiary hover:text-danger-primary"
                  onClick={() => removeEdge(index)}
                  aria-label={`Remove link ${edge.from} to ${edge.to}`}
                >
                  ×
                </button>
              )}
            </li>
          ))}
        </ul>

        <div className="flex items-center justify-end gap-2 p-1.5">
          {confirmDelete ? (
            <>
              <span className="mr-auto text-caption-sm-regular text-danger-primary">Delete this diagram?</span>
              <Button
                variant="secondary"
                size="sm"
                stretch="auto"
                label="Cancel"
                onClick={() => setConfirmDelete(false)}
              />
              <Button variant="danger" size="sm" stretch="auto" label="Delete" onClick={onDelete} />
            </>
          ) : (
            editable && (
              <Button
                variant="secondary"
                size="sm"
                stretch="auto"
                label="Delete block"
                onClick={() => setConfirmDelete(true)}
              />
            )
          )}
        </div>
      </div>
    </NodeViewWrapper>
  );
};

/** The tiptap node view for a relations diagram. */
export const RelationsBlockView = (props: NodeViewProps) => {
  const data = (props.node.attrs.data as RelationsData | null) ?? { kind: "relations", nodes: [], edges: [] };
  return (
    <RelationsDiagram
      data={data}
      editable={props.editor.isEditable}
      self={typeof props.node.attrs.self === "string" ? props.node.attrs.self : undefined}
      onChange={(next) => props.updateAttributes({ data: next })}
      onDelete={props.deleteNode}
    />
  );
};
