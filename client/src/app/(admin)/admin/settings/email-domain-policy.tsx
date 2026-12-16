"use client";

// Tenant email-domain policy, P3 (Tenant Admin Security UI): edit the allowlist a tenant admin set
// up in P1/P2 (`GET/PUT /admin/org/email-policy`), and warn before a save that would make the
// ADMIN'S OWN account ineligible under the new policy (a lock-out hazard, not just a general impact
// list). The warning calls `POST .../impact-preview`, which evaluates the unsaved draft without
// writing anything. That preview only exists on the direct (unrouted) path today - see tracked
// follow-up 3 in docs/security/integration-status.md for the routed/production path. When it isn't
// available this screen says so openly and falls back to a basic client-side domain check (with an
// explicit caveat: the platform denylist isn't checked that way) - it never pretends to have run a
// check it didn't.

import { useCustomMutation, useOne } from "@refinedev/core";
import { Button, Input, Modal, Radio, Select, Tag } from "antd";
import { useId, useMemo, useState } from "react";

import { ApiErrorState, Banner, EmptyState, Forbidden, LoadingState } from "@/components/ui-kit";
import type { DomainKind, EmailPolicyImpact, EmailPolicyMode, EmailPolicyView } from "@/contracts";
import { ifMatch, type ApiError } from "@/providers/data-provider";

const RESOURCE = "admin/org";
const ID = "email-policy";
const PATH = `${RESOURCE}/${ID}`;
const PREVIEW_PATH = `${PATH}/impact-preview`;

type DraftDomain = { domain: string; kind: DomainKind };
type Draft = { mode: EmailPolicyMode; domains: DraftDomain[] };

const toDraft = (view: EmailPolicyView): Draft => ({
  mode: view.mode,
  domains: view.domains.map((d) => ({ domain: d.domain, kind: d.kind })),
});

const sameDraft = (a: Draft, b: Draft): boolean =>
  a.mode === b.mode &&
  a.domains.length === b.domains.length &&
  a.domains.every((d, i) => d.domain === b.domains[i]?.domain && d.kind === b.domains[i]?.kind);

/**
 * Approximate, client-only fallback for when the server preview is unavailable (routed path, no
 * preview routine yet). Domain-shape only: unlike the server's `eligible()`, it does not check the
 * platform denylist, so it can say "safe" when the save would still be refused by that denylist -
 * it can never be treated as authoritative. Only used to decide whether to show an extra warning
 * in degraded mode; the real gate is always the server when it's available.
 */
function draftMayExcludeSelf(draft: Draft, callerEmail: string | undefined): boolean {
  if (!callerEmail || draft.mode === "any") return false;
  const at = callerEmail.lastIndexOf("@");
  if (at < 1) return false;
  const domain = callerEmail
    .slice(at + 1)
    .trim()
    .toLowerCase();
  if (!domain) return false;
  return !draft.domains.some((d) => d.domain.trim().toLowerCase() === domain);
}

// The server lists at most this many people (`IMPACT_LIMIT`, email_policy/service.py), cut after sorting:
// at or past it the caller's own row may be among the ones cut, so an absent row proves nothing.
const PREVIEW_LIMIT = 1000;

// locked: the server says the caller would be excluded. degraded: no server preview, basic check says so.
// unconfirmed: the caller's address is unknown here, or the list was cut: we cannot say either way.
type Confirm = { kind: "locked" | "degraded" | "unconfirmed" };

