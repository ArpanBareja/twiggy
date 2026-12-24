import { label, type Line, type Order, type Preview, rupees, type TraceStep } from "./api";

function Lines({ items }: { items: Line[] }) {
  return (
    <ul className="divide-y divide-dashed divide-line">
      {items.map((i) => (
        <li key={i.dish_id} className="flex justify-between gap-4 py-2">
          <span>
            {i.name} <span className="text-muted">× {i.quantity}</span>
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
        <p className="mt-2 rounded-lg bg-turmeric-soft px-3 py-2 text-sm">Large order: Genie will ask you to confirm twice.</p>
      )}
      <p className="mt-2 text-sm text-muted">Not ordered yet.</p>
    </section>
  );
}

export function OrderCard({ order: o }: { order: Order }) {
  const cancelled = o.status === "CANCELLED";
  return (
    <section
      aria-label={cancelled ? "Order cancelled" : "Order placed"}
      className={`w-full max-w-md rounded-2xl p-4 ${cancelled ? "border border-line bg-card" : "bg-leaf text-white"}`}
    >
      <h3 className="font-display text-lg font-bold">{cancelled ? "Order cancelled" : "Order placed"}</h3>
      <p className="mt-1">
        {o.restaurant.name}, {rupees(o.total)}
      </p>
      {!cancelled && (
        <p className="mt-1">
          Arriving in about {o.eta_remaining_minutes} min at {o.delivery_address.line}
        </p>
      )}
      <p className={`mt-2 font-mono text-sm ${cancelled ? "text-muted" : "text-white/80"}`}>{o.order_id}</p>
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
