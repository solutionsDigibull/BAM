import { workspaceHint } from "@/lib/login-routing";
import { devAuthEnabled, keycloakEnabled } from "@/lib/session";

import { BullmLogin } from "../_login/bullm-login";
import { failureReference } from "../failure";

export const metadata = { title: "Sign in" };

/**
 * The one customer sign-in (M8): FDE and Tenant Administrators use this page. It is neutral: no
 * "which portal are you" choice. `workspace` is only the hint of which Keycloak client to start
 * with; the verified roles decide what the account may enter (and continue it automatically).
 */
export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ error?: string; callbackUrl?: string; workspace?: string }>;
}) {
  const { error, callbackUrl, workspace } = await searchParams;
  const hint = workspaceHint(workspace);
  return (
    <BullmLogin
      portal={hint}
      neutral
      enabled={devAuthEnabled()}
      keycloak={keycloakEnabled()}
      error={error}
      reference={failureReference(hint, error)}
      callbackUrl={callbackUrl}
    />
  );
}
