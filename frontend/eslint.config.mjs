// Lint config for `npm run lint` (CI runs it; `next lint` was removed in Next 16).
// Next's core web vitals rule set, the "Strict (recommended)" choice `next lint` offered.
import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";

export default defineConfig([
  ...nextVitals,
  globalIgnores([".next/**", "out/**", "build/**", "next-env.d.ts"]),
]);
