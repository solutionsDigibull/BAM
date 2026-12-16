"use client";

import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Drawer, Flex, Form, Input, Typography, theme } from "antd";
import { useRef, useState, type CSSProperties } from "react";

import type { Project } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";
import { LoadingState, useReturnFocus } from "@/components/ui-kit";
import {
  CAP_FIELDS,
  CAP_LABELS,
  capBounds,
  capErrors,
  readTokenCaps,
  writeTokenCaps,
  type CapsResponse,
  type CapValues,
} from "./token-caps-api";
import "./token-caps.css";

function CapsForm({
  project,
  current,
  reload,
  onSaved,
  onBusy,
}: {
  project: Project;
  current: CapsResponse;
  reload: () => Promise<boolean>;
  onSaved: () => void;
  onBusy: (busy: boolean) => void;
}) {
  const [form] = Form.useForm<CapValues>();
  const { token } = theme.useToken();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [compared, setCompared] = useState(false);
  const inFlight = useRef(false);
  const intent = useRef<{ fingerprint: string; key: string } | null>(null);
  const stale = error?.statusCode === 412;
  const expired = error?.statusCode === 401;
  const denied = [403, 404].includes(error?.statusCode ?? 0);

  const submit = async (values: CapValues) => {
    if (inFlight.current || stale || expired) return;
    inFlight.current = true;
    setBusy(true);
    onBusy(true);
    setError(null);
    const body = Object.fromEntries(CAP_FIELDS.map((field) => [field, Number(values[field])]));
    const fingerprint = JSON.stringify([body, current.etag]);
    if (intent.current?.fingerprint !== fingerprint)
      intent.current = { fingerprint, key: crypto.randomUUID() };
    try {
      await writeTokenCaps(project.id, body, current.etag, intent.current.key);
      onSaved();
    } catch (failure) {
      const problem = failure as ApiError;
      setError(problem);
      if (problem.statusCode === 422) {
        const fields = CAP_FIELDS.flatMap((name) => {
          const errors = (problem.problem?.errors ?? [])
            .filter((error) => error.path === name || error.path.endsWith(`.${name}`))
            .map((error) => error.message);
          return errors.length ? [{ name, errors }] : [];
        });
        form.setFields(fields);
        if (fields[0]) form.scrollToField(fields[0].name, { focus: true });
      }
    } finally {
      inFlight.current = false;
      setBusy(false);
      onBusy(false);
    }
  };

  return (
    <>
      <Typography.Paragraph>
        Limit model usage for this project. These are token counts, not currency. Builds stop at
        their limit; a stopped build still needs an explicit Retry after its limit is raised.
      </Typography.Paragraph>
      <Typography.Paragraph type="secondary" style={{ color: token.colorTextSecondary }}>
        {current.is_default
          ? "Currently using platform defaults."
          : "Custom limits are configured for this project."}{" "}
        All fields are required. The Sub-Skill limit cannot exceed the Workflow limit.
      </Typography.Paragraph>
      {error && (
        <Alert
          type="warning"
          showIcon
          role="alert"
          message={
            stale
              ? "These limits changed while you were editing"
              : expired
                ? "Your session has ended"
                : denied
                  ? "You cannot change these token limits"
                  : "Could not save token limits"
          }
          description={
            stale
              ? "Your entries are preserved. Load the latest saved limits to compare before saving again."
              : error.message || "Try again. Your entries are preserved."
          }
          action={
            stale ? (
              <Button
                disabled={busy}
                onClick={async () => {
                  if (await reload()) {
                    setError(null);
                    setCompared(true);
                    intent.current = null;
                    form.getFieldInstance("sub_skill_tokens")?.focus();
                  }
                }}
              >
                Compare latest settings
              </Button>
            ) : expired ? (
              <Button href="/api/session/end">Sign in again</Button>
            ) : undefined
          }
        />
      )}
      {compared && (
        <details open>
          <summary>Latest saved limits - compare with your entries</summary>
          <dl>
            {CAP_FIELDS.map((field) => (
              <div key={field}>
                <dt>{CAP_LABELS[field]}</dt>
                <dd>{current.caps[field]?.toLocaleString("en-US")}</dd>
              </div>
            ))}
          </dl>
        </details>
      )}
      <Form<CapValues>
        form={form}
        initialValues={current.caps}
        layout="vertical"
        requiredMark
        aria-label={`Token limits for ${project.name}`}
        validateTrigger="onBlur"
        onFinish={submit}
        onFinishFailed={({ errorFields }) => {
          if (errorFields[0]) form.scrollToField(errorFields[0].name, { focus: true });
        }}
        onValuesChange={(changed, all) => {
          const errors = capErrors(all);
          for (const field of Object.keys(changed) as (keyof CapValues)[])
            if (!errors[field]) form.setFields([{ name: field, errors: [] }]);
        }}
      >
        <fieldset disabled={busy || expired || denied}>
          <legend className="caps-legend">Usage limits and alerts</legend>
          {CAP_FIELDS.map((field) => {
            const [min, max] = capBounds(field);
            return (
              <Form.Item
                key={field}
                name={field}
                label={CAP_LABELS[field]}
                rules={[
                  { required: true, message: "Enter a whole number." },
                  {
                    validator: async (_rule, value) => {
                      const error = capErrors({ ...form.getFieldsValue(), [field]: value })[field];
                      if (error) throw new Error(error);
                    },
                  },
                ]}
              >
                <Input
                  type="number"
                  name={field}
                  inputMode="numeric"
                  min={min}
                  max={max}
                  step={1}
                  required
                  autoFocus={field === "sub_skill_tokens"}
                  disabled={busy || expired || denied}
                />
              </Form.Item>
            );
          })}
        </fieldset>
        <Flex justify="flex-end">
          <Button
            type="primary"
            htmlType="submit"
            loading={busy}
            aria-label="Save token limits"
            aria-busy={busy}
            disabled={busy || stale || expired || denied}
          >
            Save token limits
          </Button>
        </Flex>
      </Form>
    </>
  );
}

