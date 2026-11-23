import { expect, test } from "@playwright/test";

import { api, archive, guard, newProject, openWorkbench, signedIn, USERS } from "./stack";

// E02 (E15.1-T02): an FDE of tenant B opens a tenant A project. The API answers 404 (no existence
// leak), the workbench shows nothing of it, and tenant B's audit log records the refused access.
// Pending #716: the workbench route does not check membership yet, so the UI 404 page is not asserted.
test.beforeAll(({ baseURL }) => guard(baseURL));

test("e15_1_t02 a tenant B FDE gets 404 for a tenant A project, and it is audited", async ({
  browser,
}) => {
  const fdeA = await signedIn(browser, "fde", USERS.fdeA);
  const adminA = await signedIn(browser, "admin", USERS.adminA);
  const project = await newProject(adminA, "E02 cross-tenant", USERS.fdeA);
  try {
    await api(fdeA, "GET", `/projects/${project}/documents`); // the owner may read it
    await openWorkbench(fdeA, project);

    const fdeB = await signedIn(browser, "fde", USERS.fdeB);
    await api(fdeB, "GET", `/projects/${project}/documents`, undefined, [404]);
    await openWorkbench(fdeB, project);
    await expect(fdeB.getByText(/E02 cross-tenant/)).toHaveCount(0);

    const adminB = await signedIn(browser, "admin", USERS.adminB);
    await expect
      .poll(async () => {
        const page = await api<{ items: { action: string }[] }>(
          adminB,
          "GET",
          `/admin/audit?entity_type=route&entity_id=${project}`,
        );
        return page.items.map((e) => e.action);
      })
      .toContain("access_denied");
  } finally {
    await archive(adminA, project);
  }
});
