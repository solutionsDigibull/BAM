"use client";

// Master documents (TD §9.2, E3.11): context files an Admin attaches to a master. The server scans each
// upload, routes it by its Filetype row's default route and stores it; the Admin can override the route.

import { InboxOutlined, LockOutlined } from "@ant-design/icons";
import { useCustom, useList } from "@refinedev/core";
import {
  Alert,
  Button,
  ConfigProvider,
  Flex,
  List,
  Modal,
  Segmented,
  Select,
  Table,
  Tag,
  Tooltip,
  Typography,
  Upload,
} from "antd";
import { useEffect, useId, useMemo, useRef, useState } from "react";

import {
  ApiErrorState,
  EmptyState,
  GRID_STYLE,
  GRID_THEME,
  head,
  LoadingState,
  Meta,
} from "@/components/ui-kit";
import type { FiletypeInfo, MasterDocumentOut, MasterEntry, MasterType } from "@/contracts";
import { dataProvider, ifMatch, type ApiError } from "@/providers/data-provider";
import { guardPoll } from "@/lib/session-ended";

import {
  DOCUMENT_POLL_MS,
  DOCUMENTS,
  entriesResource,
  FILETYPES_URL,
  isActive,
  MAX_DOCUMENT_BYTES,
  ROUTED_TYPES,
  scanProgressText,
  type ScanError,
  uploadDocument,
  uploadMessage,
} from "./masters-api";
import "./documents-panel.css";

type Routed = (typeof ROUTED_TYPES)[number];
type Filter = "ALL" | Routed;
type Upload = {
  uid: string;
  name: string;
  state: "uploading" | "done" | "error";
  message: string;
  scanId?: string;
  error?: ScanError;
  retry?: () => void;
};
type UploadTask = { file: File & { uid: string }; key: string; scanId?: string; busy: boolean };

const TAB: Record<Routed, string> = {
  ORGANIZATION: "Organization",
  RULES: "Rules",
  AGENTS: "Agents",
  SKILLS: "Skills",
};

const SOURCE: Record<MasterDocumentOut["route_source"], { label: string; color: string }> = {
  DEFAULT_BY_FILETYPE: { label: "By filetype", color: "default" },
  ADMIN_OVERRIDE: { label: "ADMIN_OVERRIDE", color: "purple" },
  CLASSIFIER: { label: "Classifier", color: "cyan" },
};

function ScanChip({ doc }: { doc: MasterDocumentOut }) {
  if (doc.scan_status == null) return <Tag color="processing">Scanning</Tag>;
  if (doc.scan_status === "INFECTED")
    return (
      <Tag color="red" icon={<LockOutlined />}>
        Quarantined
      </Tag>
    );
  if (doc.scan_status === "SCAN_FAILED") return <Tag color="orange">Scan failed</Tag>;
  return <Tag color="green">Clean</Tag>;
}

const PARSE_COLOR = { PENDING: "default", PARSING: "processing", PARSED: "green", FAILED: "red" };

/** `GET /filetypes` lists extensions without the dot ("txt", "tar.gz"); the file picker wants ".txt". */
const dotted = (ext: string) => `.${ext.replace(/^\./, "").toLowerCase()}`;

/** Whether the name ends in one of the dotted extensions, so a compound one (".tar.gz") matches too. */
const covers = (allowed: Set<string>, name: string) =>
  [...allowed].some((ext) => name.toLowerCase().endsWith(ext));

