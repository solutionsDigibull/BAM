"use client";

import { useEffect, useReducer, useState } from "react";

import panel from "./assets/bull-panel.png";
import { Arrow, PauseIcon, PlayIcon } from "./icons";
import { LOGIN_MESSAGES } from "./login-messages";
import { useReducedMotion } from "./use-reduced-motion";

export const ROTATE_MS = 6000;

type Slide = {
  /** The message on show. */
  i: number;
  /** The message leaving, while its fade-out plays. */
  prev: number | null;
  /** Whether the user, not the timer, moved last (it makes the quote a polite live region). */
  manual: boolean;
  /** Bumped by a user move so the timer starts over. */
  restart: number;
};

type Move = { type: "go"; to: number; byUser: boolean } | { type: "leftOut" };

const N = LOGIN_MESSAGES.length;

function slide(s: Slide, a: Move): Slide {
  if (a.type === "leftOut") return { ...s, prev: null };
  const next = ((a.to % N) + N) % N;
  if (next === s.i) return s;
  return {
    i: next,
    prev: s.i,
    manual: a.byUser,
    restart: a.byUser ? s.restart + 1 : s.restart,
  };
}

/**
 * The rotating messages on the login panel. WCAG 2.2.2 (#1119, BUG-02): a Pause/Play button stops the rotation
 * until the user plays it again; the pointer over the panel or focus inside it holds it; with reduced motion it
 * does not rotate on its own (the user can still step through, or press Play). A hidden tab holds it too.
 */
export function Showcase({ label }: { label: string }) {
  const [{ i, prev, manual, restart }, move] = useReducer(slide, {
    i: 0,
    prev: null,
    manual: false,
    restart: 0,
  });
  const [held, setHeld] = useState(false);
  const [hidden, setHidden] = useState(false);
  // The user's own choice (Pause or Play); until there is one, reduced motion decides.
  const [choice, setChoice] = useState<"paused" | "playing" | null>(null);
  const reduced = useReducedMotion();
  const paused = choice === null ? reduced : choice === "paused";

  useEffect(() => {
    const sync = () => setHidden(document.hidden);
    sync();
    document.addEventListener("visibilitychange", sync);
    return () => document.removeEventListener("visibilitychange", sync);
  }, []);

  useEffect(() => {
    if (paused || held || hidden || N < 2) return;
    const t = setInterval(() => move({ type: "go", to: i + 1, byUser: false }), ROTATE_MS);
    return () => clearInterval(t);
  }, [paused, held, hidden, i, restart]);

  const m = LOGIN_MESSAGES[i]!;
  const old = prev !== null ? LOGIN_MESSAGES[prev] : null;
  return (
    <aside
      className="login-panel"
      aria-label={label}
      onMouseEnter={() => setHeld(true)}
      onMouseLeave={() => setHeld(false)}
      onFocus={() => setHeld(true)}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setHeld(false);
      }}
    >
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={panel.src} alt="" className="login-panel-art" width={580} height={440} />
      <div className="login-panel-body">
        <ul className="login-chips" aria-label="Product areas">
          <li>Four stages</li>
          <li>FDE Workbench</li>
          <li>Sandbox</li>
        </ul>
        <div className="login-rotator">
          <div className="login-quote" aria-live={manual ? "polite" : "off"}>
            {old && (
              <div
                key={`o${prev}`}
                className="login-quote-text out"
                aria-hidden
                onAnimationEnd={() => move({ type: "leftOut" })}
              >
                <p className="login-quote-head">{old.headline}</p>
                <p className="login-quote-flow">{old.flow}</p>
              </div>
            )}
            <div key={i} className="login-quote-text in">
              <p className="login-quote-head">{m.headline}</p>
              <p className="login-quote-flow">{m.flow}</p>
            </div>
          </div>
          <div className="login-controls">
            <div className="login-dots">
              {LOGIN_MESSAGES.map((_, k) => (
                <button
                  key={k}
                  type="button"
                  className="login-dot"
                  aria-label={`Show message ${k + 1} of ${N}`}
                  aria-current={k === i ? "true" : undefined}
                  onClick={() => move({ type: "go", to: k, byUser: true })}
                />
              ))}
            </div>
            <div className="login-arrows">
              <button
                type="button"
                className="login-arrow"
                aria-label={paused ? "Play messages" : "Pause messages"}
                onClick={() => setChoice(paused ? "playing" : "paused")}
              >
                {paused ? <PlayIcon /> : <PauseIcon />}
              </button>
              <button
                type="button"
                className="login-arrow"
                aria-label="Previous message"
                onClick={() => move({ type: "go", to: i - 1, byUser: true })}
              >
                <Arrow dir="left" />
              </button>
              <button
                type="button"
                className="login-arrow"
                aria-label="Next message"
                onClick={() => move({ type: "go", to: i + 1, byUser: true })}
              >
                <Arrow dir="right" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </aside>
  );
}
