import { Alert, type AlertProps } from "antd";

const TONE = { info: "info", success: "ok", warning: "warn", error: "err" } as const;

/** An antd Alert marked as a Workbench banner (.banner.tone-*); the admin portal styles it (#972). */
export function Banner({ type = "info", className, ...props }: AlertProps) {
  return (
    <Alert
      showIcon
      {...props}
      type={type}
      className={["banner", `tone-${TONE[type]}`, className].filter(Boolean).join(" ")}
    />
  );
}