export function TokenCapsDrawer({
  project,
  onClose,
  onSaved,
}: {
  project: Project;
  onClose: () => void;
  onSaved: () => void;
}) {
  useReturnFocus();
  const { token } = theme.useToken();
  const [saving, setSaving] = useState(false);
  const query = useQuery<CapsResponse, ApiError>({
    queryKey: ["project-token-caps", project.id],
    queryFn: ({ signal }) => readTokenCaps(project.id, signal),
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  return (
    <Drawer
      open
      title={`Token limits - ${project.name}`}
      width="min(520px, 100vw)"
      onClose={() => {
        if (!saving) onClose();
      }}
      closable={!saving}
      keyboard={!saving}
      className="token-caps-drawer"
      rootStyle={{ "--caps-focus": token.colorPrimary } as CSSProperties}
    >
      {query.isLoading ? <LoadingState /> : null}
      {query.error && (
        <Alert
          type="error"
          showIcon
          message={
            query.error.statusCode === 404
              ? "Project not found"
              : query.error.statusCode === 401
                ? "Your session has ended"
                : "Could not load token limits"
          }
          description={query.error.message}
          action={
            query.error.statusCode === 401 ? (
              <Button href="/api/session/end">Sign in again</Button>
            ) : ![403, 404].includes(query.error.statusCode) ? (
              <Button disabled={query.isFetching} onClick={() => void query.refetch()}>
                Retry loading limits
              </Button>
            ) : undefined
          }
        />
      )}
      {query.data && ![401, 403, 404].includes(query.error?.statusCode ?? 0) && (
        <CapsForm
          project={project}
          current={query.data}
          reload={async () => {
            const next = await query.refetch();
            return !next.error;
          }}
          onSaved={onSaved}
          onBusy={setSaving}
        />
      )}
    </Drawer>
  );
}
