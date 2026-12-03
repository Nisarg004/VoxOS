// Page controller: renders the server's view model and reports every interaction to
// POST /__bench/event (recorded server-side with via "ui"). The server is authoritative;
// the page never decides outcomes itself. It polls /__bench/health every 500 ms and
// re-renders when the generation (reset) or version (oracle change) moves.

import type { View } from "../server/bench.ts";
import { render } from "./render.ts";
import "./styles.css";

const root = document.getElementById("app") as HTMLElement;
let view: View | null = null;
let renderedGeneration = -1;
let inFlight = 0;
let chain: Promise<void> = Promise.resolve();
/** Last value reported to the server per text field, to catch values set without input events. */
const lastSent = new Map<string, string>();

type Action = { action: "press" | "set"; id: string; value?: string | boolean };

const TEXT_SEL = "[data-bench-ui=text]";

function act(a: Action, rerender: boolean): void {
  inFlight++;
  if (a.action === "set" && typeof a.value === "string") lastSent.set(a.id, a.value);
  chain = chain
    .then(async () => {
      const r = await fetch("/__bench/event", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(a),
      });
      const j = await r.json();
      if (r.ok && j.view) {
        view = j.view as View;
        if (rerender) draw(false);
        else markBody();
      } else {
        console.warn("[bench-web] action rejected", a.id, j);
        if (rerender) await refresh();
      }
    })
    .catch((e) => console.error("[bench-web] event failed", e))
    .finally(() => { inFlight--; });
}

/** Report text fields whose DOM value changed without an input event (e.g. set programmatically). */
function flushText(): void {
  root.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>(TEXT_SEL).forEach((el) => {
    const id = el.dataset.benchId!;
    if ((lastSent.get(id) ?? "") !== el.value) act({ action: "set", id, value: el.value }, false);
  });
}

function markBody(): void {
  if (!view) return;
  const b = document.body.dataset;
  b.benchVariant = view.variant;
  b.benchScreen = view.screen;
  b.benchGeneration = String(view.generation);
  b.benchVersion = String(view.version);
  b.benchReady = "1";
}

/** Re-render. `fromServer` = state changed outside this page (reset/oracle): take every value from the server. */
function draw(fromServer: boolean): void {
  if (!view) return;
  const sameGen = renderedGeneration === view.generation;
  const prev = new Map<string, string>();
  root.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>(TEXT_SEL).forEach((el) => prev.set(el.dataset.benchId!, el.value));
  const active = document.activeElement as HTMLInputElement | null;
  const focusId = active?.closest?.("[data-bench-id]")?.getAttribute("data-bench-id") ?? null;
  let selStart: number | null = null;
  let selEnd: number | null = null;
  try { selStart = active?.selectionStart ?? null; selEnd = active?.selectionEnd ?? null; } catch { /* not a text input */ }

  render(root, view);

  root.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>(TEXT_SEL).forEach((el) => {
    const id = el.dataset.benchId!;
    // The server never stores the password: keep what the user typed while the session lasts.
    if (id === "login_pass") { if (sameGen && prev.has(id)) el.value = prev.get(id)!; }
    else if (!fromServer && sameGen && prev.has(id)) el.value = prev.get(id)!;
    lastSent.set(id, el.value);
  });
  if (!sameGen) { lastSent.clear(); window.scrollTo(0, 0); }
  renderedGeneration = view.generation;
  if (focusId && sameGen) {
    const el = root.querySelector<HTMLElement>(`[data-bench-id="${CSS.escape(focusId)}"]`);
    const target = (el?.matches("input,textarea,select,button,a") ? el : el?.querySelector<HTMLElement>("button")) ?? null;
    if (target) {
      target.focus();
      if (selStart !== null && (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement)) {
        try { target.setSelectionRange(selStart, selEnd ?? selStart); } catch { /* type without selection */ }
      }
    }
  }
  markBody();
}

async function refresh(): Promise<void> {
  const r = await fetch("/api/view", { cache: "no-store" });
  view = (await r.json()) as View;
  draw(true);
}

async function poll(): Promise<void> {
  if (inFlight > 0 || !view) return;
  try {
    const h = await (await fetch("/__bench/health", { cache: "no-store" })).json();
    if (inFlight > 0) return;
    if (h.generation !== view.generation || h.version !== view.version) {
      const r = await fetch("/api/view", { cache: "no-store" });
      const next = (await r.json()) as View;
      if (inFlight > 0) return;
      view = next;
      draw(true);
    }
  } catch { /* server restarting */ }
}

// ---------------------------------------------------------------- interaction wiring

root.addEventListener("click", (ev) => {
  const t = ev.target as Element;
  const option = t.closest<HTMLElement>("[data-bench-option]");
  if (option) {
    const group = option.closest<HTMLElement>("[data-bench-ui=segment]");
    if (group) {
      ev.preventDefault();
      act({ action: "set", id: group.dataset.benchId!, value: option.dataset.benchOption! }, true);
    }
    return;
  }
  const el = t.closest<HTMLElement>("[data-bench-id]");
  if (!el || el.dataset.benchUi !== "press") return;
  ev.preventDefault();
  const button = el.matches("button") ? (el as HTMLButtonElement) : el.querySelector("button");
  if (button?.disabled) return;
  flushText();
  act({ action: "press", id: el.dataset.benchId! }, true);
});

root.addEventListener("input", (ev) => {
  const el = (ev.target as Element).closest<HTMLInputElement | HTMLTextAreaElement>(TEXT_SEL);
  if (!el) return;
  const id = el.dataset.benchId!;
  act({ action: "set", id, value: el.value }, id === "client_search");
});

root.addEventListener("change", (ev) => {
  const el = ev.target as HTMLInputElement | HTMLSelectElement;
  const id = el.dataset?.benchId;
  if (!id) return;
  switch (el.dataset.benchUi) {
    case "select": act({ action: "set", id, value: el.value }, true); break;
    case "check": act({ action: "set", id, value: (el as HTMLInputElement).checked }, true); break;
    case "radio": if ((el as HTMLInputElement).checked) act({ action: "press", id }, true); break;
    case "text": {
      // A final value that never produced an input event (e.g. date pickers in some engines).
      const v = (el as HTMLInputElement).value;
      if ((lastSent.get(id) ?? "") !== v) act({ action: "set", id, value: v }, false);
      break;
    }
  }
});

// Forms never navigate: Enter triggers the default button's click (handled above).
root.addEventListener("submit", (ev) => ev.preventDefault());

void refresh();
setInterval(() => { void poll(); }, 500);
