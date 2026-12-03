// Deterministic, seeded fixture data for the fictional "Returns Portal (Demo)".
// Every value here is derived from (seed, label) through a small seeded PRNG:
// no Math.random, no clock. Same seed => byte-identical data.

/** FNV-1a 32-bit hash of a string. */
export function hash32(str: string): number {
  let h = 0x811c9dc5;
  for (let i = 0; i < str.length; i++) {
    h ^= str.charCodeAt(i);
    h = Math.imul(h, 0x01000193);
  }
  return h >>> 0;
}

/** mulberry32 PRNG: returns floats in [0, 1). */
export function mulberry32(seed: number): () => number {
  let a = seed | 0;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** A PRNG stream for one named purpose under one seed. */
export function rng(seed: number, label: string): () => number {
  return mulberry32(hash32(`bench-web:${seed}:${label}`));
}

function pick<T>(r: () => number, list: readonly T[]): T {
  return list[Math.floor(r() * list.length)] as T;
}

export const PERIODS = ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"] as const;
export const DEFAULT_PERIOD = "2026-09";
export const CLIENT_COUNT = 37;
export const PAGE_SIZE = 10;

export type ReturnStatus = "Pending" | "Filed" | "Overdue";

export interface Client {
  name: string;
  gstin: string;
  /** Seeded return per period (status before any filing in this session, amount in whole INR). */
  returns: Record<string, { status: ReturnStatus; amount: number }>;
}

// Fictional firm-name parts. Combinations are invented for testing.
const NAME_FIRST = [
  "Amberleaf", "Bluepeak", "Copperline", "Dewdrop", "Emberfield", "Fernhill", "Goldcrest",
  "Hazelpoint", "Ironwood", "Jadestone", "Kestrel", "Lumenpath", "Marigold", "Northgate",
  "Opalwave", "Pinecrest", "Quillmark", "Rosewater", "Silverfern", "Tidewell", "Willowbrook",
  "Mehra", "Iyer", "Banerjee", "Kulkarni", "Reddy", "Patel", "Joshi", "Nair", "Gupta", "Desai",
  "Shubh", "Navrang", "Sitara", "Anmol", "Kalpana",
] as const;
const NAME_TRADE = [
  "Textiles", "Traders", "Agro Foods", "Hardware", "Pharma", "Logistics", "Electricals",
  "Spices", "Paper Mills", "Ceramics", "Auto Parts", "Garments", "Steel", "Plastics",
] as const;
const NAME_SUFFIX = ["Pvt Ltd", "LLP", "& Co", "Enterprises", "Industries"] as const;
// Two-digit prefixes used only to make the fake IDs look GSTIN-shaped.
const STATE_PREFIX = ["27", "29", "07", "24", "33", "09", "19", "36", "32", "08"] as const;
const LETTERS = "ABCDEFGHIJKLMNPQRSTUVWXYZ"; // no O, to avoid O/0 confusion when read aloud
const ALNUM = "0123456789ABCDEFGHIJKLMNPQRSTUVWXYZ";

/** Fake GSTIN-format ID, e.g. 27ABCDE1234F1Z5. Not a real registration; checksum is not valid. */
function fakeGstin(r: () => number): string {
  let s = pick(r, STATE_PREFIX);
  for (let i = 0; i < 5; i++) s += pick(r, LETTERS.split(""));
  for (let i = 0; i < 4; i++) s += String(Math.floor(r() * 10));
  s += pick(r, LETTERS.split(""));
  s += String(1 + Math.floor(r() * 9));
  s += "Z";
  s += pick(r, ALNUM.split(""));
  return s;
}

function statusFor(r: () => number, periodIndex: number): ReturnStatus {
  const x = r();
  if (periodIndex <= 3) return x < 0.75 ? "Filed" : x < 0.9 ? "Overdue" : "Pending";
  if (periodIndex === 4) return x < 0.5 ? "Filed" : x < 0.7 ? "Overdue" : "Pending";
  return x < 0.25 ? "Filed" : "Pending";
}

/** The 37 seeded clients, sorted by name. Deterministic per seed. */
export function generateClients(seed: number): Client[] {
  const r = rng(seed, "clients");
  const names = new Set<string>();
  const gstins = new Set<string>();
  const out: Client[] = [];
  let guard = 0;
  while (out.length < CLIENT_COUNT) {
    if (++guard > 10_000) throw new Error("client generation did not converge");
    const name = `${pick(r, NAME_FIRST)} ${pick(r, NAME_TRADE)} ${pick(r, NAME_SUFFIX)}`;
    const gstin = fakeGstin(r);
    if (names.has(name) || gstins.has(gstin)) continue;
    names.add(name);
    gstins.add(gstin);
    const base = 5_000 + Math.floor(r() * 445_000);
    const returns: Client["returns"] = {};
    PERIODS.forEach((p, i) => {
      const amount = Math.round(base * (0.7 + r() * 0.6));
      returns[p] = { status: statusFor(r, i), amount };
    });
    out.push({ name, gstin, returns });
  }
  out.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
  return out;
}

/** 6-digit OTP for (seed, issue index). Index 0 is the first OTP after login; each resend increments it. */
export function otpFor(seed: number, index: number): string {
  const r = rng(seed, `otp:${index}`);
  return String(Math.floor(r() * 1_000_000)).padStart(6, "0");
}

/** Acknowledgement number for a filed return, deterministic from seed + gstin + period. */
export function ackFor(seed: number, gstin: string, period: string): string {
  const h = hash32(`bench-web:${seed}:ack:${gstin}:${period}`);
  return `ACK-${period.replace("-", "")}-${h.toString(16).toUpperCase().padStart(8, "0")}`;
}

/** Indian digit grouping without Intl (stable across runtimes): 1234567 -> "12,34,567". */
export function formatInr(amount: number): string {
  const s = String(Math.trunc(Math.abs(amount)));
  const last3 = s.slice(-3);
  let rest = s.slice(0, -3);
  const groups: string[] = [];
  while (rest.length > 2) {
    groups.unshift(rest.slice(-2));
    rest = rest.slice(0, -2);
  }
  if (rest) groups.unshift(rest);
  const head = groups.join(",");
  return `${amount < 0 ? "-" : ""}₹${head ? head + "," : ""}${last3}`;
}

export const FORM_STATES = [
  "Andhra Pradesh", "Delhi", "Gujarat", "Karnataka", "Kerala", "Maharashtra",
  "Rajasthan", "Tamil Nadu", "Telangana", "Uttar Pradesh", "West Bengal",
] as const;
