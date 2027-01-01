/**
 * Copyright (c) 2023-present Plane Software, Inc. and contributors
 * SPDX-License-Identifier: AGPL-3.0-only
 * See the LICENSE file for details.
 */

// assets
import LogoSpinnerDark from "@/app/assets/images/logo-spinner-dark.gif?url";
import LogoSpinnerLight from "@/app/assets/images/logo-spinner-light.gif?url";

/**
 * The same markup on the server and the client: the theme picks the image through CSS
 * (the inline theme script sets the class before React loads), never through a
 * `resolvedTheme` read during render — that is what made hydration fail (React #418).
 */
export function LogoSpinner() {
  return (
    <div className="flex items-center justify-center">
      <img
        src={LogoSpinnerLight}
        alt="logo"
        className="h-6 w-auto object-contain sm:h-11 dark:hidden"
        data-theme="light"
      />
      <img
        src={LogoSpinnerDark}
        alt="logo"
        className="hidden h-6 w-auto object-contain sm:h-11 dark:block"
        data-theme="dark"
      />
    </div>
  );
}
