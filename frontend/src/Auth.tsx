import { type FormEvent, useState } from "react";

import { api, type Meta, session, type User } from "./api";
import { emptyProfile, ProfileFields, toBody } from "./ProfileFields";
import { Logo } from "./ui";

export function Auth(props: { meta: Meta; notice: string; onSignedIn: (u: User) => void }) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [form, setForm] = useState(() => emptyProfile(props.meta));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const signup = mode === "signup";

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const body = signup ? { email, password, ...toBody(form) } : { email, password };
      const res = await api<{ access_token: string; user: User }>(`/api/auth/${mode}`, "POST", body);
      session.set(res.access_token);
      props.onSignedIn(res.user);
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  }

  return (
    <div className="min-h-full lg:grid lg:grid-cols-[5fr_6fr]">
      <section className="flex flex-col justify-between gap-8 bg-leaf p-6 text-white sm:p-10">
        <Logo light />
        <div className="max-w-md">
          <h1 className="font-display text-4xl leading-tight font-bold text-balance sm:text-5xl">
            Say what you feel like eating.
          </h1>
          <p className="mt-4 text-lg text-white/85">
            Genie finds it nearby, keeps your allergens off the plate and orders only after you say yes.
          </p>
        </div>
        <p className="hidden max-w-sm rounded-2xl rounded-bl-md bg-turmeric p-4 text-lg font-semibold text-ink lg:block">
          “Something spicy and veg under ₹300, no peanuts”
        </p>
      </section>

      <main className="flex justify-center p-6 sm:p-10">
        <form className="w-full max-w-lg space-y-5 self-center" onSubmit={(e) => void submit(e)}>
          <h2 className="font-display text-2xl font-bold">{signup ? "Create your account" : "Sign in"}</h2>
          {props.notice && !error && <p className="rounded-xl bg-turmeric-soft p-3">{props.notice}</p>}
          <div>
            <label className="label" htmlFor="email">
              Email
            </label>
            <input
              id="email"
              className="field"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>
          <div>
            <label className="label" htmlFor="password">
              Password{signup && " (at least 8 characters)"}
            </label>
            <input
              id="password"
              className="field"
              type="password"
              autoComplete={signup ? "new-password" : "current-password"}
              required
              minLength={signup ? 8 : undefined}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          {signup && <ProfileFields meta={props.meta} form={form} onChange={setForm} />}
          {error && (
            <p role="alert" className="rounded-xl bg-chilli-soft p-3 text-chilli">
              {error}
            </p>
          )}
          <button className="btn-primary w-full" disabled={busy}>
            {busy ? "One moment…" : signup ? "Create account" : "Sign in"}
          </button>
          <button
            type="button"
            className="btn w-full text-leaf underline underline-offset-4"
            onClick={() => {
              setMode(signup ? "login" : "signup");
              setError("");
            }}
          >
            {signup ? "I already have an account" : "New here? Create an account"}
          </button>
        </form>
      </main>
    </div>
  );
}
