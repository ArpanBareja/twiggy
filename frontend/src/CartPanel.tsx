import { type Cart, rupees } from "./api";

export function CartPanel(props: { cart: Cart | null; busy: boolean; onQuantity: (dishId: string, qty: number) => void }) {
  const { cart, busy } = props;
  if (!cart?.items.length) {
    return (
      <div>
        <h2 className="font-display text-lg font-bold">Your cart</h2>
        <p className="mt-2 text-muted">Empty for now. Dishes Genie picks will show up here.</p>
      </div>
    );
  }
  const step = "size-11 cursor-pointer rounded-lg text-lg font-bold hover:bg-leaf-soft disabled:cursor-not-allowed disabled:opacity-40";
  return (
    <div>
      <h2 className="font-display text-lg font-bold">Your cart</h2>
      <p className="text-muted">{cart.restaurant?.name}</p>
      <ul className="mt-3 divide-y divide-dashed divide-line border-y border-line">
        {cart.items.map((i) => (
          <li key={i.dish_id} className="py-2">
            <div className="flex justify-between gap-3">
              <span>{i.name}</span>
              <span className="tabular-nums">{rupees(i.line_total)}</span>
            </div>
            <div className="-ml-3 flex items-center">
              <button
                className={step}
                disabled={busy}
                aria-label={i.quantity === 1 ? `Remove ${i.name}` : `One less ${i.name}`}
                onClick={() => props.onQuantity(i.dish_id, i.quantity - 1)}
              >
                −
              </button>
              <span className="w-6 text-center tabular-nums">{i.quantity}</span>
              <button
                className={step}
                disabled={busy || i.quantity >= 20}
                aria-label={`One more ${i.name}`}
                onClick={() => props.onQuantity(i.dish_id, i.quantity + 1)}
              >
                +
              </button>
            </div>
          </li>
        ))}
      </ul>
      <p className="mt-3 flex justify-between text-lg font-bold">
        <span>Total</span>
        <span className="tabular-nums">{rupees(cart.total)}</span>
      </p>
      <p className="text-sm text-muted">About {cart.eta_minutes} min, delivery included</p>
      {cart.budget.over_budget && cart.budget.limit !== null && (
        <p className="mt-2 rounded-lg bg-chilli-soft px-3 py-2 text-sm text-chilli">
          {rupees(cart.total - cart.budget.limit)} over your {rupees(cart.budget.limit)} budget
        </p>
      )}
    </div>
  );
}
