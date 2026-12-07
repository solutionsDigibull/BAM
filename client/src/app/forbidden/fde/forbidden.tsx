import { Button } from "antd";
import Link from "next/link";

import { Forbidden } from "@/components/ui-kit";

export default function ForbiddenBoundary() {
  return (
    <Forbidden
      hint="The FDE portal needs the sbam-fde role."
      extra={
        <Link href="/admin/projects">
          <Button type="primary">Go to the Admin portal</Button>
        </Link>
      }
    />
  );
}
