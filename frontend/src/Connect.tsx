import { type FormEvent, useCallback, useEffect, useState } from "react";

import { api, type ApiToken } from "./api";
import { CopyButton, Page } from "./ui";

const url = `${window.location.origin}/mcp`;

function configs(token: string) {
  const auth = `Bearer ${token}`;
  return [
    {
      app: "Claude Desktop",
      file: "claude_desktop_config.json",
      text: JSON.stringify(
        {
          mcpServers: {
            twiggy: {
              command: "npx",
              args: ["-y", "mcp-remote", url, "--header", "Authorization:${AUTH}"],
              env: { AUTH: auth },
            },
          },
        },
        null,
        2,
      ),
    },
    {
      app: "Cursor",
      file: ".cursor/mcp.json",
      text: JSON.stringify({ mcpServers: { twiggy: { url, headers: { Authorization: auth } } } }, null, 2),
    },
    {
      app: "Claude Code",
      file: "in a terminal",
      text: `claude mcp add --transport http twiggy ${url} --header "Authorization: ${auth}"`,
    },
  ];
}

const when = (iso: string | null) =>
  iso ? new Date(iso).toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : "never";

export function Connect() {
  const [tokens, setTokens] = useState<ApiToken[]>([]);
  const [name, setName] = useState("Claude Desktop");
  const [fresh, setFresh] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setTokens((await api<{ tokens: ApiToken[] }>("/api/me/tokens")).tokens.filter((t) => !t.revoked));
  }, []);

  const attempt = useCallback(async (work: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await work();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }, []);

  useEffect(() => void attempt(load), [attempt, load]);

  function create(e: FormEvent) {
    e.preventDefault();
    void attempt(async () => {
      setFresh((await api<{ token: string }>("/api/me/tokens", "POST", { label: name.trim() || "MCP client" })).token);
      await load();
    });
  }

  function revoke(t: ApiToken) {
    if (!window.confirm(`Disconnect "${t.label}"? Apps using this token lose access at once.`)) return;
    void attempt(async () => {
      await api(`/api/me/tokens/${t.id}`, "DELETE");
      await load();
    });
  }

  return (
    <Page title="Connect another assistant">
      <p className="text-muted">
        Claude, Cursor or any MCP client can order for you through Twiggy. Your diet, allergies and the yes before every order
        apply there too.
      </p>
      <form className="flex flex-wrap items-end gap-3" onSubmit={create}>
        <div className="min-w-52 flex-1">
          <label className="label" htmlFor="token-name">
            Which app is it for?
          </label>
          <input id="token-name" className="field" maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
        </div>
        <button className="btn-primary" disabled={busy}>
          Create token
        </button>
      </form>
      {error && (
        <p role="alert" className="rounded-xl bg-chilli-soft p-3 text-chilli">
          {error}
        </p>
      )}
      {fresh && (
        <section aria-label="New token" className="space-y-4 rounded-2xl border-2 border-turmeric bg-card p-4">
          <p className="font-semibold">Copy it now. It is shown only once, and it can order food as you.</p>
          <div className="flex items-center gap-3">
            <code className="min-w-0 flex-1 font-mono text-sm break-all">{fresh}</code>
            <CopyButton text={fresh} />
          </div>
          {configs(fresh).map((c) => (
            <details key={c.app}>
              <summary className="min-h-9 cursor-pointer font-semibold">
                {c.app} <span className="font-normal text-muted">({c.file})</span>
              </summary>
              <pre className="mt-1 mb-2 overflow-x-auto rounded-xl bg-page p-3 font-mono text-xs">{c.text}</pre>
              <CopyButton text={c.text} />
            </details>
          ))}
        </section>
      )}
      <section aria-label="Connected apps">
        <h2 className="font-display text-lg font-bold">Connected apps</h2>
        {tokens.length === 0 && <p className="mt-1 text-muted">None yet.</p>}
        <ul className="mt-1 divide-y divide-line">
          {tokens.map((t) => (
            <li key={t.id} className="flex items-center justify-between gap-3 py-2">
              <div className="min-w-0">
                <p className="font-semibold break-words">{t.label}</p>
                <p className="text-sm text-muted">
                  <span className="font-mono">{t.prefix}…</span> last used {when(t.last_used_at)}
                </p>
              </div>
              <button className="btn-plain shrink-0" disabled={busy} onClick={() => revoke(t)}>
                Disconnect
              </button>
            </li>
          ))}
        </ul>
      </section>
    </Page>
  );
}