export function EmailDomainPolicy({ callerEmail }: { callerEmail?: string }) {
  const heading = useId();
  const { result: view, query } = useOne<EmailPolicyView, ApiError>({ resource: RESOURCE, id: ID });
  const { mutateAsync: save, mutation: saveMutation } = useCustomMutation<
    EmailPolicyView,
    ApiError
  >();
  const { mutateAsync: runPreview } = useCustomMutation<EmailPolicyImpact, ApiError>();

  // A body that is not a policy (a proxy that answers something else, a stale mock) must not crash the whole
  // Settings page: it is shown as unreadable, never edited and never saved over.
  const readable = !!view && typeof view.mode === "string" && Array.isArray(view.domains);
  const saved = useMemo(() => (view && readable ? toDraft(view) : null), [view, readable]);
  const [edits, setEdits] = useState<Draft | null>(null);
  const draft = edits ?? saved;

  const [previewUnavailable, setPreviewUnavailable] = useState(false);
  const [checking, setChecking] = useState(false);
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const [saveError, setSaveError] = useState<ApiError | null>(null);
  const [savedNote, setSavedNote] = useState(false);

  const unavailable = query.isLoading ? (
    <LoadingState />
  ) : query.error?.statusCode === 403 ? (
    <Forbidden hint="Only a tenant admin can view or change the email-domain policy." />
  ) : query.error ? (
    <ApiErrorState error={query.error} onRetry={() => query.refetch()} />
  ) : view && !readable ? (
    <Banner
      type="warning"
      showIcon
      message="The email-domain policy couldn't be read"
      description="The server answered with something that isn't a policy. Reload the page; if it keeps happening, contact support."
    />
  ) : !view || !draft ? (
    <LoadingState />
  ) : null;

  const setMode = (mode: EmailPolicyMode) =>
    setEdits({ ...(draft ?? { mode, domains: [] }), mode });
  const setDomain = (i: number, field: "domain" | "kind", value: string) =>
    setEdits((current) => {
      const base = current ?? draft;
      if (!base) return current;
      const domains = base.domains.map((d, idx) => (idx === i ? { ...d, [field]: value } : d));
      return { ...base, domains };
    });
  const addDomain = () =>
    setEdits((current) => {
      const base = current ?? draft ?? { mode: "allowlist" as EmailPolicyMode, domains: [] };
      return { ...base, domains: [...base.domains, { domain: "", kind: "company" as DomainKind }] };
    });
  const removeDomain = (i: number) =>
    setEdits((current) => {
      const base = current ?? draft;
      if (!base) return current;
      return { ...base, domains: base.domains.filter((_, idx) => idx !== i) };
    });

  const dirty = !!(draft && saved && !sameDraft(draft, saved));

  const doSave = async (body: Draft) => {
    setSaveError(null);
    try {
      await save({
        url: PATH,
        method: "put",
        values: body,
        config: { headers: ifMatch(RESOURCE, ID) },
        successNotification: false,
        errorNotification: false,
      });
      setEdits(null);
      await query.refetch(); // renews the ETag and the saved view
      setSavedNote(true);
    } catch (e) {
      setSaveError(e as ApiError);
    }
  };

  const onSaveClick = async () => {
    if (!draft) return;
    setSaveError(null);
    setSavedNote(false);
    setChecking(true);
    try {
      const preview = await runPreview({
        url: PREVIEW_PATH,
        method: "post",
        values: draft,
        successNotification: false,
        errorNotification: false,
      });
      setPreviewUnavailable(false);
      const email = callerEmail?.includes("@") ? callerEmail.toLowerCase() : undefined;
      const lockedOut =
        !!email &&
        preview.data.items.some((i) => i.kind === "member" && i.email.toLowerCase() === email);
      const cannotTell =
        draft.mode === "allowlist" && (!email || preview.data.items.length >= PREVIEW_LIMIT);
      if (lockedOut) setConfirm({ kind: "locked" });
      else if (cannotTell) setConfirm({ kind: "unconfirmed" });
      else await doSave(draft);
    } catch (e) {
      const err = e as ApiError;
      // Only the documented "not built here yet" answer degrades; any other 503 is a real failure.
      if (err.statusCode === 503 && err.problem?.code === "FEATURE_UNAVAILABLE") {
        setPreviewUnavailable(true);
        if (draft.mode === "allowlist" && !callerEmail?.includes("@"))
          setConfirm({ kind: "unconfirmed" });
        else if (draftMayExcludeSelf(draft, callerEmail)) setConfirm({ kind: "degraded" });
        else await doSave(draft);
      } else {
        setSaveError(err);
      }
    } finally {
      setChecking(false);
    }
  };

  return (
    <section aria-labelledby={heading} style={{ marginBottom: 24 }}>
      <h2 id={heading}>Email-domain policy</h2>
      <p>
        Which email domains this tenant may invite. The platform&apos;s own denylist always applies
        first.
      </p>
      {unavailable ?? (
        <>
          {previewUnavailable && (
            <Banner
              type="warning"
              showIcon
              message="Lock-out checking isn't available in this environment"
              description="This screen can't yet confirm whether a change would make your own account ineligible here - that check only runs on the direct path, not this one (tracked follow-up: routed-path preview routine). Review your own email's domain against the policy below before saving."
            />
          )}
          {saveError?.statusCode === 412 && (
            <Banner
              type="info"
              showIcon
              message="This policy was changed by someone else"
              description="Reload to see the current policy, then make your change again."
              action={
                <Button
                  onClick={() => {
                    setSaveError(null);
                    setEdits(null);
                    void query.refetch();
                  }}
                >
                  Reload
                </Button>
              }
            />
          )}
          {saveError && saveError.statusCode !== 412 && <ApiErrorState error={saveError} />}
          {savedNote && !dirty && (
            <Banner type="success" showIcon message="Email-domain policy saved" />
          )}

          <Radio.Group
            value={draft?.mode}
            onChange={(e) => setMode(e.target.value as EmailPolicyMode)}
            style={{ margin: "12px 0" }}
          >
            <Radio value="any">Any domain (no restriction)</Radio>
            <Radio value="allowlist">Only the domains listed below</Radio>
          </Radio.Group>

          {draft?.mode === "allowlist" &&
            (draft.domains.length === 0 ? (
              <EmptyState message="No domains added yet. Nobody can be invited until you add one." />
            ) : (
              <div role="list" aria-label="Allowed domains">
                {draft.domains.map((d, i) => (
                  <div
                    role="listitem"
                    key={i}
                    style={{ display: "flex", gap: 8, marginBottom: 8, alignItems: "center" }}
                  >
                    <Input
                      aria-label={`Domain ${i + 1}`}
                      value={d.domain}
                      onChange={(e) => setDomain(i, "domain", e.target.value)}
                      placeholder="example.com"
                      style={{ maxWidth: 280 }}
                    />
                    <Select<DomainKind>
                      aria-label={`Kind for domain ${i + 1}`}
                      value={d.kind}
                      onChange={(value) => setDomain(i, "kind", value)}
                      options={[
                        { value: "company", label: "Company" },
                        { value: "public", label: "Public mailbox provider" },
                      ]}
                      style={{ width: 220 }}
                    />
                    <Button
                      danger
                      onClick={() => removeDomain(i)}
                      aria-label={`Remove domain ${i + 1}`}
                    >
                      Remove
                    </Button>
                  </div>
                ))}
              </div>
            ))}
          {draft?.mode === "allowlist" && (
            <Button onClick={addDomain} style={{ marginTop: 4 }}>
              Add domain
            </Button>
          )}

          <div style={{ marginTop: 16, display: "flex", gap: 8, alignItems: "center" }}>
            <Button
              type="primary"
              disabled={!dirty}
              aria-busy={checking || saveMutation.isPending}
              onClick={() => void onSaveClick()}
            >
              Save
            </Button>
            {dirty && (
              <Button onClick={() => setEdits(null)} disabled={checking || saveMutation.isPending}>
                Discard changes
              </Button>
            )}
            {view?.is_default && !dirty && <Tag>Using the default (open) policy</Tag>}
          </div>
        </>
      )}

      {confirm && draft && (
        <Modal
          open
          title={
            confirm.kind === "unconfirmed"
              ? "Can't confirm you stay eligible"
              : "This would lock you out"
          }
          okText="Save anyway"
          okButtonProps={{ danger: true }}
          onOk={() => {
            setConfirm(null);
            void doSave(draft);
          }}
          onCancel={() => setConfirm(null)}
        >
          {confirm.kind === "unconfirmed" ? (
            <p>
              This screen can&apos;t confirm whether your own account would still be eligible under
              this policy (your address isn&apos;t known here, or too many people are affected to
              list them all). Check your own email&apos;s domain against the list before saving -
              you may lose the ability to sign in or be re-invited.
            </p>
          ) : confirm.kind === "degraded" ? (
            <p>
              Automatic checking isn&apos;t available in this environment, but a basic check
              suggests <strong>your own account</strong> ({callerEmail}) would no longer be eligible
              under this policy. This check does not look at the platform&apos;s own denylist, so
              the real effect may differ. Review carefully before saving - you may lose the ability
              to sign in or be re-invited.
            </p>
          ) : (
            <p>
              Saving this policy would make <strong>your own account</strong> ({callerEmail})
              ineligible under it. You may lose the ability to sign in or be re-invited once this
              takes effect. Save anyway?
            </p>
          )}
        </Modal>
      )}
    </section>
  );
}
