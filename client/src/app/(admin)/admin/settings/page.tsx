import { getSession } from "@/lib/session";

import { SettingsScreen } from "./settings-screen";

export const metadata = { title: "System Settings" };

export default async function SettingsPage() {
  const session = await getSession();
  return (
    <SettingsScreen
      showSmtp={session?.roles.includes("super-admin") ?? false}
      callerEmail={session?.user}
    />
  );
}
