/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

import en from "../../../../../packages/i18n/src/locales/en/copilot.json";

/**
 * A test double for ``@plane/i18n``.
 *
 * The real instance formats ICU through i18next-icu, which does not interpolate
 * under the vitest jsdom transform. Rather than making every copilot component
 * test assert raw ``{count, plural}`` templates, this mock reads the genuine
 * English locale file and formats the small ICU subset the copilot uses, so the
 * tests assert the same copy a user sees.
 */

/** Resolve a dotted key against the ``copilot`` namespace file. */
function lookup(key: string): string {
  const parts = key.split(".");
  let node: unknown = en;
  for (const part of parts) {
    if (node && typeof node === "object" && part in (node as Record<string, unknown>)) {
      node = (node as Record<string, unknown>)[part];
    } else {
      return key;
    }
  }
  return typeof node === "string" ? node : key;
}

/** Format the ICU subset the copilot uses: plain ``{name}`` and ``{count, plural, …}``. */
export function formatEnglish(template: string, params?: Record<string, unknown>): string {
  const source = params ?? {};
  const withPlurals = template.replace(
    /\{(\w+),\s*plural,\s*((?:\w+\{[^}]*\}\s*)+)\}/g,
    (_match, name: string, cases: string) => {
      const count = Number(source[name] ?? 0);
      const category = new Intl.PluralRules("en").select(count);
      const forms: Record<string, string> = {};
      for (const match of cases.matchAll(/(\w+)\{([^}]*)\}/g)) forms[match[1]] = match[2];
      const body = forms[category] ?? forms.other ?? "";
      return body.replace(/#/g, String(count));
    }
  );
  return withPlurals.replace(/\{(\w+)\}/g, (_match, name: string) => String(source[name] ?? `{${name}}`));
}

export const t = (key: string, params?: Record<string, unknown>): string => formatEnglish(lookup(key), params);

/** The module shape ``@plane/i18n`` exposes, as the tests consume it. */
const mockI18n = {
  TranslationProvider: ({ children }: { children: React.ReactNode }) => children,
  initPromise: Promise.resolve(),
  useTranslation: () => ({
    t,
    currentLocale: "en" as const,
    changeLanguage: async () => undefined,
    languages: [],
  }),
};

export default mockI18n;
