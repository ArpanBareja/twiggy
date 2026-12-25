/** Voice input and output with the browser's own speech engine. No audio goes through Twiggy. */

import { useCallback, useEffect, useRef, useState } from "react";

interface Recognition extends EventTarget {
  lang: string;
  interimResults: boolean;
  start(): void;
  stop(): void;
  abort(): void;
  onresult: ((e: { results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
}

const w = window as unknown as Record<string, (new () => Recognition) | undefined>;
const Engine = w.SpeechRecognition ?? w.webkitSpeechRecognition;

export type VoiceLang = "en-IN" | "hi-IN";
export const canListen = Engine !== undefined;
export const canSpeak = "speechSynthesis" in window;

const PROBLEM: Record<string, string> = {
  "not-allowed": "Allow the microphone for this site to talk to Genie.",
  "audio-capture": "No microphone was found.",
  "no-speech": "I did not hear anything. Tap the mic and try again.",
  network: "Speech recognition needs an internet connection.",
};

/** Dictation: `onText` gets the words so far, `onDone` the finished sentence. */
export function useDictation(onText: (text: string) => void, onDone: (text: string) => void) {
  const [listening, setListening] = useState(false);
  const [problem, setProblem] = useState("");
  const active = useRef<Recognition | null>(null);

  useEffect(() => () => active.current?.abort(), []);

  const start = useCallback(
    (lang: VoiceLang) => {
      if (!Engine || active.current) return;
      stopSpeaking(); // or it would hear Genie
      const r = new Engine();
      let text = "";
      let failed = false;
      r.lang = lang;
      r.interimResults = true;
      r.onresult = (e) => {
        text = Array.from(e.results, (x) => x[0]?.transcript ?? "").join("");
        onText(text);
      };
      r.onerror = (e) => {
        failed = true;
        if (e.error !== "aborted") setProblem(PROBLEM[e.error] ?? "Voice input stopped. Try again or type instead.");
      };
      r.onend = () => {
        active.current = null;
        setListening(false);
        if (!failed && text.trim()) onDone(text.trim());
      };
      setProblem("");
      active.current = r;
      setListening(true);
      r.start();
    },
    [onText, onDone],
  );
  const stop = useCallback(() => active.current?.stop(), []);
  return { listening, problem, start, stop };
}

const DEVANAGARI = /[\u0900-\u097f]/;

export function speak(text: string) {
  if (!canSpeak) return;
  stopSpeaking();
  const plain = text
    .replace(/\*\*/g, "")
    .replace(/₹\s?([\d,]+)/g, "$1 rupees")
    .replace(/^\s*(?:[-*•]|\d+[.)])\s+/gm, "");
  const u = new SpeechSynthesisUtterance(plain);
  u.lang = DEVANAGARI.test(plain) ? "hi-IN" : "en-IN";
  const voices = speechSynthesis.getVoices();
  u.voice = voices.find((v) => v.lang.replace("_", "-") === u.lang) ?? null;
  speechSynthesis.speak(u);
}

export function stopSpeaking() {
  if (canSpeak) speechSynthesis.cancel();
}
