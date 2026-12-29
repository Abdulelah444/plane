/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import type { Request, Response } from "express";
import { Controller, Get } from "@plane/decorators";
import { DOCUMENT_SCHEMA_VERSION, documentSchemaFingerprint } from "@plane/editor/lib";

/**
 * The document schema this live service runs. The web editor reports its own
 * and the admin debug view warns when the two differ (a node or mark one side
 * writes would be unknown to the other).
 */
@Controller("/schema-version")
export class SchemaVersionController {
  @Get("/")
  async schemaVersion(_req: Request, res: Response) {
    res.status(200).json({
      schema_version: DOCUMENT_SCHEMA_VERSION,
      fingerprint: documentSchemaFingerprint(),
    });
  }
}
