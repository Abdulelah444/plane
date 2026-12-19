/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { describe, expect, it, vi } from "vitest";
import { TemplateService } from "./template.service";

describe("TemplateService.destroy", () => {
  it("issues one DELETE to the template URL and does not recurse", async () => {
    const service = new TemplateService("https://api.plane.so");

    // The base APIService.delete is the only network call; spy on it so a
    // recursive self-call (the old bug) would recurse instead of resolving.
    const deleteSpy = vi.spyOn(service, "delete").mockResolvedValue({ data: undefined } as never);

    await service.destroy("acme", "proj-1", "tpl-9");

    expect(deleteSpy).toHaveBeenCalledTimes(1);
    expect(deleteSpy).toHaveBeenCalledWith("/api/workspaces/acme/projects/proj-1/templates/tpl-9/");
  });

  it("rethrows the response body on failure", async () => {
    const service = new TemplateService("https://api.plane.so");
    const body = { error: "not found" };
    vi.spyOn(service, "delete").mockRejectedValue({ response: { data: body } });

    await expect(service.destroy("acme", "proj-1", "tpl-9")).rejects.toEqual(body);
  });
});
