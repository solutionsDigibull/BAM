import { test } from "@playwright/test";

import { api, guard, keycloakLogin, USERS } from "./stack";

test.beforeAll(({ baseURL }) => guard(baseURL));

test("setup: grant fde-a1 the admin portal role too (SF-06 dual-role test fixture)", async ({
  browser,
}) => {
  const admin = await (await browser.newContext()).newPage();
  await keycloakLogin(admin, "admin", USERS.adminA);
  await admin.waitForURL("**/admin/projects");

  const users = await api<{ items: { id: string; email: string | null; row_version: number }[] }>(
    admin,
    "GET",
    "/admin/users?limit=100",
  );
  const fde = users.items.find((u) => u.email?.startsWith(`${USERS.fdeA}@`));
  if (!fde) throw new Error(`${USERS.fdeA} has no user row yet`);
  console.log("FDE_USER", JSON.stringify(fde));

  const res = await admin.request.fetch(
    `${new URL(admin.url()).origin}/api/proxy/api/v1/admin/users/${fde.id}`,
    {
      method: "PATCH",
      headers: {
        origin: new URL(admin.url()).origin,
        "content-type": "application/json",
        "if-match": `"${fde.row_version}"`,
      },
      data: JSON.stringify({ roles: ["sbam-fde", "sbam-admin"] }),
    },
  );
  console.log("PATCH_STATUS", res.status());
  console.log("PATCH_BODY", await res.text());
});
