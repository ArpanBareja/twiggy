import { type FormEvent, useState } from "react";

import { api, type Meta, type User } from "./api";
import { fromUser, ProfileFields, toBody } from "./ProfileFields";

export function Profile(props: { user: User; meta: Meta; onSaved: (u: User) => void }) {
  const [form, setForm] = useState(() => fromUser(props.user));
  const [status, setStatus] = useState<{ ok: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  async function save(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setStatus(null);
    try {
      props.onSaved(await api<User>("/api/me", "PUT", { ...toBody(form), clear_budget: !form.budget }));
      setStatus({ ok: true, text: "Profile saved. Genie will use it from your next message." });
    } catch (err) {
      setStatus({ ok: false, text: (err as Error).message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="flex-1 overflow-y-auto p-6">
      <form className="mx-auto max-w-xl space-y-5" onSubmit={(e) => void save(e)}>
        <h1 className="font-display text-2xl font-bold">Your profile</h1>
        <p className="text-muted">Changing the city empties your cart, since restaurants deliver only within it.</p>
        <ProfileFields
          meta={props.meta}
          form={form}
          onChange={(f) => {
            setForm(f);
            setStatus(null);
          }}
        />
        {status && (
          <p role="status" className={`rounded-xl p-3 ${status.ok ? "bg-leaf-soft" : "bg-chilli-soft text-chilli"}`}>
            {status.text}
          </p>
        )}
        <button className="btn-primary w-full sm:w-auto" disabled={busy}>
          {busy ? "Saving…" : "Save profile"}
        </button>
      </form>
    </main>
  );
}
