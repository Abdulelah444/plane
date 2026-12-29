/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 *
 * The document schema version both sides of a collaborative page agree on.
 *
 * The web editor and the live service run the same document schema (the
 * prop-free extension list the live server and the document codecs share). If
 * the two ever run different builds, a node or mark written by one is unknown
 * to the other (y-tiptap then drops content). Both report this version at
 * startup and the web app warns when they differ.
 */

import { getSchema } from "@tiptap/core";
import {
  CoreEditorExtensionsWithoutProps,
  DocumentEditorExtensionsWithoutProps,
} from "@/extensions/core-without-props";

/** Bump when the document schema contract changes beyond the derived fingerprint. */
export const DOCUMENT_SCHEMA_VERSION = 1;

/** Deterministic, short FNV-1a hash of the schema's node and mark names. */
function fingerprintOf(input: string): string {
  let hash = 0x811c9dc5;
  for (let index = 0; index < input.length; index += 1) {
    hash ^= input.charCodeAt(index);
    hash = Math.imul(hash, 0x01000193);
  }
  return (hash >>> 0).toString(16).padStart(8, "0");
}

let cachedFingerprint: string | null = null;

/**
 * A fingerprint of the document schema (every node and mark name), derived
 * from the same extension list the live server and the codecs build.
 */
export function documentSchemaFingerprint(): string {
  if (cachedFingerprint) return cachedFingerprint;
  const schema = getSchema([...CoreEditorExtensionsWithoutProps, ...DocumentEditorExtensionsWithoutProps]);
  const nodes = Object.keys(schema.nodes).toSorted().join(",");
  const marks = Object.keys(schema.marks).toSorted().join(",");
  cachedFingerprint = fingerprintOf(`${nodes}|${marks}`);
  return cachedFingerprint;
}

export type TDocumentSchemaVersion = {
  version: number;
  fingerprint: string;
};
