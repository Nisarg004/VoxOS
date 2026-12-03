import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { Bench, VALID_PASSWORD } from "../server/bench.ts";
import { createBenchMiddleware } from "../server/http.ts";

let server: Server;
let base = "";

before(async () => {
  const bench = new Bench({ log: () => {} });
  const mw = createBenchMiddleware(bench);
  server = createServer((req, res) => {
    void mw(req, res, () => { res.statusCode = 404; res.end("fallthrough"); });
  });
  await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
  base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});
after(() => new Promise<void>((r) => server.close(() => r())));

async function call(method: string, path: string, body?: unknown): Promise<{ status: number; json: any }> {
  const r = await fetch(base + path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body),
  });
  return { status: r.status, json: await r.json() };
}

test("health has the documented shape", async () => {
  const { status, json } = await call("GET", "/__bench/health");
  assert.equal(status, 200);
  assert.equal(json.ok, true);
  assert.equal(json.bench, "web");
  assert.equal(json.variant, "A");
  assert.equal(json.seed, 0);
  assert.equal(typeof json.generation, "number");
});

test("reset -> oracle -> state round trip; event endpoint records via ui", async () => {
  let r = await call("POST", "/__bench/reset", { variant: "B", seed: 2, scenario: "logged_out" });
  assert.equal(r.status, 200);
  assert.equal(r.json.variant, "B");
  assert.equal(r.json.screen, "login");
  assert.deepEqual(r.json.events, []);
  r = await call("POST", "/__bench/oracle", { action: "set", id: "login_user", value: "demo" });
  assert.equal(r.status, 200);
  assert.equal(r.json.state.portal.login_user, "demo");
  assert.equal(r.json.events[0].via, "oracle");
  r = await call("POST", "/__bench/event", { action: "set", id: "login_pass", value: VALID_PASSWORD });
  assert.equal(r.status, 200);
  assert.equal(r.json.ok, true);
  assert.equal(r.json.view.screen, "login");
  assert.equal(r.json.view.test_only, undefined);
  r = await call("POST", "/__bench/event", { action: "press", id: "login_submit" });
  assert.equal(r.json.view.screen, "otp");
  const st = await call("GET", "/__bench/state");
  assert.match(st.json.state.test_only.otp, /^\d{6}$/);
  assert.deepEqual(st.json.events.map((e: any) => e.via), ["oracle", "ui", "ui"]);
  assert.ok(!JSON.stringify(st.json).includes(VALID_PASSWORD));
});

test("errors are JSON with status codes", async () => {
  await call("POST", "/__bench/reset", {});
  let r = await call("POST", "/__bench/oracle", { action: "press", id: "returns_dashboard_btn" });
  assert.equal(r.status, 409);
  assert.equal(r.json.ok, false);
  assert.equal(r.json.error, "not_available");
  r = await call("POST", "/__bench/reset", "{not json");
  assert.equal(r.status, 400);
  assert.equal(r.json.error, "bad_json");
  r = await call("POST", "/__bench/reset", { variant: "Z" });
  assert.equal(r.status, 400);
  r = await call("GET", "/api/clients");
  assert.equal(r.status, 401);
  r = await call("GET", "/__bench/nope");
  assert.equal(r.status, 404);
});

test("api read endpoints after login", async () => {
  await call("POST", "/__bench/reset", { scenario: "logged_in", seed: 0 });
  const c = await call("GET", "/api/clients");
  assert.equal(c.status, 200);
  assert.equal(c.json.clients.length, 37);
  const rr = await call("GET", "/api/returns");
  assert.equal(rr.json.rows.length, 10);
  assert.equal(rr.json.page_count, 4);
});

test("non-bench paths fall through to the next handler", async () => {
  const r = await fetch(base + "/index.html");
  assert.equal(r.status, 404);
  assert.equal(await r.text(), "fallthrough");
});
