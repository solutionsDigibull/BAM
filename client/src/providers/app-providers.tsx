"use client";

import "@ant-design/v5-patch-for-react-19";

import { Refine } from "@refinedev/core";
import routerProvider from "@refinedev/nextjs-router";
import { App, ConfigProvider, type ThemeConfig } from "antd";
import { Suspense, type ReactNode } from "react";

import { authProvider } from "./auth-provider";
import { BrowserStateScopeProvider } from "./browser-state-scope";
import { dataProvider } from "./data-provider";

const theme: ThemeConfig = {
  token: {
    colorPrimary: "#4f46e5",
    borderRadius: 8,
    fontFamily:
      "Inter, ui-sans-serif, system-ui, -apple-system, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif",
  },
  components: {
    Layout: { headerBg: "#ffffff", siderBg: "#0f172a", bodyBg: "#f6f7fb" },
    Menu: { darkItemBg: "#0f172a", darkSubMenuItemBg: "#0f172a" },
  },
};

export function AppProviders({
  children,
  browserStateScope = null,
}: {
  children: ReactNode;
  browserStateScope?: string | null;
}) {
  return (
    <BrowserStateScopeProvider scope={browserStateScope}>
      <ConfigProvider theme={theme}>
        <App>
          {/* nextjs-router reads useSearchParams(), which needs a Suspense boundary to prerender. */}
          <Suspense>
            <Refine
              routerProvider={routerProvider}
              dataProvider={dataProvider}
              authProvider={authProvider}
              options={{
                disableTelemetry: true,
                reactQuery: {
                  clientConfig: {
                    defaultOptions: {
                      queries: {
                        retry: (attempt, error) => {
                          const status = (error as { statusCode?: number })?.statusCode;
                          return (!status || status >= 500) && attempt < 3;
                        },
                      },
                    },
                  },
                },
              }}
            >
              {children}
            </Refine>
          </Suspense>
        </App>
      </ConfigProvider>
    </BrowserStateScopeProvider>
  );
}
