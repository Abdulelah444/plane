/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import { makeAutoObservable, runInAction } from "mobx";
// plane imports
import { DOCUMENT_SCHEMA_VERSION, documentSchemaFingerprint } from "@plane/editor";
import { LIVE_BASE_URL, LIVE_BASE_PATH } from "@plane/constants";

/** What the live service reports for the document schema it runs. */
export type TLiveSchemaVersion = {
  schema_version: number;
  fingerprint: string;
};

export type TDocumentSchemaCheck = {
  /** What the web editor runs. */
  web: TLiveSchemaVersion;
  /** What the live service reported, or null while unknown/unreachable. */
  live: TLiveSchemaVersion | null;
  /** True when both are known and differ. */
  mismatch: boolean;
  checked: boolean;
};

const webSchemaVersion = (): TLiveSchemaVersion => ({
  schema_version: DOCUMENT_SCHEMA_VERSION,
  fingerprint: documentSchemaFingerprint(),
});

class DocumentSchemaStore {
  web: TLiveSchemaVersion = webSchemaVersion();
  live: TLiveSchemaVersion | null = null;
  checked = false;
  private inFlight: Promise<void> | null = null;

  constructor() {
    makeAutoObservable(this, {}, { autoBind: true });
  }

  get mismatch(): boolean {
    if (!this.live) return false;
    return this.live.schema_version !== this.web.schema_version || this.live.fingerprint !== this.web.fingerprint;
  }

  get check(): TDocumentSchemaCheck {
    return { web: this.web, live: this.live, mismatch: this.mismatch, checked: this.checked };
  }

  /** Ask the live service for its schema version once per page load. */
  run = async () => {
    if (this.checked || this.inFlight) return this.inFlight ?? undefined;
    this.web = webSchemaVersion();
    const base = (LIVE_BASE_URL ?? "").trim() || window.location.origin;
    const url = `${base}${LIVE_BASE_PATH ?? ""}/schema-version/`;
    this.inFlight = (async () => {
      try {
        const response = await fetch(url, { credentials: "omit" });
        if (response.ok) {
          const data = (await response.json()) as Partial<TLiveSchemaVersion>;
          if (typeof data.schema_version === "number" && typeof data.fingerprint === "string") {
            runInAction(() => {
              this.live = { schema_version: data.schema_version as number, fingerprint: data.fingerprint as string };
            });
          }
        }
      } catch {
        // The live service may be unreachable (or CORS-blocked in dev); the
        // check is advisory and must never break the app.
      } finally {
        runInAction(() => {
          this.checked = true;
          this.inFlight = null;
        });
      }
    })();
    return this.inFlight;
  };
}

export const documentSchemaStore = new DocumentSchemaStore();
