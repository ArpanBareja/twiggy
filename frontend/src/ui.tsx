import { type ReactNode, useState } from "react";

export function Logo({ light = false }: { light?: boolean }) {
  return (
    <span className="inline-flex items-center gap-2 font-display text-xl font-bold tracking-tight whitespace-nowrap">
      <svg viewBox="0 0 32 32" className="size-8" aria-hidden="true">
        <rect width="32" height="32" rx="8" className={light ? "fill-white/10" : "fill-leaf"} />
        <path
          d="M16 26V13M16 19c-5 0-7-3-7-7 5 0 7 3 7 7zM16 15c0-5 3-7 7-7 0 5-3 7-7 7z"
          className="fill-none stroke-turmeric"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
      Twiggy Genie
    </span>
  );
}

function inline(text: string): ReactNode[] {
  return text
    .split(/(\*\*[^*]+\*\*)/)
    .map((part, i) => (part.startsWith("**") && part.length > 4 ? <strong key={i}>{part.slice(2, -2)}</strong> : part));
}

/** The small part of Markdown Genie uses: paragraphs, bold and lists. Everything stays plain text nodes. */
export function RichText({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  let list: string[] = [];
  const flush = () => {
    if (list.length) {
      blocks.push(
        <ul key={blocks.length} className="my-1 list-disc space-y-1 pl-5">
          {list.map((l, i) => (
            <li key={i}>{inline(l)}</li>
          ))}
        </ul>,
      );
    }
    list = [];
  };
  for (const line of text.split("\n")) {
    const item = /^\s*(?:[-*•]|\d+[.)])\s+(.*)$/.exec(line);
    if (item) {
      list.push(item[1] ?? "");
      continue;
    }
    flush();
    if (line.trim()) blocks.push(<p key={blocks.length}>{inline(line)}</p>);
  }
  flush();
  return <div className="space-y-2 break-words">{blocks}</div>;
}

export function Page({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="flex-1 overflow-y-auto p-6">
      <div className="mx-auto max-w-xl space-y-5">
        <h1 className="font-display text-2xl font-bold">{title}</h1>
        {children}
      </div>
    </main>
  );
}

export function CopyButton({ text, label = "Copy" }: { text: string; label?: string }) {
  const [done, setDone] = useState<boolean | null>(null);
  return (
    <button
      type="button"
      className="btn-plain shrink-0"
      onClick={() => {
        navigator.clipboard.writeText(text).then(
          () => setDone(true),
          () => setDone(false),
        );
        setTimeout(() => setDone(null), 2000);
      }}
    >
      {done === null ? label : done ? "Copied" : "Select and copy it by hand"}
    </button>
  );
}
