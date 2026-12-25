import { useEffect, useState } from "react";

import { api, type Order } from "./api";
import { OrderCard } from "./cards";
import { Page } from "./ui";

const day = (iso: string) => new Date(iso).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" });

export function Orders() {
  const [orders, setOrders] = useState<Order[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api<{ orders: Order[] }>("/api/orders").then(
      (r) => setOrders(r.orders),
      (e) => setError((e as Error).message),
    );
  }, []);

  return (
    <Page title="Your orders">
      {error && (
        <p role="alert" className="rounded-xl bg-chilli-soft p-3 text-chilli">
          {error}
        </p>
      )}
      {!orders && !error && <p className="text-muted">Loading…</p>}
      {orders?.length === 0 && (
        <p className="text-muted">
          No orders yet.{" "}
          <a href="#" className="font-semibold text-leaf underline underline-offset-4">
            Ask Genie for something
          </a>
        </p>
      )}
      <ul className="space-y-5">
        {orders?.map((o) => (
          <li key={o.order_id}>
            <p className="mb-1 text-sm font-semibold text-muted">{day(o.placed_at)}</p>
            <OrderCard order={o} details />
          </li>
        ))}
      </ul>
    </Page>
  );
}
