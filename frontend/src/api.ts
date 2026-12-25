/** Types and calls for the Twiggy REST API and the Genie event stream. */

export type Diet = "nonveg" | "eggetarian" | "veg" | "jain";

export interface User {
  id: string;
  email: string;
  name: string;
  diet: Diet;
  allergens: string[];
  default_budget: number | null;
  city: string;
  locality: string;
  address_line: string;
}

export interface Meta {
  cities: Record<string, string[]>;
  diets: Diet[];
  allergens: string[];
  high_value_threshold: number;
}

export interface Line {
  dish_id: string;
  name: string;
  price: number;
  quantity: number;
  line_total: number;
  /** Group orders: who eats this. Missing for the host's own dishes. */
  for?: string;
}

export interface Place {
  id: string;
  name: string;
  cuisine: string;
}

export interface Cart {
  restaurant: Place | null;
  items: Line[];
  item_count: number;
  total: number;
  eta_minutes: number | null;
  budget: { limit: number | null; over_budget: boolean; remaining: number | null };
  high_value: boolean;
}

export interface Preview {
  /** Only in answers from the REST API, never in chat events. */
  confirmation_id?: string;
  restaurant: Place;
  items: Line[];
  total: number;
  eta_minutes: number;
  delivery_address: { line: string };
  flags: { high_value: boolean; over_budget: boolean };
  budget_limit: number | null;
}

export type OrderStatus = "PLACED" | "ACCEPTED" | "PREPARING" | "OUT_FOR_DELIVERY" | "DELIVERED" | "CANCELLED";

export interface Order {
  order_id: string;
  status: OrderStatus;
  restaurant: Place;
  items: Line[];
  total: number;
  eta_remaining_minutes: number;
  delivery_address: { line: string };
  placed_at: string;
  can_cancel: boolean;
  timeline: { status: OrderStatus; at: string; reached: boolean }[];
}

export interface Usuals {
  dishes: { dish_id: string; name: string; usual_quantity: number; restaurant: Place; can_order_now: boolean }[];
}

export interface Suggestions {
  time_of_day: string;
  weather: { temperature_c: number; condition: "rainy" | "hot" | "cold" | "mild" } | null;
  picks: { dish_id: string; name: string; price: number; restaurant: Place; reason: string }[];
}

export interface ApiToken {
  id: string;
  label: string;
  prefix: string;
  created_at: string;
  last_used_at: string | null;
  revoked: boolean;
}

export interface Restaurant extends Place {
  rating: number;
  eta_minutes: number;
  compatible_dish_count: number;
}

export interface Dish {
  id: string;
  name: string;
  price: number;
  veg_type: "veg" | "egg" | "nonveg";
  spice_level: number;
  allergens: string[];
  rating: number;
}

export interface Group {
  code: string;
  status: "OPEN" | "ORDERED" | "CANCELLED" | "EXPIRED";
  host_name: string;
  restaurant: Place;
  members: { id: string; name: string; is_host: boolean }[];
  items: (Line & { member_id: string })[];
  total: number;
  order: { status: OrderStatus; eta_remaining_minutes: number } | null;
  me: string | null;
}

export interface TraceStep {
  id: number;
  name: string;
  args: Record<string, unknown>;
  ok?: boolean;
  summary?: string;
}

export interface Awaiting {
  total: number;
  second_time: boolean;
}

export type GenieEvent =
  | { type: "start"; conversation_id: string }
  | { type: "token"; text: string }
  | ({ type: "tool_call" } & TraceStep)
  | { type: "tool_result"; id: number; name: string; ok: boolean; summary: string }
  | { type: "cart"; cart: Cart }
  | { type: "preview"; preview: Preview }
  | { type: "order"; order: Order }
  | { type: "error"; code: string; message: string }
  | { type: "done"; reply: string; preview: Preview | null; awaiting_confirmation: Awaiting | null };

export interface StoredTurn {
  user: string;
  reply: string;
  trace: TraceStep[];
  preview: Preview | null;
  order: Order | null;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

const TOKEN_KEY = "twiggy.token";
export const session = {
  get: () => localStorage.getItem(TOKEN_KEY),
  set: (t: string) => localStorage.setItem(TOKEN_KEY, t),
  clear: () => localStorage.removeItem(TOKEN_KEY),
};

let onExpired = () => {};
export const setOnExpired = (fn: () => void) => {
  onExpired = fn;
};

interface Extra {
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

async function send(path: string, method: string, body?: unknown, extra: Extra = {}): Promise<Response> {
  const token = session.get();
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers: {
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...extra.headers,
      },
      signal: extra.signal,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "OFFLINE", "Could not reach Twiggy. Check your connection and try again.");
  }
  if (res.ok) return res;
  const err = (await res.json().catch(() => null))?.error;
  if (res.status === 401 && token) onExpired();
  const fields = Array.isArray(err?.details)
    ? err.details.map((d: { field: string; message: string }) => `${d.field}: ${d.message}`).join(". ")
    : "";
  throw new ApiError(res.status, err?.code ?? "ERROR", fields || err?.message || "Something went wrong. Try again.");
}

export async function api<T>(path: string, method = "GET", body?: unknown, headers?: Extra["headers"]): Promise<T> {
  const res = await send(path, method, body, { headers });
  return (res.status === 204 ? undefined : await res.json()) as T;
}

/** Reads server-sent events. (EventSource cannot send our Authorization header.) */
async function readEvents(res: Response, on: (data: unknown) => void) {
  const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop() ?? "";
    for (const block of blocks) {
      const data = block.split("\n").find((l) => l.startsWith("data: "));
      if (data) on(JSON.parse(data.slice(6))); // anything else is a keep-alive comment
    }
  }
}

/**
 * Follows a live endpoint and reconnects after a dropped connection, until `on` returns true (finished).
 * Returns a function that stops it.
 */
export function follow<T>(path: string, on: (data: T) => boolean, headers?: Extra["headers"]): () => void {
  const stop = new AbortController();
  let finished = false;
  void (async () => {
    for (let wait = 1000; !stop.signal.aborted && !finished; wait = Math.min(wait * 2, 30_000)) {
      try {
        const res = await send(path, "GET", undefined, { headers, signal: stop.signal });
        await readEvents(res, (data) => {
          wait = 1000;
          finished = on(data as T) || finished;
        });
      } catch (e) {
        if (e instanceof ApiError && e.status >= 400 && e.status < 500 && e.status !== 429) return; // gone
      }
      if (!finished) await new Promise((r) => setTimeout(r, wait));
    }
  })();
  return () => stop.abort();
}

/** Sends a message to Genie and calls `on` for each server-sent event. */
export async function chat(message: string, conversationId: string | null, on: (e: GenieEvent) => void) {
  const res = await send("/api/chat", "POST", { message, conversation_id: conversationId });
  let finished = false;
  try {
    await readEvents(res, (data) => {
      const event = data as GenieEvent;
      finished ||= event.type === "done" || event.type === "error";
      on(event);
    });
  } catch {
    finished = false;
  }
  if (!finished) {
    throw new ApiError(0, "INTERRUPTED", "The connection dropped. Reload to see whether Genie finished.");
  }
}

export const rupees = (n: number) => `₹${n.toLocaleString("en-IN")}`;
export const label = (s: string) => s.replace(/_/g, " ");
