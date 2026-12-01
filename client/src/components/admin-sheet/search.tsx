"use client";

// The wireframe's toolbar search (BuLLM Admin SearchCommand.tsx, without cmdk): recent searches, suggested values,
// browse by field, and up to 8 matching rows. Picking one filters the table; the grid stays visible behind it.

import { IconSearch } from "@tabler/icons-react";
import { useEffect, useMemo, useRef, useState } from "react";

/** A row as the search sees it: its id and one display string per column. */
export type SheetRow = { id: string; values: string[] };

const HISTORY_KEY = "sbam-admin-search-history-v1";

export const searchWords = (query: string) =>
  query.trim().toLowerCase().split(/\s+/).filter(Boolean);

/** Every word must appear in some column (case-insensitive), the wireframe's plain match. */
export const rowMatches = (row: SheetRow, words: string[]) =>
  words.every((w) => row.values.some((v) => v.toLowerCase().includes(w)));

export function readHistory(section: string): string[] {
  try {
    const all = JSON.parse(window.localStorage.getItem(HISTORY_KEY) || "{}") as Record<
      string,
      string[]
    >;
    return Array.isArray(all[section]) ? all[section] : [];
  } catch {
    return [];
  }
}

export function pushHistory(section: string, term: string): void {
  try {
    const all = JSON.parse(window.localStorage.getItem(HISTORY_KEY) || "{}") as Record<
      string,
      string[]
    >;
    all[section] = [term, ...(all[section] ?? []).filter((v) => v !== term)].slice(0, 12);
    window.localStorage.setItem(HISTORY_KEY, JSON.stringify(all));
  } catch {
    // storage unavailable: no history this session
  }
}

type Category = { index: number; label: string; values: string[] };

/** Up to 4 columns with 2-12 distinct values, most frequent first (the first column, the id, excluded). */
export function categories(rows: SheetRow[], headers: string[]): Category[] {
  const out: Category[] = [];
  for (let i = 1; i < headers.length; i++) {
    const seen = new Map<string, number>();
    for (const r of rows) {
      const v = (r.values[i] ?? "").trim();
      if (v) seen.set(v, (seen.get(v) ?? 0) + 1);
    }
    if (seen.size >= 2 && seen.size <= 12)
      out.push({
        index: i,
        label: headers[i]!,
        values: [...seen].sort((a, b) => b[1] - a[1]).map(([v]) => v),
      });
  }
  return out.slice(0, 4);
}

type Props = {
  section: string;
  headers: string[];
  rows: SheetRow[];
  query: string;
  onQuery: (q: string) => void;
};

export function SheetSearch({ section, headers, rows, query, onQuery }: Props) {
  const [open, setOpen] = useState(false);
  const [field, setField] = useState<number | null>(null);
  const wrap = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const onDoc = (e: MouseEvent) => {
      if (wrap.current && !wrap.current.contains(e.target as Node)) {
        setOpen(false);
        setField(null);
      }
    };
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, []);
  // Remember a search the user settled on (no typing for 0.8 s).
  useEffect(() => {
    const term = query.trim();
    if (!term) return;
    const t = setTimeout(() => pushHistory(section, term), 800);
    return () => clearTimeout(t);
  }, [query, section]);

  const cats = useMemo(() => categories(rows, headers), [rows, headers]);
  const suggestions = useMemo(() => {
    const vals: string[] = [];
    for (const c of cats)
      for (const v of c.values) {
        if (!vals.includes(v)) vals.push(v);
        if (vals.length >= 4) return vals;
      }
    for (const r of rows) {
      const v = (r.values[1] ?? r.values[0] ?? "").trim();
      if (v && v.length <= 60 && !vals.includes(v)) vals.push(v);
      if (vals.length >= 4) break;
    }
    return vals;
  }, [cats, rows]);
  const history = open ? readHistory(section) : [];
  const words = searchWords(query);
  const matches = words.length ? rows.filter((r) => rowMatches(r, words)).slice(0, 8) : [];
  const pick = (value: string) => {
    onQuery(value);
    setOpen(false);
    setField(null);
  };

  return (
    <div className="search-cmd" ref={wrap}>
      <div className="search-input-row">
        <span className="search-icon" aria-hidden="true">
          <IconSearch size={15} />
        </span>
        <input
          type="text"
          value={query}
          placeholder={`Search ${section}...`}
          aria-label={`Search ${section}`}
          onChange={(e) => {
            onQuery(e.target.value);
            setOpen(true);
          }}
          onFocus={() => setOpen(true)}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              setOpen(false);
              setField(null);
            }
          }}
        />
        {query && (
          <button
            type="button"
            className="search-clear"
            aria-label="Clear search"
            onClick={() => onQuery("")}
          >
            ×
          </button>
        )}
      </div>
      {open && (
        <div className="search-panel" role="listbox" aria-label={`${section} search`}>
          {words.length === 0 ? (
            <>
              {history.length > 0 && (
                <div>
                  <span className="search-heading">Recent searches</span>
                  {history.slice(0, 4).map((h) => (
                    <button
                      type="button"
                      className="search-item"
                      key={`h-${h}`}
                      onClick={() => pick(h)}
                    >
                      <span className="search-item-title">{h}</span>
                    </button>
                  ))}
                </div>
              )}
              {suggestions.length > 0 && (
                <div>
                  <span className="search-heading">Suggested searches</span>
                  <div className="search-chips">
                    {suggestions.map((s) => (
                      <button
                        type="button"
                        key={s}
                        className="search-chip"
                        title={s}
                        onClick={() => pick(s)}
                      >
                        {s}
                      </button>
                    ))}
                  </div>
                </div>
              )}
              {cats.length > 0 && (
                <div>
                  <span className="search-heading">Browse by field</span>
                  {field === null
                    ? cats.map((c) => (
                        <button
                          type="button"
                          className="search-item"
                          key={c.label}
                          onClick={() => setField(c.index)}
                        >
                          <span className="search-item-title">{c.label}</span>
                          <small aria-hidden>→</small>
                        </button>
                      ))
                    : cats
                        .filter((c) => c.index === field)
                        .flatMap((c) =>
                          c.values.slice(0, 8).map((v) => (
                            <button
                              type="button"
                              className="search-item"
                              key={v}
                              onClick={() => pick(v)}
                            >
                              <span className="search-item-title">{v}</span>
                              <small>{c.label}</small>
                            </button>
                          )),
                        )}
                </div>
              )}
              {!history.length && !suggestions.length && !cats.length && (
                <div className="search-empty">Type to search {section}</div>
              )}
            </>
          ) : matches.length > 0 ? (
            <div>
              <span className="search-heading">
                {section} · {matches.length} match{matches.length === 1 ? "" : "es"}
              </span>
              {matches.map((r) => {
                const title = (r.values[1] || r.values[0] || r.id).trim();
                const meta = [r.values[0], ...r.values.slice(2, 4)]
                  .filter((v) => v && v.trim())
                  .join(" · ");
                return (
                  <button
                    type="button"
                    className="search-item"
                    key={r.id}
                    onClick={() => pick(title)}
                  >
                    <span className="search-avatar" aria-hidden>
                      {(title[0] || "?").toUpperCase()}
                    </span>
                    <span className="search-item-main">
                      <span className="search-item-title">{title}</span>
                      <small>{meta}</small>
                    </span>
                  </button>
                );
              })}
              <div className="search-note">Click a result to show its table row</div>
            </div>
          ) : (
            <div className="search-empty">
              No matching rows - try different words, or clear the search to see everything.
            </div>
          )}
          <div className="search-footer">Click to select · Esc Close</div>
        </div>
      )}
    </div>
  );
}
