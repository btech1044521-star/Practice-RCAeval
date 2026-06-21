/**
 * Product branding — single source of truth.
 * Rename here to rebrand the whole app.
 */
export const BRAND = {
  name: 'Loupe',
  /** shown next to the wordmark */
  suffix: 'RCA',
  tagline: 'Autonomous root-cause copilot',
  /** short description under the wordmark */
  subtitle: 'Hypothesis-graph reasoning · live SLA · evidence-backed fixes',
  /** powered-by line */
  engine: 'Neo4j hypothesis graph · SLM planner · read-only harness',
} as const;

export const BRAND_FULL = `${BRAND.name} ${BRAND.suffix}`;
