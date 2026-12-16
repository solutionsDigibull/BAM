"use client";

import { BellOutlined } from "@ant-design/icons";
import { Badge, Button } from "antd";

// The inbox drawer and live count arrive with the notifications API (TD §8.13).
export function NotificationBell({
  count = 0,
  partial = false,
  onOpen,
}: {
  count?: number;
  partial?: boolean;
  onOpen?: () => void;
}) {
  return (
    <Badge count={count} size="small" overflowCount={99}>
      <Button
        type="text"
        shape="circle"
        aria-label={`Notifications (${count} unread${partial ? " loaded" : ""})`}
        icon={<BellOutlined style={{ fontSize: 18 }} />}
        onClick={onOpen}
      />
    </Badge>
  );
}
