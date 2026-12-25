import { useCallback, useEffect, useState } from "react";

import { api, ApiError, type Meta, session, setOnExpired, type User } from "./api";
import { Auth } from "./Auth";
import { Chat } from "./Chat";
import { Connect } from "./Connect";
import { GuestGroup, HostGroup } from "./Group";
import { Orders } from "./Orders";
import { Profile } from "./Profile";
import { Logo } from "./ui";

const PAGES = [
  ["", "Chat"],
  ["orders", "Orders"],
  ["group", "Group"],
  ["connect", "Connect"],
  ["profile", "Profile"],
] as const;

const page = () => window.location.hash.slice(1); // "", a page above, or "g/<code>" for a shared group order

export function App() {
  const [meta, setMeta] = useState<Meta | null>(null);
  const [user, setUser] = useState<User | null>(null);
  const [view, setView] = useState(page);
  const [problem, setProblem] = useState("");
  const [notice, setNotice] = useState("");

  const signOut = useCallback((message = "") => {
    session.clear();
    localStorage.removeItem("twiggy.chat");
    setNotice(message);
    setUser(null);
    window.location.hash = "";
  }, []);

  const load = useCallback(async () => {
    setProblem("");
    try {
      const m = await api<Meta>("/api/meta");
      if (session.get()) {
        try {
          setUser(await api<User>("/api/me"));
        } catch (e) {
          if (!(e instanceof ApiError && e.status === 401)) throw e;
        }
      }
      setMeta(m);
    } catch (e) {
      setProblem((e as Error).message);
    }
  }, []);

  useEffect(() => {
    setOnExpired(() => signOut("Your session ended. Sign in again."));
    void load();
    const onHash = () => setView(page());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [load, signOut]);

  if (!meta) {
    return (
      <main className="grid h-full place-content-center gap-4 p-6 text-center">
        <Logo />
        {problem ? (
          <>
            <p role="alert">{problem}</p>
            <button className="btn-primary" onClick={() => void load()}>
              Try again
            </button>
          </>
        ) : (
          <p className="text-muted">Opening the kitchen…</p>
        )}
      </main>
    );
  }
  if (view.startsWith("g/")) {
    const code = view.slice(2);
    return <GuestGroup key={code} code={code} meta={meta} user={user} />;
  }
  if (!user) return <Auth meta={meta} notice={notice} onSignedIn={setUser} />;

  const current = PAGES.some(([id]) => id === view) ? view : "";
  return (
    <div className="flex h-dvh flex-col">
      <header className="flex flex-wrap items-center justify-between gap-x-3 bg-leaf px-4 py-2 text-white">
        <a href="#" className="rounded-lg">
          <Logo light />
        </a>
        <button
          className="min-h-11 cursor-pointer rounded-lg px-2 text-sm font-semibold whitespace-nowrap hover:bg-white/10 sm:order-last"
          onClick={() => signOut()}
        >
          Sign out
        </button>
        <nav aria-label="Pages" className="-mx-2 flex w-full overflow-x-auto text-sm font-semibold sm:mx-0 sm:ml-auto sm:w-auto">
          {PAGES.map(([id, name]) => (
            <a
              key={id}
              href={`#${id}`}
              aria-current={current === id ? "page" : undefined}
              className="flex min-h-11 flex-1 items-center justify-center rounded-lg px-2 whitespace-nowrap underline-offset-8 hover:bg-white/10 aria-[current=page]:underline aria-[current=page]:decoration-turmeric aria-[current=page]:decoration-2 sm:px-3"
            >
              {name}
            </a>
          ))}
        </nav>
      </header>
      {current === "" && <Chat key={user.id} user={user} />}
      {current === "orders" && <Orders />}
      {current === "group" && <HostGroup user={user} />}
      {current === "connect" && <Connect />}
      {current === "profile" && <Profile user={user} meta={meta} onSaved={setUser} />}
    </div>
  );
}
