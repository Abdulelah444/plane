/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it } from "vitest";
import { DOCUMENT_SCHEMA_VERSION, documentSchemaFingerprint } from "../schema-version";

describe("document schema version", () => {
  it("exposes a numeric schema version", () => {
    expect(typeof DOCUMENT_SCHEMA_VERSION).toBe("number");
    expect(DOCUMENT_SCHEMA_VERSION).toBeGreaterThan(0);
  });

  it("derives a stable fingerprint from the document schema", () => {
    const first = documentSchemaFingerprint();
    expect(first).toMatch(/^[0-9a-f]{8}$/);
    // Cached, so asking again gives the same value.
    expect(documentSchemaFingerprint()).toBe(first);
  });
});
