import { forbidden } from "next/navigation";

export const metadata = { title: "Forbidden" };

// Rendered by src/proxy.ts when the signed-in roles cannot use the Admin portal. `forbidden()` makes the
// response a REAL HTTP 403 (a plain rewrite's status is not honoured by the Next runtime). The page holds
// no data: only the fixed text of ./forbidden.tsx is ever sent.
export default function ForbiddenPage(): never {
  forbidden();
}
