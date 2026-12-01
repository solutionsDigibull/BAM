"use client";

// The wireframe's table furniture (BuLLM Admin App.tsx): status chip, save bar, the "Apply N changes" old → new
// dialog, the right-click menu, the toast, the detail drawer and the footer. Look only: each screen owns its data.

import { useEffect, useState, type ReactNode } from "react";

import { chipTone } from "./theme";

export function StatusChip({ value }: { value?: string | null }) {
  const v = (value ?? "").trim();
  if (!v) return null;
  return <span className={`status-chip ${chipTone(v)}`}>{v}</span>;
}

export type Change = { row: string; col: string; oldV: string; newV: string };

export function SaveBar({
  count,
  section,
  onSave,
  onDiscard,
}: {
  count: number;
  section: string;
  onSave: () => void;
  onDiscard: () => void;
}) {
  if (!count) return null;
  return (
    <div className="savebar" role="status">
      <span>
        {count} unsaved change{count > 1 ? "s" : ""} in {section}
      </span>
      <button type="button" className="adm-btn primary" onClick={onSave}>
        Save
      </button>
      <button type="button" className="adm-btn" onClick={onDiscard}>
        Discard
      </button>
    </div>
  );
}

export function PreviewDialog({
  changes,
  section,
  busy,
  onApply,
  onCancel,
}: {
  changes: Change[];
  section: string;
  busy?: boolean;
  onApply: () => void;
  onCancel: () => void;
}) {
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === "Escape" && onCancel();
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onCancel]);
  const n = changes.length;
  return (
    <div className="adm-preview-overlay" onMouseDown={onCancel}>
      <div
        className="adm-preview-dialog"
        role="dialog"
        aria-label="Confirm changes"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <h2>
          Apply {n} change{n > 1 ? "s" : ""} to {section}?
        </h2>
        <div className="adm-preview-list">
          {changes.map((d, i) => (
            <div className="adm-preview-row" key={i}>
              <b>{d.row}</b>
              <span className="preview-col">{d.col}</span>
              <span className="preview-old">{d.oldV || "(empty)"}</span>
              <span className="preview-arrow">→</span>
              <span className="preview-new">{d.newV || "(empty)"}</span>
            </div>
          ))}
        </div>
        <div className="adm-preview-actions">
          <button type="button" className="adm-btn" onClick={onCancel}>
            Cancel
          </button>
          <button type="button" className="adm-btn primary" disabled={busy} onClick={onApply}>
            {busy ? "Applying…" : "Apply changes"}
          </button>
        </div>
      </div>
    </div>
  );
}

export type MenuAt = { x: number; y: number; rowId?: string; header?: boolean };

/** Where a right-click on the grid landed: a row, a header, or the empty grid (null: not on the grid). */
export function menuAt(e: React.MouseEvent): MenuAt | null {
  const target = e.target as HTMLElement;
  const rowId = target.closest(".ag-row")?.getAttribute("row-id") ?? undefined;
  const onHeader = !!target.closest(".ag-header-cell");
  if (!rowId && !onHeader && !target.closest(".ag-root")) return null;
  return {
    x: Math.min(e.clientX, window.innerWidth - 240),
    y: Math.min(e.clientY, window.innerHeight - 150),
    rowId,
    header: onHeader && !rowId,
  };
}

export function ContextMenu({
  at,
  addLabel,
  onAdd,
  rowItems,
  onClose,
}: {
  at: MenuAt;
  /** "Add row" with a count box (null: no add, e.g. users are invited one at a time). */
  addLabel?: (n: number) => string;
  onAdd?: (n: number) => void;
  rowItems?: ReactNode;
  onClose: () => void;
}) {
  const [count, setCount] = useState(1);
  const n = Math.max(1, Math.min(100, Math.floor(count) || 1));
  useEffect(() => {
    const out = () => onClose();
    window.addEventListener("scroll", out, true);
    window.addEventListener("resize", out);
    return () => {
      window.removeEventListener("scroll", out, true);
      window.removeEventListener("resize", out);
    };
  }, [onClose]);
  return (
    <div
      className="adm-pop-menu"
      role="menu"
      style={{ left: at.x, top: at.y }}
      onClick={(e) => e.stopPropagation()}
    >
      {!at.header && onAdd && (
        <div className="menu-add">
          {addLabel && (
            <input
              type="number"
              min={1}
              max={100}
              aria-label="Rows to add"
              value={count || ""}
              onChange={(e) => setCount(e.target.valueAsNumber)}
              onKeyDown={(e) => e.key === "Enter" && onAdd(n)}
            />
          )}
          <button
            type="button"
            role="menuitem"
            className="adm-btn primary"
            onClick={() => onAdd(n)}
          >
            {addLabel ? addLabel(n) : "Add row"}
          </button>
        </div>
      )}
      {at.rowId && rowItems}
      {at.header && <p>Fixed column. Can&apos;t be deleted.</p>}
    </div>
  );
}

export function Notice({
  text,
  error,
  onClose,
}: {
  text: string;
  error?: boolean;
  onClose: () => void;
}) {
  useEffect(() => {
    if (error) return;
    const t = setTimeout(onClose, 5000);
    return () => clearTimeout(t);
  }, [text, error, onClose]);
  return (
    <div role={error ? "alert" : "status"} className={`adm-notice${error ? " error" : ""}`}>
      {text}
      <button
        type="button"
        className="adm-dismiss"
        onClick={onClose}
        aria-label="Dismiss notification"
      >
        ×
      </button>
    </div>
  );
}

export function Drawer({
  title,
  subtitle,
  tabs,
  tab,
  onTab,
  foot,
  onClose,
  children,
}: {
  title: string;
  subtitle: string;
  tabs: string[];
  tab: string;
  onTab: (t: string) => void;
  foot: string;
  onClose: () => void;
  children: ReactNode;
}) {
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onClose]);
  return (
    <div className="adm-drawer-overlay" onMouseDown={onClose}>
      <aside
        className="adm-drawer"
        role="dialog"
        aria-label={`Details for ${title}`}
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="drawer-head">
          <div>
            <h2>{title}</h2>
            <p>{subtitle}</p>
          </div>
          <button type="button" className="adm-btn" onClick={onClose} aria-label="Close details">
            ×
          </button>
        </div>
        <div className="drawer-tabs" role="tablist">
          {tabs.map((t) => (
            <button
              type="button"
              key={t}
              role="tab"
              aria-selected={tab === t}
              className={tab === t ? "active" : ""}
              onClick={() => onTab(t)}
            >
              {t}
            </button>
          ))}
        </div>
        <div className="drawer-body">{children}</div>
        <div className="drawer-foot">{foot}</div>
      </aside>
    </div>
  );
}

export function SheetFooter({ right }: { right: string }) {
  return (
    <div className="footer">
      <span>Hover a header for its description.</span>
      <span>{right}</span>
    </div>
  );
}
