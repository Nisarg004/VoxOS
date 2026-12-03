// Connect-style middleware: the bench test-control API (/__bench/*) and the portal's
// fake backend (/api/*). Used by the Vite plugin (vite.config.ts) and by the unit tests
// through a plain node:http server.

import type { IncomingMessage, ServerResponse } from "node:http";
import { Bench, BenchError, type OracleAction } from "./bench.ts";

const MAX_BODY = 64 * 1024;

function send(res: ServerResponse, status: number, body: unknown): void {
  const json = JSON.stringify(body);
  res.statusCode = status;
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.setHeader("Cache-Control", "no-store");
  res.end(json);
}

function readJson(req: IncomingMessage): Promise<unknown> {
  return new Promise((resolve, reject) => {
    let size = 0;
    const chunks: Buffer[] = [];
    req.on("data", (c: Buffer) => {
      size += c.length;
      if (size > MAX_BODY) {
        reject(new BenchError(413, "too_large", "body too large"));
        req.destroy();
        return;
      }
      chunks.push(c);
    });
    req.on("end", () => {
      const text = Buffer.concat(chunks).toString("utf8").trim();
      if (!text) return resolve({});
      try {
        resolve(JSON.parse(text));
      } catch {
        reject(new BenchError(400, "bad_json", "body is not valid JSON"));
      }
    });
    req.on("error", reject);
  });
}

function asObject(body: unknown): Record<string, unknown> {
  if (!body || typeof body !== "object" || Array.isArray(body)) throw new BenchError(400, "bad_body", "body must be a JSON object");
  return body as Record<string, unknown>;
}

export type Next = (err?: unknown) => void;

export function createBenchMiddleware(bench: Bench) {
  return async function benchMiddleware(req: IncomingMessage, res: ServerResponse, next: Next): Promise<void> {
    const url = new URL(req.url ?? "/", "http://127.0.0.1");
    const path = url.pathname;
    if (!path.startsWith("/__bench/") && !path.startsWith("/api/")) return next();
    const method = req.method ?? "GET";
    try {
      // ---- test-control API (docs/EVALS.md)
      if (path === "/__bench/health" && method === "GET") return send(res, 200, bench.health());
      if (path === "/__bench/state" && method === "GET") return send(res, 200, bench.snapshot());
      if (path === "/__bench/reset" && method === "POST") {
        const b = asObject(await readJson(req));
        bench.reset({ variant: b.variant, seed: b.seed, scenario: b.scenario, screen: b.screen });
        return send(res, 200, bench.snapshot());
      }
      if (path === "/__bench/oracle" && method === "POST") {
        bench.dispatch(asObject(await readJson(req)) as unknown as OracleAction, "oracle");
        return send(res, 200, bench.snapshot());
      }
      // UI interactions from the page: same dispatcher, recorded with via "ui".
      if (path === "/__bench/event" && method === "POST") {
        bench.dispatch(asObject(await readJson(req)) as unknown as OracleAction, "ui");
        return send(res, 200, { ok: true, view: bench.view() });
      }

      // ---- portal fake backend (read side; every mutation goes through /__bench/event)
      if (path === "/api/view" && method === "GET") return send(res, 200, bench.view());
      if (path === "/api/clients" && method === "GET") {
        if (!bench.state.portal.logged_in) throw new BenchError(401, "not_logged_in", "log in first");
        return send(res, 200, { clients: bench.clientList() });
      }
      if (path === "/api/returns" && method === "GET") {
        if (!bench.state.portal.logged_in) throw new BenchError(401, "not_logged_in", "log in first");
        const p = bench.state.portal;
        return send(res, 200, {
          period: p.period, query: p.query, page: p.page, page_count: p.page_count,
          total_rows: p.total_rows, rows: bench.visibleRows(),
        });
      }
      throw new BenchError(404, "not_found", `no route ${method} ${path}`);
    } catch (err) {
      if (err instanceof BenchError) return send(res, err.status, { ok: false, error: err.code, message: err.message });
      return send(res, 500, { ok: false, error: "internal", message: String((err as Error)?.message ?? err) });
    }
  };
}
