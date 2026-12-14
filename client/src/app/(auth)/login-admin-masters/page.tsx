import { redirect } from "next/navigation";

import { legacyLoginTarget } from "@/lib/login-routing";

export const metadata = { title: "Sign in" };

/** Legacy route (M8): the single customer sign-in is /login; error and return URL are kept. */
export default async function LegacyLogin({
  searchParams,
}: {
  searchParams: Promise<{ error?: string; callbackUrl?: string }>;
}) {
  redirect(legacyLoginTarget("admin-masters", await searchParams));
}
