import { defineConfig, devices } from "@playwright/test";

// e2e runs its own server on a separate port so it never disturbs a dev server on 47812.
const port = Number(process.env.E2E_PORT ?? 47822);

export default defineConfig({
  testDir: "e2e",
  fullyParallel: false,
  workers: 1, // one bench, one shared state
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    ...devices["Desktop Chrome"],
    viewport: { width: 1280, height: 900 },
  },
  projects: [{ name: "chromium", use: { browserName: "chromium" } }],
  webServer: {
    // --bypass-lock: Vite 8 refuses a second dev server per project; this one is on its own port.
    command: "npm run serve -- --bypass-lock",
    url: `http://127.0.0.1:${port}/__bench/health`,
    env: { BENCH_PORT: String(port) },
    reuseExistingServer: false,
    timeout: 60_000,
    stdout: "ignore",
  },
});
