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
}

interface Place {
  id: string;
  name: string;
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
  restaurant: Place;
  items: Line[];
  total: number;
  eta_minutes: number;
  delivery_address: { line: string };
  flags: { high_value: boolean; over_budget: boolean };
  budget_limit: number | null;
}

export interface Order {
  order_id: string;
  status: string;
  restaurant: Place;
  items: Line[];
  total: number;
  eta_remaining_minutes: number;
  delivery_address: { line: string };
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

async function send(path: string, method: string, body?: unknown): Promise<Response> {
  const token = session.get();
  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers: {
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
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

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  return (await send(path, method, body)).json() as Promise<T>;
}

/** Sends a message to Genie and calls `on` for each server-sent event. */
export async function chat(message: string, conversationId: string | null, on: (e: GenieEvent) => void) {
  const res = await send("/api/chat", "POST", { message, conversation_id: conversationId });
  const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let finished = false;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() ?? "";
      for (const block of blocks) {
        const data = block.split("\n").find((l) => l.startsWith("data: "));
        if (!data) continue; // keep-alive comment
        const event = JSON.parse(data.slice(6)) as GenieEvent;
        finished ||= event.type === "done" || event.type === "error";
        on(event);
      }
    }
  } catch {
    finished = false;
  }
  if (!finished) {
    throw new ApiError(0, "INTERRUPTED", "The connection dropped. Reload to see whether Genie finished.");
  }
}

export const rupees = (n: number) => `₹${n.toLocaleString("en-IN")}`;
export const label = (s: string) => s.replace(/_/g, " ");
