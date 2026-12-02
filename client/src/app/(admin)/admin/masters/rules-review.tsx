"use client";

// Rules › Review and Hygiene (#1354), built to the BuLLM Masters RulesMaster.tsx on BAM's server-side review
// (#1352): the draft queue with its near-duplicates and checks, Approve / Reject / Merge / Keep both through the
// lifecycle routes, and the hygiene buckets. Nothing here changes a rule without an explicit click.

import { useOne, useInvalidate } from "@refinedev/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { App, Button, Checkbox, Input } from "antd";
import { useState } from "react";

import { ApiErrorState, LoadingState } from "@/components/ui-kit";
import type {
  ConditionRow,
  MasterEntry,
  ReviewItem,
  RuleFamily,
  RuleHygiene,
  RuleReview,
  RuleSummary,
} from "@/contracts";
import type { ApiError } from "@/providers/data-provider";

import { cellText, entriesResource } from "./masters-api";
import {
  approveRule,
  diffWords,
  dismissPair,
  FAMILY_COLORS,
  hygieneQuery,
  mergeRule,
  rejectRule,
  reviewQuery,
  reviewText,
  RULES_WS,
} from "./rules-review-api";

export function FamilyChip({ family }: { family: RuleFamily }) {
  const [bg, fg, border] = FAMILY_COLORS[family] ?? FAMILY_COLORS.Business;
  return (
    <span className="rm-fchip" style={{ background: bg, color: fg, borderColor: border }}>
      {family}
    </span>
  );
}

/** Refresh everything a lifecycle change touches: counts, review, hygiene and the rules grid. */
function useRefresh() {
  const client = useQueryClient();
  const invalidate = useInvalidate();
  return () => {
    void client.invalidateQueries({ queryKey: [RULES_WS] });
    void invalidate({ resource: entriesResource("RULES"), invalidates: ["list", "detail"] });
  };
}

const fail = (e: unknown) => {
  const err = e as ApiError;
  return err.problem?.detail ?? err.problem?.title ?? err.message ?? "The change was not saved";
};

function Conditions({ rows }: { rows: ConditionRow[] }) {
  if (!rows.length) return <span className="rx-mut">—</span>;
  return (
    <div className="rm-cond">
      {rows.map((r, i) => (
        <div key={i}>
          <b>{i === 0 ? "IF" : r.join}</b> {r.field} <b>{r.op}</b> {r.value}
        </div>
      ))}
    </div>
  );
}

/** The draft's fields, read from its current payload (the template fields of #1350). */
function DraftFields({ entryId, item }: { entryId: string; item: ReviewItem }) {
  const { result, query } = useOne<MasterEntry, ApiError>({
    resource: entriesResource("RULES"),
    id: entryId,
  });
  if (query.isLoading) return <LoadingState />;
  if (query.isError) return <ApiErrorState error={query.error} onRetry={() => query.refetch()} />;
  const p = result?.payload ?? {};
  const text = (k: string) => cellText(p[k]).trim();
  const field = (label: string, value: React.ReactNode) => (
    <div className="rv-field">
      <label>{label}</label>
      <div>{value || <span className="rx-mut">—</span>}</div>
    </div>
  );
  const link = text("source_link");
  return (
    <>
      {field("Name (the decision)", item.rule.name)}
      {field("Intent", text("intent"))}
      {field("Condition", <Conditions rows={(p.condition as ConditionRow[] | undefined) ?? []} />)}
      {field("Action", text("action"))}
      <div className="rv-grid3">
        {field("Family", <FamilyChip family={item.rule.family} />)}
        {field("Category", item.rule.category)}
        {field("Owner", item.rule.owner)}
      </div>
      <div className="rv-grid3">
        {field("Review date", text("review_date"))}
        {field(
          "Source link",
          link && (
            <a href={link} target="_blank" rel="noreferrer noopener">
              ⎘ {link.split("/").filter(Boolean).pop()}
            </a>
          ),
        )}
        {field("Version", item.rule.version_label || "v1")}
      </div>
      <div className="rv-field">
        <label>Where it came from (source / approval / evidence)</label>
        <blockquote className="rm-exc">{text("source_evidence") || "—"}</blockquote>
      </div>
    </>
  );
}

