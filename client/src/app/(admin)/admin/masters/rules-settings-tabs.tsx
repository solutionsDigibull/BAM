"use client";

// Rules › RBAC, Guardrails and Costing (#1354), built to the BuLLM Masters RulesExtra.tsx. Every change saves the
// whole tenant document to BAM (PUT with If-Match), one save at a time, so the ETag of the last save is the next
// one's If-Match. A failed save shows the server's reason and reloads what is stored.

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { App } from "antd";
import { useRef, useState } from "react";

import { ApiErrorState, LoadingState } from "@/components/ui-kit";
import type { CostTable, Guardrail, RbacCell } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import {
  COMPANY_LISTS,
  COMPANY_LISTS_KEY,
  COST_AREAS,
  COSTING_NOTE,
  DASHBOARD_FEATURES,
  FOOT,
  GR_ACTION_CLASS,
  GR_ACTIONS,
  GR_CHIPS,
  GR_TYPES,
  listWords,
  NEXT_CELL,
  putSetting,
  RBAC_CAPS,
  RBAC_CHIPS,
  RBAC_GROUPS,
  RBAC_ROLES,
  settingQuery,
  SKILL_COLS,
  type RuleSettingDocs,
  type RuleSettingKey,
  type SavedSetting,
} from "./rule-settings";

/** The tenant document of `key`, and `save` that replaces it (optimistic, serialised, reloaded on failure). */
function useSetting<K extends RuleSettingKey>(key: K) {
  const client = useQueryClient();
  const { message } = App.useApp();
  const query = useQuery<SavedSetting<K>, ApiError>(settingQuery(key));
  const [saving, setSaving] = useState(0);
  const chain = useRef<Promise<void>>(Promise.resolve());
  const queryKey = settingQuery(key).queryKey;

  const save = (doc: RuleSettingDocs[K]) => {
    const shown = client.getQueryData<SavedSetting<K>>(queryKey);
    if (!shown) return;
    client.setQueryData<SavedSetting<K>>(queryKey, { ...shown, doc });
    setSaving((n) => n + 1);
    chain.current = chain.current.then(async () => {
      const etag = client.getQueryData<SavedSetting<K>>(queryKey)?.etag ?? shown.etag;
      try {
        const saved = await putSetting(key, doc, etag);
        client.setQueryData<SavedSetting<K>>(queryKey, (now) => ({
          doc: now?.doc ?? saved.doc, // a later edit may already be on screen
          etag: saved.etag,
        }));
      } catch (e) {
        const error = e as ApiError;
        void message.error(error.problem?.detail ?? error.message ?? "Not saved");
        await query.refetch();
      } finally {
        setSaving((n) => n - 1);
      }
    });
  };
  return { query, doc: query.data?.doc, save, saving: saving > 0 };
}

function Chips({
  items,
  value,
  onPick,
  label,
}: {
  items: readonly string[];
  value: string;
  onPick: (s: string) => void;
  label: string;
}) {
  return (
    <div className="rx-chips" role="group" aria-label={label}>
      {items.map((c) => (
        <button
          type="button"
          key={c}
          className={c === value ? "on" : ""}
          aria-pressed={c === value}
          onClick={() => onPick(c)}
        >
          {c}
        </button>
      ))}
    </div>
  );
}

function Foot({ saving }: { saving: boolean }) {
  return (
    <div className="rx-foot">
      <span>{FOOT}</span>
      <span role="status">{saving ? "Saving…" : "Saved to BAM for this tenant"}</span>
    </div>
  );
}

/** A cell edited in place: double-click, then Enter saves; Esc (or leaving the cell) discards, as in BuLLM. */
function Edit({
  value,
  onSave,
  label,
  wide,
}: {
  value: string;
  onSave: (v: string) => void;
  label: string;
  wide?: boolean;
}) {
  const [on, setOn] = useState(false);
  if (!on)
    return (
      <span
        className={wide ? "rx-ed rx-wide" : "rx-ed"}
        onDoubleClick={() => setOn(true)}
        title="Double-click to edit"
      >
        {value || "—"}
      </span>
    );
  return (
    <input
      className="rx-in"
      autoFocus
      defaultValue={value}
      aria-label={label}
      onBlur={() => setOn(false)}
      onKeyDown={(e) => {
        if (e.key === "Escape") setOn(false);
        else if (e.key === "Enter") {
          onSave(e.currentTarget.value);
          setOn(false);
        }
      }}
    />
  );
}

