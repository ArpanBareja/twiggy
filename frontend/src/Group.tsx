import { type FormEvent, useCallback, useEffect, useMemo, useState } from "react";

import {
  api,
  ApiError,
  type Diet,
  type Dish,
  follow,
  type Group,
  label,
  type Meta,
  type Order,
  type Preview,
  type Restaurant,
  rupees,
  type User,
} from "./api";
import { isFinal, OrderCard, PreviewCard, stageName } from "./cards";
import { AllergyPicker, DietPicker } from "./ProfileFields";
import { CopyButton, Logo, Page } from "./ui";

const tokenKey = (code: string) => `twiggy.group.${code}`;
const headersFor = (token: string | null) => (token ? { "X-Group-Token": token } : undefined);

const Problem = ({ text }: { text: string }) =>
  text ? (
    <p role="alert" className="rounded-xl bg-chilli-soft p-3 text-chilli">
      {text}
    </p>
  ) : null;

/** The menu this person can eat from, with their own quantities. */
function Menu(props: { group: Group; token: string | null; onChange: (g: Group) => void }) {
  const { group, token, onChange } = props;
  const [dishes, setDishes] = useState<Dish[] | null>(null);
  const [find, setFind] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const base = `/api/groups/${group.code}`;

  useEffect(() => {
    api<{ dishes: Dish[] }>(`${base}/menu`, "GET", undefined, headersFor(token)).then(
      (r) => setDishes(r.dishes),
      (e) => setError((e as Error).message),
    );
  }, [base, token]);

  async function set(dish: Dish, quantity: number) {
    setBusy(dish.id);
    setError("");
    try {
      onChange(await api<Group>(`${base}/items/${dish.id}`, "PUT", { quantity }, headersFor(token)));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  }

  const mine = (id: string) => group.items.find((i) => i.member_id === group.me && i.dish_id === id)?.quantity ?? 0;
  const shown = dishes?.filter((d) => d.name.toLowerCase().includes(find.trim().toLowerCase()));
  const step = "size-11 cursor-pointer rounded-lg text-lg font-bold hover:bg-leaf-soft disabled:cursor-not-allowed disabled:opacity-40";
  return (
    <section aria-label="Menu" className="space-y-3">
      <h2 className="font-display text-lg font-bold">Pick your dishes</h2>
      <p className="text-sm text-muted">Only dishes that fit what you eat are listed.</p>
      <Problem text={error} />
      <input
        className="field"
        type="search"
        aria-label="Search the menu"
        placeholder="Search the menu"
        value={find}
        onChange={(e) => setFind(e.target.value)}
      />
      {!dishes && !error && <p className="text-muted">Loading the menu…</p>}
      {shown?.length === 0 && <p className="text-muted">No dish here fits.</p>}
      <ul className="divide-y divide-line">
        {shown?.map((d) => (
          <li key={d.id} className="flex items-center justify-between gap-3 py-2">
            <div className="min-w-0">
              <p>{d.name}</p>
              <p className="text-sm text-muted">
                {rupees(d.price)}, {d.veg_type === "nonveg" ? "non-veg" : d.veg_type}
                {d.spice_level > 0 && `, spice ${d.spice_level}/5`}
                {d.allergens.length > 0 && `, has ${d.allergens.map(label).join(", ")}`}
              </p>
            </div>
            <div className="flex shrink-0 items-center">
              {mine(d.id) > 0 && (
                <>
                  <button className={step} disabled={!!busy} aria-label={`One less ${d.name}`} onClick={() => void set(d, mine(d.id) - 1)}>
                    −
                  </button>
                  <span className="w-6 text-center tabular-nums">{mine(d.id)}</span>
                </>
              )}
              <button
                className={step}
                disabled={!!busy || mine(d.id) >= 20}
                aria-label={`${mine(d.id) ? "One more" : "Add"} ${d.name}`}
                onClick={() => void set(d, mine(d.id) + 1)}
              >
                +
              </button>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Everyone({ group }: { group: Group }) {
  return (
    <section aria-label="Everyone's dishes" className="rounded-2xl border border-line bg-card p-4" aria-live="polite">
      <ul className="space-y-3">
        {group.members.map((m) => {
          const items = group.items.filter((i) => i.member_id === m.id);
          return (
            <li key={m.id}>
              <p className="font-semibold break-words">
                {m.name}
                {m.id === group.me ? " (you)" : m.is_host ? " (host)" : ""}
              </p>
              {items.length === 0 && <p className="text-sm text-muted">Still choosing</p>}
              {items.map((i) => (
                <p key={i.dish_id} className="flex justify-between gap-4 text-sm">
                  <span>
                    {i.name} × {i.quantity}
                  </span>
                  <span className="tabular-nums">{rupees(i.line_total)}</span>
                </p>
              ))}
            </li>
          );
        })}
      </ul>
      <p className="mt-3 flex justify-between border-t border-line pt-2 text-lg font-bold">
        <span>Total</span>
        <span className="tabular-nums">{rupees(group.total)}</span>
      </p>
    </section>
  );
}

/** Keeps a group up to date. The live feed is public and does not say who "me" is, so that part is kept. */
function useLiveGroup(code: string, group: Group | null, setGroup: (fn: (g: Group | null) => Group | null) => void) {
  const loaded = group !== null;
  useEffect(() => {
    if (!loaded) return;
    return follow<Group>(`/api/groups/${code}/events`, (next) => {
      setGroup((old) => ({ ...next, me: old?.me ?? null }));
      return next.status === "CANCELLED" || next.status === "EXPIRED" || (next.order !== null && isFinal(next.order.status));
    });
  }, [code, loaded, setGroup]);
}

// --- the host ------------------------------------------------------------------------------------------

function StartGroup({ onStarted }: { onStarted: (g: Group) => void }) {
  const [find, setFind] = useState("");
  const [found, setFound] = useState<Restaurant[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let current = true;
    const timer = setTimeout(() => {
      const q = find.trim() ? `&query=${encodeURIComponent(find.trim())}` : "";
      api<{ restaurants: Restaurant[] }>(`/api/restaurants?limit=20${q}`).then(
        (r) => current && setFound(r.restaurants),
        (e) => current && setError((e as Error).message),
      );
    }, 250);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [find]);

  async function start(r: Restaurant) {
    setBusy(true);
    setError("");
    try {
      onStarted(await api<Group>("/api/groups", "POST", { restaurant_id: r.id }));
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  return (
    <Page title="Order together">
      <p className="text-muted">
        Choose a restaurant and share the link. Friends add their own dishes without an account, each checked against their own
        diet and allergies. You see everything before you order and pay.
      </p>
      <Problem text={error} />
      <input
        className="field"
        type="search"
        aria-label="Search restaurants"
        placeholder="Restaurant, cuisine or dish"
        value={find}
        onChange={(e) => setFind(e.target.value)}
      />
      {found?.length === 0 && <p className="text-muted">Nothing open matches that.</p>}
      <ul className="divide-y divide-line">
        {found?.map((r) => (
          <li key={r.id} className="flex items-center justify-between gap-3 py-2">
            <div>
              <p className="font-semibold">{r.name}</p>
              <p className="text-sm text-muted">
                {r.cuisine}, rated {r.rating}, from {r.eta_minutes} min
              </p>
            </div>
            <button className="btn-plain shrink-0" disabled={busy} onClick={() => void start(r)}>
              Start here
            </button>
          </li>
        ))}
      </ul>
    </Page>
  );
}

export function HostGroup({ user }: { user: User }) {
  const [group, setGroup] = useState<Group | null>(null);
  const [ready, setReady] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [asked, setAsked] = useState(false); // the first yes to a large order was given
  const [order, setOrder] = useState<Order | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const code = group?.code ?? "";
  const link = `${window.location.origin}/#g/${code}`;

  useEffect(() => {
    api<{ group: Group | null }>("/api/groups/current").then(
      (r) => {
        setGroup(r.group);
        setReady(true);
      },
      (e) => setError((e as Error).message),
    );
  }, []);
  useLiveGroup(code, group, setGroup);

  // A preview shows one exact cart. When anyone changes it, that preview is void on the server too.
  const contents = useMemo(() => JSON.stringify(group?.items.map((i) => [i.member_id, i.dish_id, i.quantity])), [group]);
  useEffect(() => {
    setPreview(null);
    setAsked(false);
  }, [contents]);

  const attempt = useCallback(async (work: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError((e as Error).message);
      setPreview(null);
      setAsked(false);
    } finally {
      setBusy(false);
    }
  }, []);

  const review = () => attempt(async () => setPreview(await api<Preview>(`/api/groups/${code}/preview`, "POST")));
  const place = (p: Preview) =>
    attempt(async () => {
      if (p.flags.high_value && !asked) {
        setAsked(true);
        return;
      }
      setOrder(
        await api<Order>("/api/orders", "POST", {
          confirmation_id: p.confirmation_id,
          acknowledge_high_value: p.flags.high_value,
          acknowledge_over_budget: p.flags.over_budget, // the card shows it
        }),
      );
      setPreview(null);
    });
  const cancel = () =>
    window.confirm("Cancel this group order for everyone?") &&
    void attempt(async () => {
      await api(`/api/groups/${code}`, "DELETE");
      setGroup(null);
    });

  if (!ready) return <Page title="Order together">{error ? <Problem text={error} /> : <p className="text-muted">Loading…</p>}</Page>;
  if (order) {
    return (
      <Page title={`Group order from ${order.restaurant.name}`}>
        <OrderCard order={order} details />
        <button
          className="btn-plain"
          onClick={() => {
            setOrder(null);
            setGroup(null);
          }}
        >
          Start another
        </button>
      </Page>
    );
  }
  if (!group || group.status !== "OPEN") return <StartGroup onStarted={setGroup} />;

  return (
    <Page title={`Group order from ${group.restaurant.name}`}>
      <div className="flex flex-wrap items-center gap-3 rounded-2xl bg-turmeric-soft p-4">
        <p className="min-w-0 flex-1 basis-52 font-mono text-sm break-all">{link}</p>
        <CopyButton text={link} label="Copy link" />
        <a
          className="btn-plain"
          target="_blank"
          rel="noreferrer"
          href={`https://wa.me/?text=${encodeURIComponent(`Add your dish to our order from ${group.restaurant.name}: ${link}`)}`}
        >
          WhatsApp
        </a>
      </div>
      <Everyone group={group} />
      <Problem text={error} />
      {preview ? (
        <div className="space-y-3">
          <PreviewCard preview={preview} />
          {asked && (
            <p role="status" className="font-semibold">
              This order comes to {rupees(preview.total)}. Do you confirm {rupees(preview.total)}?
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <button className="btn-primary" disabled={busy} onClick={() => void place(preview)}>
              Yes, {asked ? "confirm" : "order for"} {rupees(preview.total)}
            </button>
            <button className="btn-plain" onClick={() => setPreview(null)}>
              Not yet
            </button>
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap gap-2">
          <button className="btn-primary" disabled={busy || !group.items.length} onClick={() => void review()}>
            Review the order
          </button>
          <button className="btn-plain" disabled={busy} onClick={cancel}>
            Cancel group order
          </button>
        </div>
      )}
      <Menu key={`${user.diet}${user.allergens.join()}`} group={group} token={null} onChange={setGroup} />
    </Page>
  );
}

// --- a guest, with or without an account ---------------------------------------------------------------

export function GuestGroup({ code, meta, user }: { code: string; meta: Meta; user: User | null }) {
  const [group, setGroup] = useState<Group | null>(null);
  const [token, setToken] = useState(() => localStorage.getItem(tokenKey(code)));
  const [name, setName] = useState(user?.name.split(" ")[0] ?? "");
  const [diet, setDiet] = useState<Diet>(user?.diet ?? "nonveg");
  const [allergens, setAllergens] = useState<string[]>(user?.allergens ?? []);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<Group>(`/api/groups/${code}`, "GET", undefined, headersFor(token)).then(setGroup, (e) => {
      setError(e instanceof ApiError && e.status === 404 ? "This group order does not exist. Check the link." : (e as Error).message);
    });
  }, [code, token]);
  useLiveGroup(code, group, setGroup);

  async function join(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const r = await api<{ token: string; group: Group }>(`/api/groups/${code}/join`, "POST", { name, diet, allergens });
      localStorage.setItem(tokenKey(code), r.token);
      setToken(r.token);
      setGroup(r.group);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex h-dvh flex-col">
      <header className="bg-leaf px-4 py-2 text-white">
        <a href="#" className="inline-block rounded-lg">
          <Logo light />
        </a>
      </header>
      <Page title={group ? `${group.host_name} is ordering from ${group.restaurant.name}` : "Group order"}>
        <Problem text={error} />
        {!group && !error && <p className="text-muted">Loading…</p>}
        {group?.status === "CANCELLED" && <p>{group.host_name} cancelled this group order.</p>}
        {group?.status === "EXPIRED" && <p>This group order has expired. Ask {group.host_name} for a new link.</p>}
        {group?.order && (
          <p role="status" className="rounded-2xl bg-leaf p-4 text-white">
            <span className="block font-display text-lg font-bold">{stageName(group.order.status)}</span>
            {!isFinal(group.order.status) && `About ${group.order.eta_remaining_minutes} min to go`}
          </p>
        )}
        {group?.status === "OPEN" && !group.me && (
          <form className="space-y-5" onSubmit={(e) => void join(e)}>
            <div>
              <label className="label" htmlFor="guest-name">
                Your name
              </label>
              <input
                id="guest-name"
                className="field"
                required
                maxLength={40}
                autoComplete="given-name"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </div>
            <DietPicker meta={meta} value={diet} onChange={setDiet} />
            <AllergyPicker
              meta={meta}
              value={allergens}
              onChange={setAllergens}
              note="Dishes with these are blocked for you. The others in the group do not see this."
            />
            <button className="btn-primary" disabled={busy || !name.trim()}>
              Join the order
            </button>
          </form>
        )}
        {group && <Everyone group={group} />}
        {group?.status === "OPEN" && group.me && (
          <>
            <p className="text-muted">{group.host_name} places the order when everyone is ready.</p>
            <Menu group={group} token={token} onChange={setGroup} />
          </>
        )}
      </Page>
    </div>
  );
}