export function RulesReview({
  projectId,
  selected,
  onSelect,
  onEdit,
}: {
  projectId?: string;
  selected?: string;
  onSelect: (stableId: string | undefined) => void;
  onEdit: (entryId: string) => void;
}) {
  const { message } = App.useApp();
  const refresh = useRefresh();
  const query = useQuery<RuleReview, ApiError>(reviewQuery(projectId));
  const [gate, setGate] = useState<string[]>([]);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const items = query.data?.items ?? [];
  const current = items.find((i) => i.rule.stable_id === selected) ?? items[0];
  const id = current?.rule.stable_id;

  // A new draft starts with a clear gate and no reject reason (state reset during render, not in an effect).
  const [shownId, setShownId] = useState(id);
  if (shownId !== id) {
    setShownId(id);
    setGate([]);
    setRejecting(false);
    setReason("");
  }

  if (query.isLoading) return <LoadingState />;
  if (query.isError) return <ApiErrorState error={query.error} onRetry={() => query.refetch()} />;
  if (!current)
    return (
      <div className="rx-card rx-pad rx-mut">
        No drafts waiting. New rules from Add files or right-click land here for review before they
        go Active.
      </div>
    );

  const after = (doneId: string) => {
    const at = items.findIndex((i) => i.rule.stable_id === doneId);
    const next = items[at + 1] ?? items[at - 1];
    onSelect(next?.rule.stable_id);
    refresh();
  };
  const run = async (action: () => Promise<unknown>, ok: string) => {
    setBusy(true);
    try {
      await action();
      void message.success(ok);
      after(current.rule.stable_id);
    } catch (e) {
      void message.error(fail(e));
    } finally {
      setBusy(false);
    }
  };
  const best = current.duplicates?.[0];
  const entryId = current.rule.entry_id;

  return (
    <div className="rv">
      <section className="rv-pane" aria-label="Draft queue">
        <header>
          Draft queue <small>{items.length} waiting</small>
        </header>
        <ul>
          {items.map((i) => (
            <li key={i.rule.entry_id}>
              <button
                type="button"
                className={i.rule.stable_id === id ? "on" : ""}
                aria-current={i.rule.stable_id === id ? "true" : undefined}
                onClick={() => onSelect(i.rule.stable_id)}
              >
                <b>{i.rule.name}</b>
                <span className="rv-tags">
                  <FamilyChip family={i.rule.family} />
                  {!!i.duplicates?.length && <span className="rm-dup">possible duplicate</span>}
                </span>
                <small>{i.rule.category}</small>
              </button>
            </li>
          ))}
        </ul>
      </section>

      <section className="rv-pane" aria-label="Draft rule">
        <header>
          Draft rule <small>{current.rule.stable_id}</small>
        </header>
        <div className="rv-body">
          <DraftFields key={entryId} entryId={entryId} item={current} />
        </div>
      </section>

      <section className="rv-pane" aria-label="Decide">
        <header>Decide</header>
        <div className="rv-body">
          <b>Does it earn a place?</b>
          <Checkbox.Group
            className="rv-gate"
            value={gate}
            onChange={(v) => setGate(v as string[])}
            options={[
              "Value: changes a decision",
              "Recurs: the situation repeats",
              "Deterministic: yes / no test",
            ]}
          />
          <ul className="rv-checks">
            <li className={current.has_source ? "ok" : "warn"}>
              {current.has_source ? "✓" : "!"} Has a source
            </li>
            <li className={current.has_review_date ? "ok" : "warn"}>
              {current.has_review_date ? "✓" : "!"}{" "}
              {current.has_review_date ? "Upkeep: has a review date" : "Upkeep: no review date yet"}
            </li>
          </ul>
          {best && (
            <div className="rv-dup">
              <div className="rv-dup-head">
                Near-duplicate{" "}
                <span className="rm-pct">{Math.round(best.similarity * 100)}% match</span>
              </div>
              <div className="rv-dup-cols">
                <div>
                  <small>This draft</small>
                  <p>
                    {diffWords(current.rule.name, best.name).map((w, i) =>
                      w.differs ? (
                        <mark key={i} className="rm-diff">
                          {w.word}
                        </mark>
                      ) : (
                        <span key={i}>{w.word}</span>
                      ),
                    )}
                  </p>
                </div>
                <div>
                  <small>{best.stable_id}</small>
                  <p>
                    {diffWords(best.name, current.rule.name).map((w, i) =>
                      w.differs ? (
                        <mark key={i} className="rm-diff">
                          {w.word}
                        </mark>
                      ) : (
                        <span key={i}>{w.word}</span>
                      ),
                    )}
                  </p>
                </div>
              </div>
              <div className="rv-actions-row">
                <Button
                  size="small"
                  disabled={busy}
                  onClick={() =>
                    void run(
                      () => mergeRule(entryId, best.stable_id),
                      `${current.rule.stable_id} merged into ${best.stable_id}. The canonical rule keeps its ID.`,
                    )
                  }
                >
                  Merge into {best.stable_id}
                </Button>
                <Button
                  size="small"
                  disabled={busy}
                  onClick={async () => {
                    try {
                      await dismissPair(current.rule.stable_id, best.stable_id);
                      refresh();
                    } catch (e) {
                      void message.error(fail(e));
                    }
                  }}
                >
                  Keep both
                </Button>
              </div>
            </div>
          )}
          <div className="rv-actions">
            <Button
              type="primary"
              loading={busy}
              onClick={() =>
                void run(
                  () => approveRule(entryId),
                  `${current.rule.stable_id} is now Active in the Rules grid.`,
                )
              }
            >
              Approve and next
            </Button>
            <Button onClick={() => onEdit(entryId)}>Edit</Button>
            {!rejecting ? (
              <Button danger onClick={() => setRejecting(true)}>
                Reject…
              </Button>
            ) : (
              <div className="rv-reject">
                <Input
                  autoFocus
                  aria-label="Reject reason"
                  placeholder="Short reason (kept with the retired rule)"
                  value={reason}
                  maxLength={500}
                  onChange={(e) => setReason(e.target.value)}
                  onPressEnter={() =>
                    reason.trim() &&
                    void run(
                      () => rejectRule(entryId, reason.trim()),
                      `${current.rule.stable_id} rejected and kept as Retired, with the reason.`,
                    )
                  }
                />
                <Button
                  danger
                  disabled={!reason.trim() || busy}
                  onClick={() =>
                    void run(
                      () => rejectRule(entryId, reason.trim()),
                      `${current.rule.stable_id} rejected and kept as Retired, with the reason.`,
                    )
                  }
                >
                  Confirm reject
                </Button>
                <Button onClick={() => setRejecting(false)}>Cancel</Button>
              </div>
            )}
            <p className="rx-mut rv-hint">
              Approved rules become Active in the Rules grid. Rejected rules are kept as Retired
              with a reason.
            </p>
          </div>
        </div>
      </section>
    </div>
  );
}

