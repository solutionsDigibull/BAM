/** Real Auth.js callback processing; synthetic discovery, no IdP/network/user credentials. */
import { createRequire } from "node:module";
import { dirname } from "node:path";
import { pathToFileURL } from "node:url";
import { webcrypto } from "node:crypto";
import Keycloak from "next-auth/providers/keycloak";
import { NextRequest } from "next/server";
import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => vi.unstubAllGlobals());

describe("OIDC callback is bound to the initiating browser", () => {
  it.each(["keycloak-fde", "keycloak-admin"])(
    "a copied %s callback without browser check cookies cannot create a session",
    async (id) => {
      const outbound = vi.fn<typeof fetch>(async (input) => {
        const url = input instanceof Request ? input.url : String(input);
        if (!url.endsWith("/.well-known/openid-configuration"))
          throw new Error("unexpected synthetic provider request");
        return Response.json({
          issuer: "https://idp.example/realms/fixture",
          authorization_endpoint: "https://idp.example/auth",
          token_endpoint: "https://idp.example/token",
          userinfo_endpoint: "https://idp.example/userinfo",
          jwks_uri: "https://idp.example/certs",
          response_types_supported: ["code"],
          subject_types_supported: ["public"],
          id_token_signing_alg_values_supported: ["RS256"],
        });
      });
      const errors = vi.fn();
      const resolve = createRequire(import.meta.url).resolve;
      const { Auth, customFetch } = await import(
        pathToFileURL(resolve("@auth/core", { paths: [dirname(resolve("next-auth"))] })).href
      );
      vi.stubGlobal("crypto", webcrypto);
      const config = {
        basePath: "/api/auth",
        secret: "synthetic-test-only-auth-secret-fixture",
        trustHost: true,
        providers: [
          Keycloak({
            id,
            issuer: "https://idp.example/realms/fixture",
            clientId: id,
            clientSecret: "",
            client: { token_endpoint_auth_method: "none" },
            checks: ["pkce", "state", "nonce"],
            [customFetch]: outbound,
          }),
        ],
        logger: { error: errors },
      };
      const response = await Auth(
        new NextRequest(
          `https://app.example/api/auth/callback/${id}?code=synthetic-copied-code&state=synthetic-copied-state`,
        ),
        config,
      );
      expect(response.status).toBe(302);
      expect(response.headers.get("location")).toContain("error=");
      expect(response.headers.get("set-cookie") ?? "").not.toMatch(
        /(?:^|[,;]\s*)(?:__Secure-)?authjs\.session-token=[^;]/,
      );
      expect(errors).toHaveBeenCalled();
      expect(errors.mock.calls[0]?.[0]).toMatchObject({ type: "InvalidCheck" });
      expect(
        outbound.mock.calls.every(([input]) =>
          (input instanceof Request ? input.url : String(input)).endsWith(
            "/.well-known/openid-configuration",
          ),
        ),
      ).toBe(true);
    },
  );
});