/** Master (and optional entry) for one document; PATCH with If-Match, only once the scan is clean. */
function RouteOverride({ doc, onSaved }: { doc: MasterDocumentOut; onSaved: () => void }) {
  const id = useId();
  const [editing, setEditing] = useState(false);
  const [type, setType] = useState<Routed>(doc.master_type);
  const [entry, setEntry] = useState<string | null>(doc.master_entry_id ?? null);
  const [error, setError] = useState<ApiError | null>(null);
  const [version, setVersion] = useState<Record<string, string> | null>(null);
  const [loading, setLoading] = useState(false);
  const inFlight = useRef(false);
  const load = async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    setEditing(true);
    setLoading(true);
    setError(null);
    setVersion(null);
    try {
      const result = await dataProvider.getOne<MasterDocumentOut>({
        resource: DOCUMENTS,
        id: doc.id,
      });
      const headers = ifMatch(DOCUMENTS, doc.id);
      if (!headers["if-match"])
        throw {
          statusCode: 503,
          message: "The route version is unavailable. Reload the route before saving.",
        };
      if (result.data.scan_status !== "CLEAN")
        throw {
          statusCode: 409,
          message: "This document is no longer clean. Reload the documents list.",
        };
      setType(result.data.master_type);
      setEntry(result.data.master_entry_id ?? null);
      setVersion(headers);
    } catch (e) {
      setError(e as ApiError);
    } finally {
      inFlight.current = false;
      setLoading(false);
    }
  };
  const [saving, setSaving] = useState(false);
  const entries = useList<MasterEntry, ApiError>({
    resource: entriesResource(type as MasterType),
    pagination: { mode: "off" },
    queryOptions: { enabled: editing },
  });
  const clean = doc.scan_status === "CLEAN";

  const trigger = (
    <Tooltip title={clean ? undefined : "Available once the scan is clean"}>
      <Button
        size="small"
        disabled={!clean}
        aria-label={`Change route of ${doc.title}`}
        onClick={() => void load()}
      >
        Change route
      </Button>
    </Tooltip>
  );

  const save = async () => {
    if (inFlight.current || !version || error?.statusCode === 412 || entries.query.isError) return;
    inFlight.current = true;
    setSaving(true);
    setError(null);
    try {
      await dataProvider.update({
        resource: DOCUMENTS,
        id: doc.id,
        variables: { master_type: type, master_entry_id: entry },
        meta: { headers: version },
      });
      setEditing(false);
      onSaved();
    } catch (e) {
      setError(e as ApiError);
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  };

  return (
    <>
      {trigger}
      <Modal
        open={editing}
        title={`Change route of ${doc.title}`}
        footer={null}
        onCancel={() => {
          if (!inFlight.current) setEditing(false);
        }}
        closable={!loading && !saving}
        keyboard={!loading && !saving}
        maskClosable={false}
        destroyOnHidden
      >
        <form
          className="masters-document-route"
          aria-label={`Route for ${doc.title}`}
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <Flex vertical gap={10} style={{ width: "100%" }}>
            <Meta>Scan status: {doc.scan_status}. Only clean documents can be rerouted.</Meta>
            {loading && <Meta>Loading the latest route…</Meta>}
            <label htmlFor={`${id}-master`}>Master</label>
            <Select<Routed>
              id={`${id}-master`}
              disabled={loading || saving || !version}
              size="small"
              aria-label={`Master for ${doc.title}`}
              value={type}
              onChange={(t) => {
                setType(t);
                setEntry(null); // an entry must belong to the chosen master
              }}
              options={ROUTED_TYPES.map((t) => ({ value: t, label: TAB[t] }))}
            />
            <label htmlFor={`${id}-entry`}>Entry (optional)</label>
            <Select<string>
              id={`${id}-entry`}
              disabled={loading || saving || !version || entries.query.isError}
              size="small"
              allowClear
              aria-label={`Entry for ${doc.title}`}
              placeholder="Whole master (no entry)"
              loading={entries.query.isLoading}
              value={entry ?? undefined}
              onChange={(v) => setEntry(v ?? null)}
              options={(entries.result.data ?? []).map((e) => ({
                value: e.id,
                label: `${e.row_label} · ${e.stable_id}`,
              }))}
            />
            <Flex gap={6}>
              <Button
                size="small"
                type="primary"
                htmlType="submit"
                aria-label="Save route"
                loading={saving}
                disabled={
                  loading ||
                  saving ||
                  !version ||
                  entries.query.isError ||
                  error?.statusCode === 412
                }
              >
                Save route
              </Button>
              <Button size="small" disabled={loading || saving} onClick={() => setEditing(false)}>
                Cancel
              </Button>
            </Flex>
            {entries.query.isError && (
              <Alert
                type="error"
                showIcon
                message="Entries could not be loaded"
                action={<Button onClick={() => void entries.query.refetch()}>Retry entries</Button>}
              />
            )}
            {error &&
              (error.statusCode === 401 ? (
                <ApiErrorState error={error} />
              ) : (
                <Alert
                  type="error"
                  showIcon
                  message={
                    error.statusCode === 412
                      ? "The route changed. Your choices are preserved. Reload the route to review the latest saved values before editing again."
                      : (error.problem?.detail ?? error.message)
                  }
                  action={
                    <Button disabled={loading || saving} onClick={() => void load()}>
                      Reload route
                    </Button>
                  }
                />
              ))}
          </Flex>
        </form>
      </Modal>
    </>
  );
}