type Bucket = "due" | "unused" | "dups" | "orphans";

export function RulesHygiene({
  projectId,
  onOpen,
  onCompare,
}: {
  projectId?: string;
  onOpen: (entryId: string) => void;
  onCompare: (stableId: string) => void;
}) {
  const query = useQuery<RuleHygiene, ApiError>(hygieneQuery(projectId));
  const review = useQuery<RuleReview, ApiError>(reviewQuery(projectId));
  const [only, setOnly] = useState<Bucket | null>(null);
  if (query.isLoading) return <LoadingState />;
  if (query.isError || !query.data)
    return (
      <ApiErrorState error={query.error ?? { statusCode: 500 }} onRetry={() => query.refetch()} />
    );
  const h = query.data;
  const overdue = h.due_for_review.filter((r) => r.review_state === "overdue").length;
  const drafts = new Set((review.data?.items ?? []).map((i) => i.rule.stable_id));
  const show = (b: Bucket) => !only || only === b;

  const card = (b: Bucket, tone: string, title: string, n: number, sub: string) => (
    <button
      type="button"
      className={`hy-card ${tone}${only === b ? " on" : ""}`}
      aria-pressed={only === b}
      onClick={() => setOnly(only === b ? null : b)}
    >
      <span className="hy-n">{n}</span>
      <b>{title}</b>
      <small>{sub}</small>
    </button>
  );
  const row = (r: RuleSummary, right: React.ReactNode, sub: string, action = "Review") => (
    <li key={r.entry_id}>
      <div>
        <b className="hy-id">{r.stable_id}</b> {r.name.slice(0, 60)}
        <small>{sub}</small>
      </div>
      {right}
      <Button size="small" onClick={() => onOpen(r.entry_id)}>
        {action}
      </Button>
    </li>
  );
  const pane = (title: string, hint: string, children: React.ReactNode[], empty: string) => (
    <section className="hy-pane" aria-label={title}>
      <header>
        {title} <small>{hint}</small>
      </header>
      {children.length ? <ul>{children}</ul> : <p className="rx-mut">{empty}</p>}
    </section>
  );
  // The server lists a rule with no source or no owner; the summary carries the owner.
  const missing = (r: RuleSummary) => (r.owner ? "Missing source" : "Missing owner");

  return (
    <>
      <div className="hy-cards">
        {card(
          "due",
          "red",
          "Due for review",
          h.due_for_review.length,
          `${overdue} overdue, ${h.due_for_review.length - overdue} within 30 days`,
        )}
        {card("unused", "amb", "Never used", h.never_used.length, "No skill uses these rules")}
        {card(
          "dups",
          "amb",
          "Possible duplicates",
          h.duplicates.length,
          `${h.duplicates.length} pair${h.duplicates.length === 1 ? "" : "s"} above 80% match`,
        )}
        {card(
          "orphans",
          "blu",
          "No source or owner",
          h.no_source_or_owner.length,
          "Cannot be trusted yet",
        )}
      </div>
      <div className="hy-panes">
        {show("due") &&
          pane(
            "Due for review",
            "oldest first",
            h.due_for_review.map((r) =>
              row(
                r,
                <span className={r.review_state === "overdue" ? "rm-over" : "rm-soon"}>
                  {reviewText(r.review_state, r.review_days)}
                </span>,
                `${r.family} · ${r.owner || "no owner"}`,
              ),
            ),
            "No rules due for review. Review dates are blank until set on a rule.",
          )}
        {show("dups") &&
          pane(
            "Possible duplicates",
            "compare opens the Review screen",
            h.duplicates.map((d) => (
              <li key={`${d.a}|${d.b}`}>
                <div>
                  <b className="hy-id">
                    {d.a} ↔ {d.b}
                  </b>
                </div>
                <span className="rm-pct">{Math.round(d.similarity * 100)}%</span>
                <Button
                  size="small"
                  onClick={() => onCompare(drafts.has(d.b) && !drafts.has(d.a) ? d.b : d.a)}
                >
                  Compare
                </Button>
              </li>
            )),
            "No pairs above 80% match.",
          )}
        {show("unused") &&
          pane(
            "Never used",
            "link to a skill or retire",
            h.never_used.map((r) =>
              row(r, null, `${r.family}${r.lifecycle === "Retired" ? " · Retired" : ""}`),
            ),
            "Every rule is linked to at least one skill.",
          )}
        {show("orphans") &&
          pane(
            "No source or owner",
            "add a link or an owner",
            h.no_source_or_owner.map((r) => row(r, null, missing(r), "Fix")),
            "Every rule has a source and an owner.",
          )}
        {!only &&
          !!h.dangling?.length &&
          pane(
            "Dangling references",
            "a skill or organisation no master holds",
            h.dangling.map((d) => (
              <li key={`${d.stable_id}|${d.kind}|${d.ref}`}>
                <div>
                  <b className="hy-id">{d.stable_id}</b> names {d.kind} {d.ref}
                </div>
              </li>
            )),
            "",
          )}
      </div>
    </>
  );
}
