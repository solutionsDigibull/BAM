// Refine auth provider (E1.14). Sign-in, sign-out and portal guards live server-side (Auth.js +
// src/proxy.ts); this only tells Refine what to do when an API call comes back 401.
import type { AuthProvider } from "@refinedev/core";

import { endSession, loginPath } from "@/lib/session-ended";

export const authProvider: AuthProvider = {
  login: async () => ({ success: false, redirectTo: loginPath() }),
  // Sign-out is the shell's server action (clears the Auth.js and dev cookies); nothing calls this.
  logout: async () => ({ success: false, redirectTo: loginPath() }),
  // ponytail: server guards are authoritative; the client never decides who is signed in.
  check: async () => ({ authenticated: true }),
  onError: async (error: { statusCode?: number; authChallenge?: string }) => {
    if (
      error?.statusCode !== 401 ||
      error.authChallenge?.includes("insufficient_user_authentication")
    )
      return {};
    // An API route must be a full navigation, not a Next router fetch that could follow the IdP through CORS.
    endSession();
    return { error: error as never };
  },
};
