import { notFound } from "next/navigation";

import { MastersScreen } from "../../masters-screen";
import { isMasterSlug, MASTERS } from "../../masters-api";

type Params = { params: Promise<{ master: string }> };

export async function generateMetadata({ params }: Params) {
  const { master } = await params;
  return { title: `Masters: ${isMasterSlug(master) ? MASTERS[master] : "Not found"}` };
}

// Admin-only: (admin)/layout.tsx renders Forbidden for non-admins before this page (or its requests) runs.
export default async function TenantMasterPage({ params }: Params) {
  const { master } = await params;
  if (!isMasterSlug(master)) notFound();
  return <MastersScreen master={master} />;
}
