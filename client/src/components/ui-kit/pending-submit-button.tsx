"use client";

import { Button, type ButtonProps } from "antd";
import { useFormStatus } from "react-dom";

/** Server-action forms keep one in-flight submission, including authentication redirects. */
export function PendingSubmitButton({ children, disabled, ...props }: ButtonProps) {
  const { pending } = useFormStatus();
  return (
    <Button
      {...props}
      htmlType="submit"
      disabled={disabled || pending}
      loading={pending}
      aria-busy={pending}
      aria-label={props["aria-label"] ?? (typeof children === "string" ? children : undefined)}
    >
      {children}
    </Button>
  );
}
