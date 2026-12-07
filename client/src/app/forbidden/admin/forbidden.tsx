import { Button } from "antd";
import Link from "next/link";

import { Forbidden } from "@/components/ui-kit";

export default function ForbiddenBoundary() {
  return (
    <Forbidden
      hint="The Admin portal needs the sbam-admin role."
      extra={
        <Link href="/projects">
          <Button type="primary">Go to the FDE portal</Button>
        </Link>
      }
    />
  );
}
