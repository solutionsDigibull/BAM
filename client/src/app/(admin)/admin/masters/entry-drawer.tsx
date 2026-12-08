"use client";

import { useCustomMutation, useOne } from "@refinedev/core";
import { Alert, Button, Drawer, Flex, Form, Input, Select, Tag, Tooltip, Typography } from "antd";
import { useEffect, useState } from "react";

import { ApiErrorState, LoadingState, Meta } from "@/components/ui-kit";
import type { MasterEntry, MasterStatus, MasterTypeInfo } from "@/contracts";
import { ifMatch, type ApiError } from "@/providers/data-provider";

import {
  cellText,
  entriesResource,
  RAG_TEMPLATE,
  ragError,
  STATUS_COLOR,
  versionsUrl,
  withStatus,
} from "./masters-api";

const STATUSES: MasterStatus[] = ["PROPOSED", "APPROVED", "ILLUSTRATIVE", "RETIRED"];
const RAG = "rag_reference";

type Values = Record<string, string>;

const toValues = (
  info: MasterTypeInfo,
  entry?: MasterEntry,
  defaults?: Record<string, string>,
): Values =>
  Object.fromEntries(
    info.columns.map((c) => {
      const v = entry ? entry.payload[c.field] : defaults?.[c.field];
      return [c.field, c.field === RAG && v ? JSON.stringify(v, null, 2) : cellText(v)];
    }),
  );

const toPayload = (values: Values) =>
  Object.fromEntries(
    Object.entries(values).map(([field, text]) => [
      field,
      field === RAG ? (text?.trim() ? JSON.parse(text) : null) : (text ?? ""),
    ]),
  );

// The column holding the status: the 0.3 Status column (Rules, Tools) or the 0.2 trailer text.
const statusColumn = (info: MasterTypeInfo) =>
  ["record_status", "misc", "misc_audit"].find((f) => info.columns.some((c) => c.field === f));
const title = (s: MasterStatus) => s[0] + s.slice(1).toLowerCase();

const isStale = (e: ApiError) =>
  e.statusCode === 412 || (e.statusCode === 409 && e.problem?.code === "VERSION_CONFLICT");

