/** What differs between the Admin and the FDE sign-in. */

export const ERRORS: Record<string, string> = {
  // There is one neutral login (M8) and no portal to pick; this is an account whose verified roles open no workspace.
  WrongPortal: "This account is not authorised for the selected sign-in. Choose the other mode (Admin or FDE), or ask your Admin for access.",
  NoRole: "This account has no SBAM role. Ask your Admin for access.",
  Configuration: "Sign-in is unavailable, try again later.", // Keycloak unreachable
  UsernameRequired: "Username or email is required.", // the server's check, when the form was sent without JS
  UsernameTooLong: "Username or email is too long.", // the server's check (#1158), past the field's maxlength
};

// BUG-01 (#1109): Keycloak is never asked for an empty username.
export const USERNAME_REQUIRED = "Username or email is required";

// DIG-10 (#1444): the field's maxlength cuts a long paste silently; this says the rest was dropped.
export const usernameCutOff = (max: number) =>
  `${ERRORS.UsernameTooLong} Only the first ${max} characters were kept.`;

// Development sign-in per portal (SBAM_DEV_AUTH=1, Keycloak off).
export const PORTALS = {
  admin: {
    dev: [
      { roles: "sbam-admin", label: "Sign in as Admin" },
      { roles: "super-admin", label: "Sign in as Super-admin" },
    ],
    other: { href: "/login-fde", label: "FDE? Use the FDE login" },
    panel: "Admin workspace highlights",
  },
  fde: {
    dev: [
      { roles: "sbam-fde", label: "Sign in as FDE" },
      { roles: "sbam-admin,sbam-fde", label: "Sign in as Admin + FDE" },
    ],
    other: { href: "/login-admin", label: "Admin? Use the Admin login" },
    panel: "FDE workspace highlights",
  },
} as const;

export type LoginPortal = keyof typeof PORTALS;
