/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { observer } from "mobx-react";
// local imports
import { VisualFrame } from "./visual-frame";

type Props = {
  /** The visual's Mermaid source. */
  diagram: string;
  /** The block's caption, shown above the drawing. */
  caption: string;
  /** The block's own frame height, when it has one, in px. */
  minHeight?: number;
  className?: string;
};

/**
 * A Mermaid diagram, as a template author sees it before accepting a section.
 *
 * It is drawn through the shared sandboxed frame — the same frame and the same
 * opacity contract as an HTML block, never `allow-same-origin` — from a minimal
 * page whose only input is the diagram's source. Mermaid loads lazily through
 * the sandbox shell's `import()`, which the preview CSP allows (`script-src
 * 'unsafe-inline' 'unsafe-eval' blob:`), so a surface with no diagram pays
 * nothing for it. Mermaid renders inert SVG with `securityLevel: "strict"`, and
 * its own HTML is sanitised by Mermaid itself.
 */
export const MermaidPreview = observer(function MermaidPreview(props: Props) {
  const { diagram, caption, minHeight, className } = props;
  return (
    <VisualFrame
      source={mermaidDocument(diagram)}
      minHeight={minHeight ?? 320}
      title={caption || "A Mermaid diagram"}
      className={className}
    />
  );
});

/** Mermaid's module name, as the editor loads it: Vite resolves it to its bundle. */
const MERMAID_MODULE = "mermaid";

/**
 * A minimal page that draws one Mermaid diagram.
 *
 * The source is JSON-encoded into a script, so no diagram text can end the
 * script or add a tag: it arrives as a string literal. The page fetches nothing
 * else — no stylesheet, no font, no icon — so it draws from the source alone.
 */
const mermaidDocument = (diagram: string): string =>
  `<!doctype html><html><head><meta charset="utf-8" /><style>
     body{margin:0;padding:8px;font-family:system-ui,sans-serif;text-align:center}
     .error{color:#b42318;font-size:12px}
   </style></head><body>
   <div id="diagram"></div>
   <p id="error" class="error" hidden></p>
   <script type="module">
     const source = ${JSON.stringify(String(diagram))};
     try {
       const module = await import(${JSON.stringify(MERMAID_MODULE)});
       const mermaid = module.default || module;
       mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: "neutral" });
       const id = "plane-mermaid-" + Math.random().toString(36).slice(2, 10);
       const rendered = await mermaid.render(id, source);
       document.getElementById("diagram").innerHTML = rendered.svg;
     } catch (error) {
       const strip = document.getElementById("error");
       strip.hidden = false;
       strip.textContent = "This diagram could not be drawn.";
     }
   </script></body></html>`;