/** Create (`entryId` unset) or version one master entry. Every save goes through the API. */
export function EntryDrawer({
  info,
  entryId,
  onClose,
  onSaved,
  projectId,
  defaults,
}: {
  projectId?: string;
  /** Prefilled values of a new entry (Tool Factory: the Agent / Assistant kind). */
  defaults?: Record<string, string>;
  info: MasterTypeInfo;
  entryId?: string;
  onClose: () => void;
  onSaved: (entry: MasterEntry) => void;
}) {
  const resource = entriesResource(info.master_type);
  const misc = statusColumn(info);
  const [form] = Form.useForm<Values>();
  const [stale, setStale] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const { result, query } = useOne<MasterEntry, ApiError>({
    resource,
    id: entryId ?? "",
    queryOptions: { enabled: !!entryId },
  });
  const entry = entryId ? result : undefined;
  const { mutateAsync, mutation } = useCustomMutation<MasterEntry, ApiError>();

  useEffect(() => {
    if (!entryId || entry) form.setFieldsValue(toValues(info, entry, defaults));
  }, [entry, entryId, form, info, defaults]);

  const miscText = Form.useWatch(misc ?? "", form) ?? "";
  const ragText = Form.useWatch(RAG, form) ?? "";
  const ragProblem = info.columns.some((c) => c.field === RAG) ? ragError(ragText) : null;
  const sample = entry?.source_kind === "BAM_0_2_SAMPLE";

  const save = async (values: Values) => {
    setError(null);
    try {
      const payload = toPayload(values);
      const res = await mutateAsync({
        url: entryId ? versionsUrl(info.master_type, entryId) : resource,
        method: "post",
        // a new entry names its project in the body (MasterEntryCreate.project_id); a query string is ignored
        values: entryId || !projectId ? { payload } : { payload, project_id: projectId },
        config: { headers: entryId ? ifMatch(resource, entryId) : {} },
        successNotification: false,
      });
      onSaved(res.data);
    } catch (e) {
      const err = e as ApiError;
      if (isStale(err)) return setStale(true); // never overwrite someone else's version silently
      if (err.statusCode === 422 && err.errors) {
        form.setFields(
          Object.entries(err.errors).map(([path, msgs]) => ({
            name: path.split(".")[1] ?? misc ?? "", // `payload.<field>`; a bare `payload` is the status
            errors: [msgs].flat().map(String),
          })),
        );
        return;
      }
      // A new entry whose id is taken (409 CONFLICT): say so on the id field, not "someone else changed this".
      const id = info.columns[0];
      if (!entryId && err.statusCode === 409 && err.problem?.code === "CONFLICT" && id) {
        const value = String(values[id.field] ?? "").trim();
        form.setFields([
          { name: id.field, errors: [`${id.header} ${value} already exists`.replace(/\s+/g, " ")] },
        ]);
        return;
      }
      setError(err);
    }
  };

  const reload = async () => {
    const fresh = await query.refetch();
    form.setFieldsValue(toValues(info, fresh.data?.data));
    setStale(false);
  };

  return (
    <Drawer
      open
      width={640}
      onClose={onClose}
      title={entry ? `${info.tab} · ${entry.row_label}` : `New ${info.tab} entry`}
      extra={
        <Button
          type="primary"
          loading={mutation.isPending}
          disabled={!!ragProblem}
          onClick={() => form.submit()}
        >
          {entryId ? "Save new version" : "Create"}
        </Button>
      }
    >
      {entryId && query.isLoading ? (
        <LoadingState />
      ) : entryId && query.isError ? (
        <ApiErrorState error={query.error} onRetry={() => query.refetch()} />
      ) : (
        <>
          {entry && (
            <Flex gap={8} align="center" style={{ marginBottom: 16 }}>
              <Tag>{entry.stable_id}</Tag>
              <Meta>version {entry.version}</Meta>
            </Flex>
          )}
          {misc && (
            <Form.Item label="Status" style={{ marginBottom: 20 }}>
              <Tooltip title={sample ? "Sample rows (#1) are always Illustrative" : undefined}>
                <Select<MasterStatus>
                  aria-label="Status"
                  disabled={sample}
                  style={{ width: 220 }}
                  value={sample ? "ILLUSTRATIVE" : statusOf(miscText, misc)}
                  onChange={(s) =>
                    form.setFieldValue(
                      misc,
                      misc === "record_status" ? title(s) : withStatus(miscText, s),
                    )
                  }
                  options={STATUSES.map((s) => ({
                    value: s,
                    label: <Tag color={STATUS_COLOR[s]}>{s}</Tag>,
                  }))}
                />
              </Tooltip>
              <Typography.Paragraph type="secondary" style={{ margin: "6px 0 0", fontSize: 12 }}>
                {misc === "record_status" ? (
                  "Saved as the Status column."
                ) : (
                  <>
                    Saved as <code>Status: …</code> at the end of{" "}
                    {misc === "misc" ? "Misc" : "Misc / Audit"}.
                  </>
                )}
              </Typography.Paragraph>
            </Form.Item>
          )}
          <Form form={form} layout="vertical" onFinish={save} requiredMark={false}>
            {info.columns.map((c) => (
              <Form.Item
                key={c.field}
                name={c.field}
                label={c.header}
                tooltip={c.description || undefined}
                help={c.field === RAG && ragProblem ? ragProblem : undefined}
                validateStatus={c.field === RAG && ragProblem ? "error" : undefined}
                extra={
                  c.field === RAG ? (
                    <Button
                      size="small"
                      type="link"
                      style={{ padding: 0 }}
                      onClick={() => form.setFieldValue(RAG, RAG_TEMPLATE)}
                    >
                      Insert the 7-key template
                    </Button>
                  ) : undefined
                }
              >
                <Input.TextArea
                  aria-label={c.header}
                  autoSize={{ minRows: c.field === RAG ? 6 : 1, maxRows: 12 }}
                  style={c.field === RAG ? { fontFamily: "monospace" } : undefined}
                />
              </Form.Item>
            ))}
          </Form>
          {error && <ApiErrorState error={error} />}
          {stale && <ApiErrorState error={{ statusCode: 412 }} onReload={reload} />}
          {!entryId && (
            <Alert
              type="info"
              showIcon
              message="The row label (e.g. Rule #7) is assigned on save; the stable ID comes from the row."
            />
          )}
        </>
      )}
    </Drawer>
  );
}

// The status a Misc text means, as the server reads it (a trailing `Status: X`, else Proposed).
function statusOf(misc: string, field?: string): MasterStatus {
  const m =
    /(?:^|[\s;])Status:\s*(\S+?)\.?\s*$/i.exec(misc.trim()) ??
    (field === "record_status" ? /^\s*([A-Za-z]+)/.exec(misc) : null); // 0.3: the leading word
  const value = m?.[1]?.toUpperCase();
  return STATUSES.find((s) => s === value) ?? "PROPOSED";
}
