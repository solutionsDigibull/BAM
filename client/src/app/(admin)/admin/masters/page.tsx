import { redirect } from "next/navigation";

// Admin Masters opens straight into the tenant masters, Organisations first, like the UI team's
// BuLLM Masters (#1354). Project masters are hidden from the UI (their routes still exist).
export default function MastersHomePage() {
  redirect("/admin/masters/tenant/organization");
}