const sym = (c: RbacCell | undefined) =>
  c === "yes" ? (
    <span className="rx-y">✔</span>
  ) : c === "limited" ? (
    <span className="rx-l">Limited</span>
  ) : (
    <span className="rx-n">—</span>
  );

function Loading({
  query,
}: {
  query: { isError: boolean; error: ApiError | null; refetch: () => unknown };
}) {
  return query.isError && query.error ? (
    <ApiErrorState error={query.error} onRetry={() => void query.refetch()} />
  ) : (
    <LoadingState />
  );
}

export function RbacTab() {
  const [chip, setChip] = useState<string>(RBAC_CHIPS[0]);
  const { query, doc, save, saving } = useSetting("rbac_matrix");
  if (!doc) return <Loading query={query} />;
  const cells = doc.cells as RbacCell[][];
  const flip = (r: number, c: number) => {
    const next = cells.map((row) => [...row]);
    next[r]![c] = NEXT_CELL[next[r]![c]!];
    save({ cells: next } as RuleSettingDocs["rbac_matrix"]);
  };
  const capOf = (name: string) => RBAC_CAPS.indexOf(name);
  return (
    <>
      <Chips items={RBAC_CHIPS} value={chip} onPick={setChip} label="RBAC views" />
      <div className="rx-note">
        <span className="rx-warn">
          Rule: overrides never bypass hard blocks such as the PII detector.
        </span>
        <span>
          {RBAC_ROLES.length} roles · {RBAC_CAPS.length} capabilities
        </span>
      </div>
      {chip === "RBAC matrix" && (
        <div className="rx-card">
          <div className="rx-scroll">
            <table className="rx-t rx-rbac" aria-label="RBAC matrix">
              <thead>
                <tr className="rx-grp">
                  <th />
                  {RBAC_GROUPS.map((g) => (
                    <th key={g.name} colSpan={g.caps.length}>
                      {g.name}
                    </th>
                  ))}
                </tr>
                <tr>
                  <th>Role</th>
                  {RBAC_CAPS.map((c) => (
                    <th key={c}>{c}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {RBAC_ROLES.map((role, i) => (
                  <tr key={role}>
                    <td className="rx-b">{role}</td>
                    {RBAC_CAPS.map((cap, j) => (
                      <td
                        key={cap}
                        className="rx-cell"
                        title="Double-click to change"
                        aria-label={`${role}, ${cap}: ${cells[i]?.[j] ?? "no"}`}
                        onDoubleClick={() => flip(i, j)}
                      >
                        {sym(cells[i]?.[j])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {chip === "Dashboard Features" && (
        <div className="rx-card rx-pad">
          <b>Analytics data points</b>
          <ul className="rx-list">
            {DASHBOARD_FEATURES.map((f) => (
              <li key={f}>{f}</li>
            ))}
          </ul>
        </div>
      )}
      {(chip === "Report List" || chip === "Report Features") && (
        <div className="rx-card rx-pad rx-mut">
          {chip} is not loaded yet. Upload your policy sheet to fill it. The REPEL RBAC sheet tab
          for this chip was not available when this screen was built.
        </div>
      )}
      {chip === "Skills matrix (draft)" && (
        <>
          <div className="rx-note">
            <span className="rx-warn">
              Draft: scaffolded from the prompts matrix, pending confirmation.
            </span>
          </div>
          <div className="rx-card">
            <div className="rx-scroll">
              <table className="rx-t" aria-label="Skills matrix">
                <thead>
                  <tr>
                    <th>Role</th>
                    {SKILL_COLS.map(([c]) => (
                      <th key={c}>{c}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {RBAC_ROLES.map((role, i) => (
                    <tr key={role}>
                      <td className="rx-b">{role}</td>
                      {SKILL_COLS.map(([c, from]) => (
                        <td key={c} className="rx-cell">
                          {sym(cells[i]?.[capOf(from)])}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
      {chip === "RBAC matrix" && <Foot saving={saving} />}
    </>
  );
}

export function GuardrailsTab() {
  const { message } = App.useApp();
  const [chip, setChip] = useState<string>(GR_CHIPS[0]);
  const rails = useSetting("guardrails");
  const lists = useSetting("guardrail_lists");
  const file = useRef<HTMLInputElement>(null);
  if (!rails.doc || !lists.doc) return <Loading query={rails.doc ? lists.query : rails.query} />;
  const rows = rails.doc.items;
  const words = lists.doc.lists ?? {};
  const listKey = chip === COMPANY_LISTS ? COMPANY_LISTS_KEY : chip;
  const patch = (i: number, p: Partial<Guardrail>) =>
    rails.save({ items: rows.map((r, k) => (k === i ? { ...r, ...p } : r)) });
  const add = () => {
    const id = String(Math.max(0, ...rows.map((r) => Number(r.id) || 0)) + 1);
    rails.save({
      items: [
        ...rows,
        {
          id,
          name: "New guardrail",
          priority: 50,
          status: "Active",
          type: GR_TYPES[0]!,
          action: GR_ACTIONS[0]!,
          keywords: "",
        },
      ],
    });
  };
  const setPriority = (i: number, v: string) => {
    const n = Number(v.trim());
    if (!Number.isInteger(n) || n < 0 || n > 100)
      void message.error("Priority is a whole number from 0 to 100");
    else patch(i, { priority: n });
  };
  const upload = async (f: File | undefined) => {
    if (!f) return;
    const added = listWords(await f.text());
    const key = chip === "Templates" ? COMPANY_LISTS_KEY : listKey;
    lists.save({ lists: { ...words, [key]: [...(words[key] ?? []), ...added] } });
    if (chip === "Templates") setChip(COMPANY_LISTS);
  };
  const chips = words[COMPANY_LISTS_KEY]?.length ? [...GR_CHIPS, COMPANY_LISTS] : GR_CHIPS;
  const shown = words[listKey] ?? [];
  return (
    <>
      <Chips items={chips} value={chip} onPick={setChip} label="Guardrail lists" />
      <div className="rx-note">
        <span>Built-in template library · customers add their own templates and lists on top</span>
        <span>{rows.length} templates</span>
      </div>
      <div className="rx-card">
        <div className="rx-bar">
          <span>
            {rows.length} of {rows.length} templates
          </span>
          <div>
            <button className="rx-btn rx-acc" type="button" onClick={add}>
              + Add template
            </button>
            <button className="rx-btn" type="button" onClick={() => file.current?.click()}>
              Upload company lists
            </button>
            <input
              ref={file}
              type="file"
              accept=".csv,.txt"
              hidden
              aria-label="Company list file"
              onChange={(e) => {
                void upload(e.target.files?.[0]);
                e.target.value = "";
              }}
            />
          </div>
        </div>
        {chip === "Templates" ? (
          <div className="rx-scroll">
            <table className="rx-t" aria-label="Guardrail templates">
              <thead>
                <tr>
                  <th>Rule ID</th>
                  <th>Guardrail Name</th>
                  <th>Priority</th>
                  <th>Status</th>
                  <th>Rule Type</th>
                  <th>Action</th>
                  <th>Enforced Keywords / Patterns</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => (
                  <tr key={r.id}>
                    <td>{r.id}</td>
                    <td className="rx-b">
                      <Edit
                        value={r.name}
                        label="Guardrail name"
                        onSave={(v) => patch(i, { name: v })}
                      />
                    </td>
                    <td>
                      <Edit
                        value={String(r.priority)}
                        label="Priority"
                        onSave={(v) => setPriority(i, v)}
                      />
                    </td>
                    <td>
                      <button
                        type="button"
                        className={`rx-st ${r.status === "Active" ? "on" : "off"}`}
                        onClick={() =>
                          patch(i, { status: r.status === "Active" ? "Inactive" : "Active" })
                        }
                      >
                        {r.status ?? "Active"}
                      </button>
                    </td>
                    <td>
                      <select
                        className="rx-sel"
                        aria-label="Rule type"
                        value={r.type}
                        onChange={(e) => patch(i, { type: e.target.value as Guardrail["type"] })}
                      >
                        {GR_TYPES.map((t) => (
                          <option key={t}>{t}</option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <select
                        className={`rx-sel rx-act ${GR_ACTION_CLASS[r.action]}`}
                        aria-label="Action"
                        value={r.action}
                        onChange={(e) =>
                          patch(i, { action: e.target.value as Guardrail["action"] })
                        }
                      >
                        {GR_ACTIONS.map((t) => (
                          <option key={t}>{t}</option>
                        ))}
                      </select>
                    </td>
                    <td className="rx-mut">
                      <Edit
                        value={r.keywords ?? ""}
                        label="Keywords"
                        wide
                        onSave={(v) => patch(i, { keywords: v })}
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="rx-pad">
            {shown.length ? (
              <div className="rx-words">
                {shown.map((w, i) => (
                  <span key={i}>{w}</span>
                ))}
              </div>
            ) : (
              <span className="rx-mut">
                No {chip} list loaded yet. Use Upload company lists (.csv or .txt, one word or
                phrase per line) to add one.
              </span>
            )}
          </div>
        )}
      </div>
      <Foot saving={rails.saving || lists.saving} />
    </>
  );
}

export function CostingTab() {
  const { modal } = App.useApp();
  const [chip, setChip] = useState(COST_AREAS[0]!);
  const { query, doc, save, saving } = useSetting("costing_tables");
  const [editing, setEditing] = useState<number | null>(null);
  if (!doc) return <Loading query={query} />;
  const t: Required<CostTable> = { cols: [], rows: [], ...doc.areas[chip] };
  const up = (rows: string[][]) => save({ areas: { ...doc.areas, [chip]: { ...t, rows } } });
  const setCell = (r: number, c: number, v: string) =>
    up(t.rows.map((x, i) => (i === r ? x.map((y, j) => (j === c ? v : y)) : x)));
  return (
    <>
      <Chips items={COST_AREAS} value={chip} onPick={setChip} label="Process areas" />
      <div className="rx-note">
        <span className="rx-warn">{COSTING_NOTE}</span>
        <span>{COST_AREAS.length} process areas</span>
      </div>
      <div className="rx-card">
        <div className="rx-bar">
          <span>
            {t.rows.length} of {t.rows.length} rules
          </span>
          <div>
            <button
              className="rx-btn rx-acc"
              type="button"
              disabled={!t.cols.length}
              onClick={() => up([...t.rows, t.cols.map(() => "")])}
            >
              + Add rule
            </button>
          </div>
        </div>
        {t.cols.length ? (
          <div className="rx-scroll">
            <table className="rx-t" aria-label={`${chip} costing rules`}>
              <thead>
                <tr>
                  {t.cols.map((c) => (
                    <th key={c}>{c}</th>
                  ))}
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {t.rows.map((r, i) => (
                  <tr key={i}>
                    {r.map((v, j) => (
                      <td key={j} className={j === 0 ? "rx-b" : ""}>
                        {editing === i && j === 0 ? (
                          <input
                            className="rx-in"
                            autoFocus
                            defaultValue={v}
                            aria-label={t.cols[j]}
                            onBlur={() => setEditing(null)}
                            onKeyDown={(e) => {
                              if (e.key === "Escape") setEditing(null);
                              else if (e.key === "Enter") {
                                setCell(i, j, e.currentTarget.value);
                                setEditing(null);
                              }
                            }}
                          />
                        ) : (
                          <Edit
                            value={v}
                            label={t.cols[j] ?? "Cell"}
                            onSave={(x) => setCell(i, j, x)}
                          />
                        )}
                      </td>
                    ))}
                    <td>
                      <button type="button" className="rx-link" onClick={() => setEditing(i)}>
                        Edit
                      </button>{" "}
                      <button
                        type="button"
                        className="rx-link rx-del"
                        onClick={() =>
                          modal.confirm({
                            title: "Delete this rule?",
                            okText: "Delete",
                            okButtonProps: { danger: true },
                            onOk: () => up(t.rows.filter((_, k) => k !== i)),
                          })
                        }
                      >
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="rx-pad rx-mut">
            The {chip} rule table has no columns loaded yet. It comes from the &quot;Triode -
            Costing Rules Master Admin Tabs&quot; sheet, which was not available when this screen
            was built.
          </div>
        )}
      </div>
      <Foot saving={saving} />
    </>
  );
}
