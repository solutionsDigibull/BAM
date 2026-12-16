"use client";

import { InboxOutlined } from "@ant-design/icons";
import { Alert, Button, Flex, Modal, Steps, Table, Tag, Typography, Upload } from "antd";
import { useEffect, useRef, useState } from "react";

import { verifyAdminMasters } from "@/app/(auth)/actions";
import { ApiErrorState, head, Meta, PendingSubmitButton } from "@/components/ui-kit";
import type { ImportReport, ImportRowError, StructureDiff } from "@/contracts";
import type { ApiError } from "@/providers/data-provider";
import "./import-wizard.css";

import {
  importWorkbook,
  scanProgressText,
  workbookProblem,
  type ScanProgress,
  type ScanError,
} from "./masters-api";

const DIFF_COLOR: Record<StructureDiff["kind"], string> = {
  renamed: "orange",
  added: "blue",
  removed: "red",
  reordered: "purple",
};

const errorCount = (r: ImportReport) => r.tabs.reduce((n, t) => n + (t.errors?.length ?? 0), 0);

/** The 422 STRUCTURE_MISMATCH diff, verbatim from the server; such a workbook can't be applied. */
function StructureDiffTable({ error }: { error: ApiError }) {
  const diffs = (error.problem?.errors ?? []).flatMap((e, i) =>
    e.diff ? [{ key: i, path: e.path, message: e.message, ...e.diff }] : [],
  );
  return (
    <>
      <Alert
        type="error"
        showIcon
        message={error.problem?.title ?? "The workbook does not have the Masters 0.3 structure"}
        description={error.problem?.detail}
        style={{ marginBottom: 12 }}
      />
      <div
        className="masters-import-table"
        role="region"
        aria-label="Workbook structure differences"
        tabIndex={0}
      >
        <Table
          size="small"
          pagination={false}
          dataSource={diffs}
          columns={[
            { title: head("Tab"), dataIndex: "tab", key: "tab", width: 110 },
            {
              title: head("Expected"),
              key: "expected",
              render: (_, d) => d.expected ?? <Meta>—</Meta>,
            },
            { title: head("Actual"), key: "actual", render: (_, d) => d.actual ?? <Meta>—</Meta> },
            {
              title: head("Change"),
              key: "kind",
              width: 110,
              render: (_, d) => <Tag color={DIFF_COLOR[d.kind]}>{d.kind}</Tag>,
            },
          ]}
        />
      </div>
    </>
  );
}

/** Any other refusal (413, 415, 403 FILETYPE_FROZEN, 422 MALWARE / ARCHIVE_LIMIT, 503): the server's words. */
function Refused({ error }: { error: ApiError }) {
  if (!error.problem?.title) return <ApiErrorState error={error} />;
  const details = (error.problem.errors ?? []).map((e) => e.message);
  return (
    <Alert
      type="error"
      showIcon
      message={error.problem.title}
      description={
        <>
          {error.problem.detail}
          {details.length > 0 && (
            <ul style={{ margin: "6px 0 0", paddingLeft: 20 }}>
              {details.map((m, i) => (
                <li key={i}>{m}</li>
              ))}
            </ul>
          )}
        </>
      }
    />
  );
}

function Preview({ report }: { report: ImportReport }) {
  const rowErrors: (ImportRowError & { key: number })[] = report.tabs
    .flatMap((t) => t.errors ?? [])
    .map((e, key) => ({ ...e, key }));
  return (
    <>
      <div
        className="masters-import-table"
        role="region"
        aria-label="Workbook preview"
        tabIndex={0}
      >
        <Table
          size="small"
          pagination={false}
          rowKey="name"
          dataSource={report.tabs}
          columns={[
            { title: head("Tab"), dataIndex: "name", key: "name" },
            ...(["created", "updated", "unchanged", "missing"] as const).map((k) => ({
              title: head(k),
              key: k,
              render: (_: unknown, t: ImportReport["tabs"][number]) => t[k] ?? 0,
            })),
            {
              title: head("Errors"),
              key: "errors",
              render: (_, t) =>
                t.errors?.length ? <Tag color="red">{t.errors.length}</Tag> : <Meta>0</Meta>,
            },
          ]}
        />
      </div>
      <Meta>
        &quot;Missing&quot; entries are kept: the import never deletes. File{" "}
        {report.sha256.slice(0, 19)}…
      </Meta>
      {rowErrors.length > 0 && (
        <div
          className="masters-import-table"
          role="region"
          aria-label="Workbook row errors"
          tabIndex={0}
        >
          <Table
            size="small"
            style={{ marginTop: 16 }}
            pagination={rowErrors.length > 10 ? { pageSize: 10 } : false}
            dataSource={rowErrors}
            columns={[
              { title: head("Tab"), dataIndex: "tab", key: "tab", width: 110 },
              { title: head("Row"), key: "row", width: 70, render: (_, e) => e.row ?? "—" },
              {
                title: head("Column"),
                key: "column",
                width: 160,
                render: (_, e) => e.column ?? "—",
              },
              { title: head("Problem"), dataIndex: "message", key: "message" },
            ]}
          />
        </div>
      )}
    </>
  );
}

