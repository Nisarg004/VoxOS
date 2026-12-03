// Vite plugin: mounts the bench test-control API + portal backend on the dev server.
// All authoritative state lives in one Bench instance on the server side.

import type { Plugin } from "vite";
import { Bench, SCENARIOS, VARIANTS, type Scenario, type Variant } from "./bench.ts";
import { createBenchMiddleware } from "./http.ts";

function envVariant(): Variant | undefined {
  const v = process.env.BENCH_VARIANT;
  return v && (VARIANTS as readonly string[]).includes(v) ? (v as Variant) : undefined;
}
function envScenario(): Scenario | undefined {
  const s = process.env.BENCH_SCENARIO;
  return s && (SCENARIOS as readonly string[]).includes(s) ? (s as Scenario) : undefined;
}
function envSeed(): number | undefined {
  const s = process.env.BENCH_SEED;
  return s && /^\d+$/.test(s) ? Number(s) : undefined;
}

export function benchPlugin(): Plugin {
  let bench: Bench | undefined;
  return {
    name: "voxos-bench-web",
    configureServer(server) {
      bench ??= new Bench({ variant: envVariant(), seed: envSeed(), scenario: envScenario() });
      // Registered directly (not in a returned hook) so it runs before Vite's own middlewares.
      server.middlewares.use(createBenchMiddleware(bench));
      console.log(
        `[bench-web] test-control API on /__bench/* (variant ${bench.variant}, seed ${bench.seed}, scenario ${bench.scenario}). ` +
          "Test-only login: demo / demo-pass. OTPs are printed here, never in the page.",
      );
    },
  };
}
