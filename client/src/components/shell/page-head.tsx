import type { ReactNode } from "react";

import "./page-head.css";

/**
 * The workspace header every admin page shares (#972), after the Workbench pane header: kicker · title on the left,
 * a hint and optional header buttons on the right, the page body, and an optional pinned footer with a status line
 * and one pill-shaped primary action (plus secondaries). Styles in page-head.css.
 */
export function PageHead({
  kicker,
  title,
  hint,
  actions,
  footer,
  children,
}: {
  kicker: string;
  title: string;
  hint?: ReactNode;
  /** Secondary buttons in the header, e.g. Refresh. */
  actions?: ReactNode;
  footer?: { status?: ReactNode; action: ReactNode };
  children?: ReactNode;
}) {
  return (
    <section className="page-head" aria-label={title}>
      <header className="ph-head">
        {/* The kicker and title are two spans in a flex row, with the "·" drawn by CSS, so the computed name ran
            together ("AdminUsers & Roles"). Name the heading explicitly (#1138); its text is unchanged. */}
        <h1 className="ph-title" aria-label={`${kicker} ${title}`}>
          <span className="ph-kicker">{kicker}</span>
          <span className="ph-name">{title}</span>
        </h1>
        {hint && <span className="ph-hint">{hint}</span>}
        {actions}
      </header>
      <div className="ph-body">{children}</div>
      {footer && (
        <footer className="ph-foot">
          <span className="ph-status">{footer.status}</span>
          <div className="ph-actions">{footer.action}</div>
        </footer>
      )}
    </section>
  );
}
