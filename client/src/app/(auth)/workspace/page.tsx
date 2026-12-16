import { LoginFrame } from "../_login/bullm-login";
import { PORTALS } from "../_login/portals";
import { WorkspacePicker } from "./workspace-picker";

export const metadata = { title: "Choose a workspace" };

/**
 * The step after Keycloak returns, inside the same card as the sign-in (no separate page look). The server-side
 * resolution is unchanged: no tenant is refused, exactly one is selected automatically, several are shown here.
 */
export default function WorkspacePage() {
  return (
    <LoginFrame panel={PORTALS.fde.panel}>
      <WorkspacePicker />
    </LoginFrame>
  );
}
