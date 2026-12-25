import { useEffect, useState } from "react";

import { api, follow, label, type Line, type Order, type OrderStatus, type Preview, rupees, type TraceStep } from "./api";

function Lines({ items }: { items: Line[] }) {
  return (
    <ul className="divide-y divide-dashed divide-line">
      {items.map((i) => (
        <li key={`${i.dish_id} ${i.for ?? ""}`} className="flex justify-between gap-4 py-2">
          <span>
            {i.name} <span className="opacity-70">× {i.quantity}</span>
            {i.for && <span className="block text-sm opacity-70">for {i.for}</span>}
          </span>
          <span className="tabular-nums">{rupees(i.line_total)}</span>
        </li>
      ))}
    </ul>
  );
}

/** What the user is about to agree to. Rendered from server data, never from the model's words. */
export function PreviewCard({ preview: p }: { preview: Preview }) {
  return (
    <section aria-label="Order preview" className="w-full max-w-md rounded-2xl border-2 border-turmeric bg-card p-4">
      <h3 className="font-display text-lg font-bold">{p.restaurant.name}</h3>
      <Lines items={p.items} />
      <p className="flex justify-between border-t border-line pt-2 text-lg font-bold">
        <span>Total</span>
        <span className="tabular-nums">{rupees(p.total)}</span>
      </p>
      <p className="mt-2 text-sm text-muted">
        About {p.eta_minutes} min to {p.delivery_address.line}
      </p>
      {p.flags.over_budget && p.budget_limit !== null && (
        <p className="mt-2 rounded-lg bg-chilli-soft px-3 py-2 text-sm text-chilli">
          {rupees(p.total - p.budget_limit)} over your {rupees(p.budget_limit)} budget
        </p>
      )}
      {p.flags.high_value && (
        <p className="mt-2 rounded-lg bg-turmeric-soft px-3 py-2 text-sm">Large order: you will be asked to confirm twice.</p>
      )}
      <p className="mt-2 text-sm text-muted">Not ordered yet.</p>
    </section>
  );
}

const STAGE: Record<OrderStatus, string> = {
  PLACED: "Order placed",
  ACCEPTED: "Accepted by the restaurant",
  PREPARING: "Being cooked",
  OUT_FOR_DELIVERY: "On its way",
  DELIVERED: "Delivered",
  CANCELLED: "Order cancelled",
};
export const stageName = (s: OrderStatus) => STAGE[s];

const clock = (iso: string) => new Date(iso).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
export const isFinal = (s: OrderStatus) => s === "DELIVERED" || s === "CANCELLED";

/** Four bars, one per step after placing. Decorative: the heading says the same in words. */
function Progress({ order: o }: { order: Order }) {
  const steps = o.timeline.filter((t) => t.status !== "PLACED" && t.status !== "CANCELLED");
  return (
    <div className="mt-3 flex gap-1" aria-hidden="true">
      {steps.map((t) => (
        <span key={t.status} className={`h-1.5 flex-1 rounded-full ${t.reached ? "bg-turmeric" : "bg-white/20"}`} />
      ))}
    </div>
  );
}

/** An order that keeps itself up to date over /api/orders/{id}/events until it is delivered or cancelled. */
export function OrderCard({ order, details = false }: { order: Order; details?: boolean }) {
  const [o, setOrder] = useState(order);
  const [error, setError] = useState("");
  const { order_id: id, status: first } = order;

  useEffect(() => {
    if (isFinal(first)) return;
    return follow<Order>(`/api/orders/${id}/events`, (next) => {
      setOrder(next);
      return isFinal(next.status);
    });
  }, [id, first]);

  async function cancel() {
    if (!window.confirm(`Cancel your order from ${o.restaurant.name}?`)) return;
    setError("");
    try {
      setOrder(await api<Order>(`/api/orders/${id}/cancel`, "POST"));
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const live = !isFinal(o.status);
  const soft = live ? "text-white/80" : "text-muted";
  return (
    <section
      aria-label={`Order ${o.order_id}`}
      className={`w-full max-w-md rounded-2xl p-4 ${live ? "bg-leaf text-white" : "border border-line bg-card"}`}
    >
      <h3 role="status" className="font-display text-lg font-bold">
        {STAGE[o.status]}
      </h3>
      <p className="mt-1">
        {o.restaurant.name}, {rupees(o.total)}
      </p>
      {live && (
        <>
          <Progress order={o} />
          <p className="mt-2">
            About {o.eta_remaining_minutes} min to {o.delivery_address.line}
          </p>
        </>
      )}
      {details && (
        <details className="mt-2 text-sm">
          <summary className="inline-flex min-h-8 cursor-pointer items-center">Items and times</summary>
          <Lines items={o.items} />
          <ol className={`mt-2 space-y-1 ${soft}`}>
            {o.timeline
              .filter((t) => t.reached)
              .map((t) => (
                <li key={t.status}>
                  {clock(t.at)} {STAGE[t.status]}
                </li>
              ))}
          </ol>
        </details>
      )}
      <div className="mt-2 flex items-center justify-between gap-3">
        <p className={`font-mono text-sm ${soft}`}>{o.order_id}</p>
        {o.can_cancel && (
          <button className="min-h-9 cursor-pointer text-sm font-semibold underline underline-offset-4" onClick={() => void cancel()}>
            Cancel order
          </button>
        )}
      </div>
      {error && (
        <p role="alert" className="mt-2 rounded-lg bg-chilli-soft px-3 py-2 text-sm text-chilli">
          {error}
        </p>
      )}
    </section>
  );
}

const DOING: Record<string, string> = {
  search_restaurants: "Searching restaurants",
  get_menu: "Reading the menu",
  add_to_cart: "Adding to cart",
  update_cart_item: "Updating the cart",
  view_cart: "Checking the cart",
  preview_order: "Preparing the preview",
  place_order: "Placing the order",
  track_order: "Checking the order",
  cancel_order: "Cancelling the order",
  get_my_profile: "Checking your profile",
  get_usuals: "Looking up your usuals",
  get_suggestions: "Checking the time and weather",
};

export function Trace({ steps, live }: { steps: TraceStep[]; live: boolean }) {
  if (!steps.length) return null;
  const current = steps[steps.length - 1]!;
  return (
    <details className="w-full max-w-md text-sm">
      <summary className="inline-flex min-h-8 cursor-pointer items-center gap-2 rounded-lg text-muted">
        {live && <span className="size-2 animate-pulse rounded-full bg-turmeric" />}
        {live ? `${DOING[current.name] ?? label(current.name)}…` : `${steps.length} ${steps.length === 1 ? "step" : "steps"} taken`}
      </summary>
      <ol className="mt-1 space-y-2 border-l-2 border-line pl-3">
        {steps.map((s) => (
          <li key={s.id}>
            <p className="font-semibold">
              {s.name}
              {s.ok === false && <span className="ml-2 font-normal text-chilli">refused</span>}
            </p>
            {Object.keys(s.args).length > 0 && (
              <p className="font-mono text-xs break-words text-muted">
                {Object.entries(s.args)
                  .map(([k, v]) => `${k}: ${JSON.stringify(v)}`)
                  .join(", ")}
              </p>
            )}
            {s.summary && <p className="break-words">{s.summary}</p>}
          </li>
        ))}
      </ol>
    </details>
  );
}
