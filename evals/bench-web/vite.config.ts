import { defineConfig } from "vite";
import { benchPlugin } from "./server/plugin.ts";

const port = Number(process.env.BENCH_PORT ?? 47812);
const noHmr = process.env.BENCH_NO_HMR === "1";

export default defineConfig({
  plugins: [benchPlugin()],
  clearScreen: !noHmr,
  server: {
    host: "127.0.0.1",
    port,
    strictPort: true,
    hmr: noHmr ? false : undefined,
    watch: noHmr ? null : undefined,
  },
  preview: { host: "127.0.0.1", port, strictPort: true },
});