export function DocumentsPanel() {
  const [filter, setFilter] = useState<Filter>("ALL");
  const [uploads, setUploads] = useState<Upload[]>([]);
  const list = useCustom<{ items: MasterDocumentOut[] }, ApiError>({
    url: DOCUMENTS,
    method: "get",
    config: { query: filter === "ALL" ? undefined : { master_type: filter } },
    queryOptions: {
      refetchInterval: guardPoll((q) =>
        (q.state.data?.data.items ?? []).some((d) => isActive(d)) ? DOCUMENT_POLL_MS : false,
      ),
    },
  });
  const filetypes = useCustom<FiletypeInfo[], ApiError>({ url: FILETYPES_URL, method: "get" });
  const allowed = useMemo(
    () =>
      new Set(
        (Array.isArray(filetypes.result.data) ? filetypes.result.data : []) // `{}` while loading
          .filter((f) => f.mvp_enabled)
          .flatMap((f) => f.extensions.map(dotted)),
      ),
    [filetypes.result.data],
  );
  const docs = list.result.data?.items ?? [];

  const track = (u: Upload) => setUploads((all) => [u, ...all.filter((x) => x.uid !== u.uid)]);
  const live = useRef(new Set<AbortController>());
  const tasks = useRef(new Map<string, UploadTask>());
  useEffect(() => {
    const controllers = live.current;
    return () => controllers.forEach((c) => c.abort()); // leaving the page ends every poll
  }, []);

  const send = async (file: File & { uid: string }) => {
    const base = { uid: file.uid, name: file.name };
    const task = tasks.current.get(file.uid) ?? { file, key: crypto.randomUUID(), busy: false };
    if (task.busy) return;
    // The server is authoritative; these only save a pointless upload.
    if (file.size > MAX_DOCUMENT_BYTES)
      return track({ ...base, state: "error", message: "Larger than 15 MB" });
    if (allowed.size && !covers(allowed, file.name))
      return track({ ...base, state: "error", message: "File type not supported yet" });
    tasks.current.set(file.uid, task);
    task.busy = true;
    track({
      ...base,
      scanId: task.scanId,
      state: "uploading",
      message: task.scanId ? "Reading accepted scan…" : "Sending…",
    });
    const controller = new AbortController();
    live.current.add(controller);
    try {
      const doc = await uploadDocument(file, controller.signal, {
        idempotencyKey: task.key,
        resumeScanId: task.scanId,
        onAccepted: (scanId) => {
          task.scanId = scanId;
        },
        onProgress: (p) =>
          track({ ...base, scanId: task.scanId, state: "uploading", message: scanProgressText(p) }),
      });
      track({
        ...base,
        state: "done",
        message: `Routed to ${TAB[doc.master_type]} (${doc.intent_class})`,
      });
      tasks.current.delete(file.uid);
      void list.query.refetch();
    } catch (e) {
      if (controller.signal.aborted) return; // the page was left
      const failure = e as ScanError;
      const retryable =
        !failure.scanTerminal &&
        (!failure.statusCode ||
          failure.statusCode >= 500 ||
          [408, 429].includes(failure.statusCode));
      track({
        ...base,
        scanId: task.scanId,
        state: "error",
        message: uploadMessage(failure),
        error: failure,
        retry: retryable ? () => void send(task.file) : undefined,
      });
      if (!retryable) tasks.current.delete(file.uid);
    } finally {
      task.busy = false;
      live.current.delete(controller);
    }
  };

  let table;
  if (list.query.isLoading) table = <LoadingState />;
  else if (list.query.isError)
    table = <ApiErrorState error={list.query.error} onRetry={() => list.query.refetch()} />;
  else if (!docs.length)
    table = (
      <EmptyState
        message={
          filter === "ALL"
            ? "No master documents yet. Drop files above to attach them."
            : `No documents routed to ${TAB[filter]} yet.`
        }
      />
    );
  else
    table = (
      <ConfigProvider theme={GRID_THEME}>
        <div
          ref={(element) => {
            const scroll = element?.querySelector<HTMLElement>(".ant-table-content");
            if (scroll) {
              scroll.tabIndex = 0;
              scroll.setAttribute("role", "region");
              scroll.setAttribute("aria-label", "Master documents table");
            }
          }}
        >
          <Table<MasterDocumentOut>
            className="masters-documents-table"
            rowKey="id"
            bordered={false}
            dataSource={docs}
            pagination={docs.length > 20 ? { pageSize: 20, showSizeChanger: false } : false}
            scroll={{ x: 1150 }}
            style={GRID_STYLE}
            columns={[
              {
                title: head("File"),
                key: "title",
                render: (_, d) => (
                  <Typography.Text ellipsis={{ tooltip: d.title }} style={{ maxWidth: 180 }}>
                    {d.title}
                  </Typography.Text>
                ),
              },
              {
                title: head("Filetype"),
                key: "filetype",
                width: 120,
                render: (_, d) => <Meta>{d.filetype_row_label}</Meta>,
              },
              {
                title: head("Suggested route"),
                key: "intent",
                width: 170,
                render: (_, d) => <Meta>{d.intent_class}</Meta>,
              },
              {
                title: head("Master"),
                key: "master",
                width: 210,
                render: (_, d) => (
                  <Flex gap={4} wrap>
                    <Tag color="blue">{TAB[d.master_type]}</Tag>
                    <Tag color={SOURCE[d.route_source].color}>{SOURCE[d.route_source].label}</Tag>
                  </Flex>
                ),
              },
              {
                title: head("Scan"),
                key: "scan",
                width: 110,
                render: (_, d) => <ScanChip doc={d} />,
              },
              {
                title: head("Parse"),
                key: "parse",
                width: 100,
                render: (_, d) => <Tag color={PARSE_COLOR[d.parse_status]}>{d.parse_status}</Tag>,
              },
              {
                title: head("Route"),
                key: "override",
                width: 270,
                render: (_, d) =>
                  d.scan_status === "INFECTED" ? (
                    <Meta>Quarantined · no actions</Meta>
                  ) : (
                    <RouteOverride doc={d} onSaved={() => void list.query.refetch()} />
                  ),
              },
            ]}
          />
        </div>
      </ConfigProvider>
    );

  return (
    <>
      <Flex justify="space-between" align="center" wrap gap={12} style={{ margin: "16px 0" }}>
        <div
          className="masters-document-filters"
          role="region"
          aria-label="Filter master documents"
          tabIndex={0}
        >
          <Segmented<Filter>
            value={filter}
            onChange={setFilter}
            options={[
              { value: "ALL", label: "All masters" },
              ...ROUTED_TYPES.map((t) => ({ value: t, label: TAB[t] })),
            ]}
          />
        </div>
        <Meta>
          {docs.length} document{docs.length === 1 ? "" : "s"}
          {docs.some((d) => isActive(d)) ? " · updating every 5 s" : ""}
        </Meta>
      </Flex>
      <Upload.Dragger
        className="masters-document-drop"
        multiple
        showUploadList={false}
        accept={[...allowed].join(",") || undefined}
        beforeUpload={(file) => {
          void send(file);
          return false; // sent by `send`, not by antd
        }}
      >
        <p className="ant-upload-drag-icon">
          <InboxOutlined />
        </p>
        <p>Drop context files for the masters here, or click to choose them</p>
        <Typography.Text type="secondary">
          At most 15 MB each · scanned for viruses · routed by file type, change the route below
        </Typography.Text>
      </Upload.Dragger>
      {uploads.length > 0 && (
        <List
          size="small"
          style={{ margin: "12px 0" }}
          dataSource={uploads}
          renderItem={(u) => (
            <List.Item style={{ display: "block" }}>
              <Flex vertical gap={8}>
                <Typography.Text strong style={{ overflowWrap: "anywhere" }}>
                  {u.name}
                </Typography.Text>
                {u.error?.statusCode === 401 ? (
                  <ApiErrorState error={u.error} />
                ) : u.state === "error" ? (
                  <Alert
                    type="error"
                    showIcon
                    message={u.message}
                    action={
                      u.retry && (
                        <Button
                          aria-label={`${u.scanId ? "Check scan" : "Retry upload"} for ${u.name}`}
                          onClick={u.retry}
                        >
                          {u.scanId ? "Check scan" : "Retry upload"}
                        </Button>
                      )
                    }
                  />
                ) : (
                  <div role="status">
                    <Meta>{u.message}</Meta>
                  </div>
                )}
                {u.scanId && (
                  <>
                    <Typography.Text
                      copyable={{ text: u.scanId }}
                      style={{ overflowWrap: "anywhere" }}
                    >
                      Operation: {u.scanId}
                    </Typography.Text>
                    {!u.error?.scanTerminal && (
                      <Meta>
                        The accepted scan continues on the server if you leave this page. A status
                        error does not mean the upload failed.
                      </Meta>
                    )}
                  </>
                )}
              </Flex>
            </List.Item>
          )}
        />
      )}
      <div style={{ marginTop: 16 }}>{table}</div>
    </>
  );
}
