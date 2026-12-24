import { useCallback, useEffect, useState } from "react";

import { api, ApiError, type Meta, session, setOnExpired, type User } from "./api";
import { Auth } from "./Auth";
import { Chat } from "./Chat";
import { Profile } from "./Profile";
import { Logo } from "./ui";

const page = () => (window.location.hash === "#profile" ? "profile" : "chat");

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
  if (!user) return <Auth meta={meta} notice={notice} onSignedIn={setUser} />;

  return (
    <div className="flex h-dvh flex-col">
      <header className="flex items-center justify-between gap-3 bg-leaf px-4 py-2 text-white">
        <a href="#" className="rounded-lg">
          <Logo light />
        </a>
        <nav className="flex items-center gap-1 text-sm font-semibold">
          <a
            href={view === "profile" ? "#" : "#profile"}
            className="flex min-h-11 items-center rounded-lg px-3 whitespace-nowrap hover:bg-white/10"
          >
            {view === "profile" ? (
              "Back to chat"
            ) : (
              <>
                Profile
                <span className="ml-1 hidden font-normal sm:inline">
                  ({user.locality}, {user.city})
                </span>
              </>
            )}
          </a>
          <button className="min-h-11 cursor-pointer rounded-lg px-3 whitespace-nowrap hover:bg-white/10" onClick={() => signOut()}>
            Sign out
          </button>
        </nav>
      </header>
      {view === "profile" ? (
        <Profile user={user} meta={meta} onSaved={setUser} />
      ) : (
        <Chat key={user.id} user={user} />
      )}
    </div>
  );
}
