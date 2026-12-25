import { type FormEvent, type KeyboardEvent, useCallback, useEffect, useRef, useState } from "react";

import {
  api,
  ApiError,
  type Awaiting,
  type Cart,
  chat,
  type GenieEvent,
  type Order,
  type Preview,
  rupees,
  type StoredTurn,
  type Suggestions,
  type TraceStep,
  type User,
  type Usuals,
} from "./api";
import { OrderCard, PreviewCard, Trace } from "./cards";
import { CartPanel } from "./CartPanel";
import { RichText } from "./ui";
import { canListen, canSpeak, speak, stopSpeaking, useDictation, type VoiceLang } from "./voice";

interface Turn {
  user: string;
  reply: string;
  trace: TraceStep[];
  preview: Preview | null;
  order: Order | null;
  error: string;
}

const CHAT_KEY = "twiggy.chat";
const SPEAK_KEY = "twiggy.speak";
const LANG_KEY = "twiggy.lang";

interface Idea {
  say: string;
  title: string;
  note: string;
}

/** Your usual, then dishes for this hour and weather. */
function useIdeas(): { now: string; ideas: Idea[] } {
  const [usual, setUsual] = useState<Idea | null>(null);
  const [found, setFound] = useState<Suggestions | null>(null);
  useEffect(() => {
    // Extras: when these fail, the chat simply starts without them.
    api<Usuals>("/api/usuals").then(
      (u) => {
        const d = u.dishes.find((x) => x.can_order_now);
        if (!d) return;
        const count = d.usual_quantity > 1 ? ` × ${d.usual_quantity}` : "";
        setUsual({ say: "My usual, please", title: `${d.name}${count}`, note: `Your usual from ${d.restaurant.name}` });
      },
      () => {},
    );
    api<Suggestions>("/api/suggestions").then(setFound, () => {});
  }, []);
  const picks = (found?.picks ?? []).map((p) => ({
    say: `${p.name} from ${p.restaurant.name}`,
    title: p.name,
    note: `${rupees(p.price)}, ${p.reason}`,
  }));
  const weather = found?.weather ? `, ${found.weather.temperature_c}°C and ${found.weather.condition}` : "";
  return { now: found ? `Good for now (${found.time_of_day}${weather})` : "", ideas: [...(usual ? [usual] : []), ...picks] };
}

function starters(user: User): string[] {
  const main = {
    nonveg: "Chicken biryani for two",
    eggetarian: "Egg fried rice, not too spicy",
    veg: "Paneer something, under ₹350",
    jain: "A light Jain lunch",
  }[user.diet];
  return ["Something spicy under ₹300", main, "A dessert under ₹150", "Kuch halka, 30 min mein chahiye"];
}