/** Import (TD §9.2): validate-only first, a preview of what would change, then apply = upsert. */
export function ImportWizard({
  onClose,
  onApplied,
  projectId,
}: {
  onClose: () => void;
  onApplied: (report: ImportReport) => void;
  projectId?: string;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [pickProblem, setPickProblem] = useState<string | null>(null);
  const [report, setReport] = useState<ImportReport | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState<ScanProgress | null>(null);
  const [scan, setScan] = useState<{ id: string; mode: "validate-only" | "upsert" } | null>(null);
  const [attempt, setAttempt] = useState<"validate-only" | "upsert">("validate-only");
  const inFlight = useRef(false);
  const keys = useRef<Partial<Record<"validate-only" | "upsert", string>>>({});
  const stop = useRef<AbortController | null>(null);
  useEffect(() => () => stop.current?.abort(), []); // closing the wizard ends the poll

  const run = async (mode: "validate-only" | "upsert") => {
    if (!file || inFlight.current || (scan && scan.mode !== mode)) return;
    inFlight.current = true;
    setAttempt(mode);
    keys.current[mode] ??= crypto.randomUUID();
    const controller = new AbortController();
    stop.current = controller;
    setBusy(true);
    setError(null);
    setProgress(null);
    try {
      const result = await importWorkbook(file, mode, projectId, {
        signal: controller.signal,
        onProgress: setProgress,
        idempotencyKey: keys.current[mode],
        resumeScanId: scan?.id,
        onAccepted: (id) => setScan({ id, mode }),
      });
      setScan(null);
      delete keys.current[mode];
      if (mode === "upsert" && result.applied) return onApplied(result);
      setReport(result); // a validation, or an upsert that met row errors after all
    } catch (e) {
      if (controller.signal.aborted) return; // the wizard was closed: nothing to show
      const failure = e as ScanError;
      if (failure.scanTerminal) {
        setScan(null);
        delete keys.current[mode];
      }
      if (
        failure.scanTerminal ||
        (failure.statusCode >= 400 &&
          failure.statusCode < 500 &&
          ![408, 429].includes(failure.statusCode))
      )
        setReport(null);
      setError(failure);
    } finally {
      inFlight.current = false;
      if (!controller.signal.aborted) {
        setBusy(false);
        setProgress(null);
      }
    }
  };

  const mismatch = error?.problem?.code === "STRUCTURE_MISMATCH";
  const errors = report ? errorCount(report) : 0;
  const applying = busy && attempt === "upsert";
  const step = applying || scan?.mode === "upsert" ? 2 : report || error ? 1 : 0;
  const close = () => {
    if (!applying) onClose();
  };
  const retryable =
    !!error &&
    (!error.statusCode || error.statusCode >= 500 || [408, 429].includes(error.statusCode));
  const verify =
    error?.statusCode === 401 && error.authChallenge?.includes("insufficient_user_authentication");
  return (
    <Modal
      open
      width={820}
      title="Import the masters workbook"
      className="masters-import-dialog"
      onCancel={close}
      closable={!applying}
      keyboard={!applying}
      maskClosable={false}
      footer={
        <Flex justify="space-between" gap={8} wrap className="masters-import-footer">
          <Button onClick={close} disabled={applying}>
            Cancel
          </Button>
          {step === 0 ? (
            <Button
              type="primary"
              disabled={!file || busy}
              loading={busy}
              aria-label="Validate"
              aria-busy={busy}
              onClick={() => run("validate-only")}
            >
              Validate
            </Button>
          ) : (
            <Flex gap={8} wrap>
              <Button
                disabled={busy || !!scan}
                onClick={() => {
                  setReport(null);
                  setError(null);
                  keys.current = {};
                }}
              >
                Choose another file
              </Button>
              {scan && error && error.statusCode !== 401 ? (
                <Button
                  type="primary"
                  loading={busy}
                  aria-label="Retry status"
                  aria-busy={busy}
                  disabled={busy}
                  onClick={() => run(scan.mode)}
                >
                  Retry status
                </Button>
              ) : retryable && !report ? (
                <Button
                  type="primary"
                  loading={busy}
                  aria-label="Retry validation"
                  aria-busy={busy}
                  disabled={busy}
                  onClick={() => run(attempt)}
                >
                  Retry validation
                </Button>
              ) : (
                <Button
                  type="primary"
                  loading={busy}
                  aria-label="Apply"
                  aria-busy={busy}
                  disabled={busy || !report || errors > 0 || error?.statusCode === 401}
                  onClick={() => run("upsert")}
                >
                  Apply
                </Button>
              )}
            </Flex>
          )}
        </Flex>
      }
    >
      <Steps
        size="small"
        current={step}
        style={{ margin: "8px 0 20px" }}
        items={[{ title: "Choose file" }, { title: "Validate and preview" }, { title: "Apply" }]}
      />
      {busy && (
        <Alert
          type="info"
          showIcon
          role="status"
          style={{ marginBottom: 12 }}
          message={
            progress
              ? scanProgressText(progress)
              : scan
                ? "Checking the accepted operation…"
                : "Sending the workbook…"
          }
        />
      )}
      {step === 0 && (
        <>
          <Upload.Dragger
            disabled={busy}
            accept=".xlsx"
            maxCount={1}
            beforeUpload={(f) => {
              const problem = workbookProblem(f);
              setPickProblem(problem);
              setFile(problem ? null : f);
              keys.current = {};
              return false; // nothing is sent until Validate
            }}
            onRemove={() => setFile(null)}
            fileList={file ? [{ uid: "1", name: file.name, status: "done" }] : []}
          >
            <p className="ant-upload-drag-icon">
              <InboxOutlined />
            </p>
            <p>Drop the Masters 0.3 workbook here, or click to choose it</p>
            <Typography.Text type="secondary">
              .xlsx · at most 15 MB · scanned for viruses
            </Typography.Text>
          </Upload.Dragger>
          {pickProblem && (
            <Alert type="error" showIcon message={pickProblem} style={{ marginTop: 12 }} />
          )}
        </>
      )}
      {scan && (
        <Typography.Paragraph type="secondary">
          Operation reference: <Typography.Text copyable>{scan.id}</Typography.Text>. The job
          continues on the server if you close this dialog. A status error does not mean the import
          failed.
        </Typography.Paragraph>
      )}
      {error?.statusCode === 401 ? (
        <Alert
          className="masters-auth-recovery"
          type="warning"
          showIcon
          message={verify ? "Verify your sign-in" : "Your session has ended"}
          description={
            verify
              ? "Importing needs a recent multi-factor sign-in. Verify, then choose your workbook again. Any accepted job continues on the server."
              : "Sign in again to continue. Any accepted job continues on the server."
          }
          action={
            verify ? (
              <form action={verifyAdminMasters}>
                <input
                  type="hidden"
                  name="returnTo"
                  value={
                    typeof window === "undefined" ? "/admin/masters" : window.location.pathname
                  }
                />
                <PendingSubmitButton>Verify sign-in</PendingSubmitButton>
              </form>
            ) : (
              <Button href="/api/session/end">Sign in again</Button>
            )
          }
        />
      ) : (
        error && (mismatch ? <StructureDiffTable error={error} /> : <Refused error={error} />)
      )}
      {report && (
        <>
          {errors > 0 ? (
            <Alert
              type="error"
              showIcon
              style={{ marginBottom: 12 }}
              message={`${errors} row error${errors > 1 ? "s" : ""}: fix the workbook and validate again. Nothing was imported.`}
            />
          ) : (
            <Alert
              type="success"
              showIcon
              style={{ marginBottom: 12 }}
              message={
                applying
                  ? "Validation passed. Applying the workbook…"
                  : "The workbook is valid. Apply writes the created and updated entries."
              }
            />
          )}
          <Preview report={report} />
        </>
      )}
    </Modal>
  );
}