export function Chat({ user }: { user: User }) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [cart, setCart] = useState<Cart | null>(null);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [awaiting, setAwaiting] = useState<Awaiting | null>(null);
  const [cartOpen, setCartOpen] = useState(false);
  const [cartError, setCartError] = useState("");
  const conversation = useRef<string | null>(localStorage.getItem(CHAT_KEY));
  const end = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const { now, ideas } = useIdeas();
  const [aloud, setAloud] = useState(canSpeak && localStorage.getItem(SPEAK_KEY) === "1");
  const [lang, setLang] = useState<VoiceLang>(localStorage.getItem(LANG_KEY) === "hi-IN" ? "hi-IN" : "en-IN");
  const speaking = useRef(aloud);
  speaking.current = aloud;
  const voice = useDictation(setDraft, (text) => void say(text));

  useEffect(() => stopSpeaking, []);

  useEffect(() => {
    api<Cart>("/api/cart").then(setCart, () => {});
    if (!conversation.current) return;
    api<{ turns: StoredTurn[] }>(`/api/chat/${conversation.current}`).then(
      (r) => setTurns(r.turns.map((t) => ({ ...t, error: "" }))),
      (e) => {
        if (e instanceof ApiError && e.status === 404) {
          conversation.current = null;
          localStorage.removeItem(CHAT_KEY);
        }
      },
    );
  }, []);

  useEffect(() => {
    if (turns.length) end.current?.scrollIntoView({ block: "end" });
  }, [turns, awaiting, busy]);

  const patch = useCallback((fn: (t: Turn) => Turn) => {
    setTurns((all) => all.map((t, i) => (i === all.length - 1 ? fn(t) : t)));
  }, []);

  const onEvent = useCallback(
    (e: GenieEvent) => {
      switch (e.type) {
        case "start":
          conversation.current = e.conversation_id;
          localStorage.setItem(CHAT_KEY, e.conversation_id);
          break;
        case "token":
          patch((t) => ({ ...t, reply: t.reply + e.text }));
          break;
        case "tool_call":
          patch((t) => ({ ...t, trace: [...t.trace, { id: e.id, name: e.name, args: e.args }] }));
          break;
        case "tool_result":
          patch((t) => ({
            ...t,
            trace: t.trace.map((s) => (s.id === e.id ? { ...s, ok: e.ok, summary: e.summary } : s)),
          }));
          break;
        case "cart":
          setCart(e.cart);
          break;
        case "preview":
          patch((t) => ({ ...t, preview: e.preview }));
          break;
        case "order":
          patch((t) => ({ ...t, order: e.order }));
          break;
        case "error":
          patch((t) => ({ ...t, error: e.message }));
          break;
        case "done":
          // The preview is dropped if the cart changed again later in the same turn.
          patch((t) => ({ ...t, reply: t.error ? t.reply : e.reply, preview: e.preview }));
          setAwaiting(e.awaiting_confirmation);
          if (speaking.current) speak(e.reply);
          break;
      }
    },
    [patch],
  );

  async function say(text: string) {
    const message = text.trim();
    if (!message || busy) return;
    stopSpeaking();
    setBusy(true);
    setDraft("");
    setAwaiting(null);
    setTurns((all) => [...all, { user: message, reply: "", trace: [], preview: null, order: null, error: "" }]);
    try {
      await chat(message, conversation.current, onEvent);
    } catch (e) {
      patch((t) => ({ ...t, error: (e as Error).message }));
    } finally {
      setBusy(false);
      input.current?.focus();
    }
  }

  async function setQuantity(dishId: string, quantity: number) {
    setCartError("");
    setAwaiting(null); // the preview no longer matches the cart
    try {
      setCart(await api<Cart>(`/api/cart/items/${dishId}`, "PATCH", { quantity }));
    } catch (e) {
      setCartError((e as Error).message);
    }
  }

  function newChat() {
    conversation.current = null;
    localStorage.removeItem(CHAT_KEY);
    setTurns([]);
    setAwaiting(null);
    input.current?.focus();
  }

  const panel = (
    <>
      <CartPanel cart={cart} busy={busy} onQuantity={(id, q) => void setQuantity(id, q)} />
      {cartError && (
        <p role="alert" className="mt-2 text-sm text-chilli">
          {cartError}
        </p>
      )}
    </>
  );

  return (
    <div className="flex min-h-0 flex-1">
      <main className="flex min-w-0 flex-1 flex-col">
        <div className="flex-1 overflow-y-auto px-4 py-6">
          <div className="mx-auto max-w-2xl space-y-6" aria-live="polite" aria-busy={busy}>
            {turns.length === 0 && (
              <div className="pt-[8vh]">
                <h1 className="font-display text-3xl font-bold text-balance sm:text-4xl">
                  {user.name ? `${user.name.split(" ")[0]}, what` : "What"} are you hungry for?
                </h1>
                <p className="mt-2 text-muted">Name a dish, a mood, a budget or a time. English or Hinglish.</p>
                <div className="mt-6 flex flex-wrap gap-2">
                  {starters(user).map((i) => (
                    <button key={i} className="btn-plain font-medium" onClick={() => void say(i)}>
                      {i}
                    </button>
                  ))}
                </div>
                {ideas.length > 0 && (
                  <section aria-label="Suggestions" className="mt-8">
                    <h2 className="font-semibold">{now || "For you"}</h2>
                    <ul className="mt-2 grid gap-2 sm:grid-cols-2">
                      {ideas.map((i) => (
                        <li key={i.say}>
                          <button
                            className="h-full w-full cursor-pointer rounded-xl border border-line bg-card p-3 text-left hover:bg-leaf-soft"
                            onClick={() => void say(i.say)}
                          >
                            <span className="block font-semibold">{i.title}</span>
                            <span className="block text-sm text-muted">{i.note}</span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  </section>
                )}
              </div>
            )}
            {turns.map((t, i) => {
              const live = busy && i === turns.length - 1;
              return (
                <div key={i} className="space-y-3">
                  <p className="ml-auto w-fit max-w-[85%] rounded-2xl rounded-br-md bg-leaf px-4 py-2 break-words whitespace-pre-wrap text-white">
                    {t.user}
                  </p>
                  <Trace steps={t.trace} live={live} />
                  {t.preview && <PreviewCard preview={t.preview} />}
                  {t.order && <OrderCard order={t.order} />}
                  {t.reply ? (
                    <RichText text={t.reply} />
                  ) : (
                    live && !t.trace.length && <p className="animate-pulse text-muted">Genie is thinking…</p>
                  )}
                  {t.error && !t.reply.includes(t.error) && (
                    <p role="alert" className="rounded-xl bg-chilli-soft p-3 text-chilli">
                      {t.error}
                    </p>
                  )}
                </div>
              );
            })}
            {awaiting && !busy && (
              <div className="flex flex-wrap gap-2">
                <button className="btn-primary" onClick={() => void say("Yes, place the order")}>
                  Yes, {awaiting.second_time ? "confirm" : "order for"} {rupees(awaiting.total)}
                </button>
                <button className="btn-plain" onClick={() => void say("No")}>
                  Not yet
                </button>
              </div>
            )}
            <div ref={end} />
          </div>
        </div>

        <form
          className="border-t border-line bg-card px-4 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]"
          onSubmit={(e: FormEvent) => {
            e.preventDefault();
            void say(draft);
          }}
        >
          <div className="mx-auto max-w-2xl">
            <div className="mb-2 flex justify-between text-sm font-semibold">
              <button
                type="button"
                className="min-h-9 cursor-pointer rounded-lg px-1 text-leaf underline underline-offset-4 disabled:opacity-40"
                disabled={busy || !turns.length}
                onClick={newChat}
              >
                New chat
              </button>
              <button
                type="button"
                className="min-h-9 cursor-pointer rounded-lg px-1 text-leaf underline underline-offset-4 lg:hidden"
                aria-expanded={cartOpen}
                onClick={() => setCartOpen(!cartOpen)}
              >
                {cartOpen ? "Hide cart" : `Cart: ${cart?.item_count ?? 0}, ${rupees(cart?.total ?? 0)}`}
              </button>
              {canSpeak && (
                <label className="flex min-h-9 cursor-pointer items-center gap-2">
                  <input
                    type="checkbox"
                    className="size-4 accent-leaf"
                    checked={aloud}
                    onChange={(e) => {
                      setAloud(e.target.checked);
                      localStorage.setItem(SPEAK_KEY, e.target.checked ? "1" : "0");
                      if (!e.target.checked) stopSpeaking();
                    }}
                  />
                  Read aloud
                </label>
              )}
            </div>
            {voice.problem && (
              <p role="alert" className="mb-2 text-sm text-chilli">
                {voice.problem}
              </p>
            )}
            {cartOpen && <div className="mb-3 max-h-[45vh] overflow-y-auto border-b border-line pb-3 lg:hidden">{panel}</div>}
            <div className="flex items-end gap-2">
              <label htmlFor="message" className="sr-only">
                Message Genie
              </label>
              <textarea
                id="message"
                ref={input}
                className="field max-h-40 resize-none [field-sizing:content]"
                rows={1}
                maxLength={2000}
                placeholder={voice.listening ? "Listening…" : "Ask Genie"}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e: KeyboardEvent) => {
                  if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                    e.preventDefault();
                    void say(draft);
                  }
                }}
              />
              {canListen && (
                <div className="flex shrink-0 overflow-hidden rounded-xl border border-line">
                  <button
                    type="button"
                    className="min-h-11 cursor-pointer px-2 text-sm font-semibold hover:bg-leaf-soft"
                    aria-label={`Voice language: ${lang === "hi-IN" ? "Hindi" : "English"}. Switch`}
                    disabled={voice.listening}
                    onClick={() => {
                      const next = lang === "hi-IN" ? "en-IN" : "hi-IN";
                      setLang(next);
                      localStorage.setItem(LANG_KEY, next);
                    }}
                  >
                    {lang === "hi-IN" ? "हि" : "EN"}
                  </button>
                  <button
                    type="button"
                    className={`grid min-h-11 w-11 cursor-pointer place-content-center border-l border-line disabled:opacity-40 ${voice.listening ? "bg-chilli text-white" : "hover:bg-leaf-soft"}`}
                    aria-label={voice.listening ? "Stop listening" : "Speak your order"}
                    aria-pressed={voice.listening}
                    disabled={busy}
                    onClick={() => (voice.listening ? voice.stop() : voice.start(lang))}
                  >
                    <svg viewBox="0 0 24 24" className="size-5 fill-none stroke-current" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                      <rect x="9" y="3" width="6" height="11" rx="3" />
                      <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
                    </svg>
                  </button>
                </div>
              )}
              <button className="btn-primary" disabled={busy || !draft.trim()}>
                Send
              </button>
            </div>
          </div>
        </form>
      </main>
      <aside className="hidden w-80 shrink-0 overflow-y-auto border-l border-line bg-card p-5 lg:block">{panel}</aside>
    </div>
  );
}
