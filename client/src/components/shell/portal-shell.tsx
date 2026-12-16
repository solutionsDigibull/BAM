"use client";

import { MenuOutlined } from "@ant-design/icons";
import {
  IconChevronRight,
  IconDatabase,
  IconFolders,
  IconMail,
  IconMenu2,
  IconMoon,
  IconPackages,
  IconHistory,
  IconFileDescription,
  IconActivityHeartbeat,
  IconReceipt,
  IconChecklist,
  IconRoute,
  IconPlugConnected,
  IconSearch,
  IconSettings,
  IconSun,
  IconUsers,
} from "@tabler/icons-react";
import { Button, ConfigProvider, Layout, Menu, theme as antdTheme, type ThemeConfig } from "antd";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  Fragment,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type PointerEvent,
  type ReactNode,
} from "react";

import { signOut, signOutEverywhere, switchPortal } from "@/app/(auth)/actions";
import { NotificationCenter } from "@/components/ui-kit";

import { setAdminTheme, useAdminTheme } from "./admin-theme";
import logoDark from "./assets/bullm-logo-dark.png";
import logoLight from "./assets/bullm-logo-light.png";
import { clearTenantScopedBrowserState } from "@/lib/tenant-workspace";

import { ModeToggle } from "./mode-toggle";
import { NavSlot, type NavSlotValue } from "./nav-slot";
import { activeHref, adminMode, MASTERS_NAV, type NavItem } from "./nav";
import "./bullm-tokens.css";
import "./portal-shell.css";
import "./admin-antd.css";

// The switch signs in again through the other portal's Keycloak client (#927): its token is the only one that portal's API accepts.
const PORTAL = {
  admin: { name: "Admin", other: { portal: "fde", label: "FDE portal" } },
  fde: { name: "FDE", other: { portal: "admin", label: "Admin portal" } },
} as const;

// The FDE portal keeps the approved #785 look until #716 removes this shell: white sider and header, BuLLM blue.
const FDE_THEME: ThemeConfig = {
  algorithm: antdTheme.defaultAlgorithm,
  token: { colorPrimary: "#006c99" },
  components: {
    // a theme="light" Sider reads lightSiderBg, not siderBg
    Layout: { headerBg: "#ffffff", lightSiderBg: "#ffffff", bodyBg: "#f6f8fb", headerHeight: 64 },
    Menu: {
      itemBg: "#ffffff",
      itemHeight: 41,
      itemBorderRadius: 8,
      itemMarginInline: 0,
      itemSelectedBg: "#f2f9fd",
      itemSelectedColor: "#006c99",
      activeBarBorderWidth: 0,
    },
  },
};

// The Workbench tokens (bullm-tokens.css) as the concrete colours antd needs, after
// app/(workbench)/projects/[projectId]/workbench/host-theme.tsx: antd derives shades, so no CSS variables here.
const BRIDGE = {
  light: {
    colorPrimary: "#006c99",
    colorBgLayout: "#F3F6FB",
    colorBorder: "#DCE3EE",
    colorText: "#0F1B2D",
    colorTextSecondary: "#55667F",
    colorTextDescription: "#55667F",
    colorTextPlaceholder: "#55667F",
    colorTextDisabled: "#55667F",
  },
  dark: {
    colorPrimary: "#5B83F2",
    colorBgBase: "#0B1526",
    colorBgLayout: "#0B1526",
    colorBgContainer: "#101E32",
    colorBgElevated: "#142540",
    colorBorder: "#22395C",
    colorBorderSecondary: "#22395C",
    colorText: "#E6EDF7",
    colorTextSecondary: "#93A6C2",
    colorTextPlaceholder: "#93A6C2",
    colorTextDisabled: "#93A6C2",
  },
};

export function adminTheme(dark: boolean, font?: string): ThemeConfig {
  return {
    algorithm: dark ? antdTheme.darkAlgorithm : antdTheme.defaultAlgorithm,
    token: {
      ...BRIDGE[dark ? "dark" : "light"],
      borderRadius: 8,
      ...(font && { fontFamily: font }),
    },
  };
}

const ICONS: Record<string, typeof IconFolders> = {
  "/admin/projects": IconFolders,
  "/admin/settings": IconSettings,
  "/admin/users": IconUsers,
  "/admin/invitations": IconMail,
  "/admin/models": IconRoute,
  "/admin/registry": IconPackages,
  "/admin/activity": IconHistory,
  "/admin/filetypes": IconFileDescription,
  "/admin/observability": IconActivityHeartbeat,
  "/admin/evals": IconChecklist,
  "/admin/integrations": IconPlugConnected,
  "/admin/licenses": IconReceipt,
  "/admin/masters": IconFolders,
  "/admin/masters/tenant": IconDatabase,
};

// NAVIGATE width in % of the body, per browser. Storage can be missing or throw: then the default applies.
const PANE_KEY = "sbam-admin-pane-v1";
const PANE = { min: 12, max: 45, initial: 20 };
const clampPane = (n: number) => Math.min(PANE.max, Math.max(PANE.min, n));
function readPane(): number {
  try {
    const n = Number(window.localStorage.getItem(PANE_KEY));
    if (n) return clampPane(n);
  } catch {
    // storage unavailable
  }
  return PANE.initial;
}
const noSubscribe = () => () => {};

// Phone widths (portal-shell.css 640px): the Admin | Admin Masters switch moves from the top bar into NAVIGATE.
const PHONE = "(max-width: 640px)";
const onPhoneChange = (cb: () => void) => {
  const m = window.matchMedia(PHONE);
  m.addEventListener("change", cb);
  return () => m.removeEventListener("change", cb);
};
const isPhone = () => window.matchMedia(PHONE).matches;

type ShellProps = {
  portal: keyof typeof PORTAL;
  nav: NavItem[];
  canSwitch: boolean;
  /** Who is signed in (email or name), for the account menu. */
  user?: string;
  /** The admin portal's font stack (Inter, loaded by app/(admin)/layout.tsx). */
  font?: string;
  children: ReactNode;
};

/** The admin portal gets the Workbench frame (#972); the FDE portal keeps the antd layout until #716. */
export function PortalShell(props: ShellProps) {
  return props.portal === "admin" ? <AdminFrame {...props} /> : <FdeShell {...props} />;
}

function FdeShell({ portal, nav, canSwitch, user, children }: ShellProps) {
  const pathname = usePathname();
  const selected = activeHref(nav, pathname);
  const { name, other } = PORTAL[portal];
  // Below the lg breakpoint the sider hides; antd's own trigger is an unlabelled span, so use a real button.
  const [collapsed, setCollapsed] = useState(false);
  const [narrow, setNarrow] = useState(false);
  const title = nav.find((i) => i.href === selected)?.label ?? name;

  return (
    <ConfigProvider theme={FDE_THEME}>
      <Layout className="portal-shell" data-theme="light" style={{ minHeight: "100vh" }}>
        <Layout.Sider
          id="portal-nav"
          className="portal-sider"
          width={216}
          theme="light"
          breakpoint="lg"
          collapsedWidth={0}
          trigger={null}
          collapsed={collapsed}
          onBreakpoint={(broken) => {
            setNarrow(broken);
            setCollapsed(broken);
          }}
        >
          <Link href={nav[0]?.href ?? "/"} className="portal-brand" aria-label="BuLLM home">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={logoLight.src} alt="BuLLM" className="portal-logo" width={177} height={46} />
          </Link>
          <div className="portal-nav-label">{name} workspace</div>
          <Menu
            mode="inline"
            selectedKeys={selected ? [selected] : []}
            items={nav.map((item) => ({
              key: item.href,
              label: (
                <Link href={item.href} title={item.label}>
                  {item.label}
                </Link>
              ),
            }))}
          />
        </Layout.Sider>
        {/* minWidth 0 lets the horizontal section menus collapse into "…" instead of widening the page. */}
        <Layout style={{ minWidth: 0 }}>
          <Layout.Header className="portal-header">
            {narrow && (
              <Button
                type="text"
                icon={<MenuOutlined />}
                aria-label={collapsed ? "Open navigation" : "Close navigation"}
                aria-expanded={!collapsed}
                aria-controls="portal-nav"
                onClick={() => setCollapsed((c) => !c)}
              />
            )}
            <span className="portal-title">{title}</span>
            <div className="portal-header-right">
              <NotificationCenter portal={portal} />
              <AccountMenu user={user} other={canSwitch ? other : null} />
            </div>
          </Layout.Header>
          <Layout.Content style={{ padding: 24 }}>{children}</Layout.Content>
        </Layout>
      </Layout>
    </ConfigProvider>
  );
}

/** The antd theme and the NAVIGATE slot (nav-slot.tsx) for the admin frame. */
function AdminProviders({
  theme,
  navSlot,
  children,
}: {
  theme: ThemeConfig;
  navSlot: NavSlotValue;
  children: ReactNode;
}) {
  return (
    <ConfigProvider theme={theme}>
      <NavSlot.Provider value={navSlot}>{children}</NavSlot.Provider>
    </ConfigProvider>
  );
}

/** The Workbench frame (#972): 56px top bar, then NAVIGATE and the workspace as rounded panes on --bg. */
function AdminFrame({ nav: adminNav, canSwitch, user, font, children }: ShellProps) {
  const pathname = usePathname();
  const router = useRouter();
  const mode = adminMode(pathname);
  // Admin Masters mode swaps the NAVIGATE items (#869).
  const nav = mode === "masters" ? MASTERS_NAV : adminNav;
  const selected = activeHref(nav, pathname);
  const dark = useAdminTheme() === "dark";
  const theme = dark ? "dark" : "light";
  const [query, setQuery] = useState("");
  const [drawer, setDrawer] = useState(false);
  const stored = useSyncExternalStore(noSubscribe, readPane, () => PANE.initial);
  const [dragged, setDragged] = useState<number | null>(null);
  const pane = dragged ?? stored;
  const phone = useSyncExternalStore(onPhoneChange, isPhone, () => false);
  const body = useRef<HTMLDivElement>(null);
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  const [filled, fill] = useState(false);
  const [trail, setTrail] = useState<string[] | null>(null);
  const navSlot = useMemo(() => ({ slot, fill, trail: setTrail }), [slot]);
  const needle = query.trim().toLowerCase();
  const items = nav.filter((i) => i.label.toLowerCase().includes(needle));
  const root = mode === "masters" ? "Admin Masters" : "Admin";
  const page = nav.find((i) => i.href === selected)?.label;

  // Drawers, modals and popups render under <body>: the tokens and the primary-button style reach them from <html>.
  useEffect(() => {
    const html = document.documentElement;
    html.classList.add("bam-admin");
    html.dataset.theme = theme;
    return () => {
      html.classList.remove("bam-admin");
      delete html.dataset.theme;
    };
  }, [theme]);

  const resize = (next: number, save: boolean) => {
    const n = clampPane(next);
    setDragged(n);
    if (!save) return;
    try {
      window.localStorage.setItem(PANE_KEY, String(Math.round(n)));
    } catch {
      // not persisted; the width still applies for this page
    }
  };
  const drag = (e: PointerEvent<HTMLDivElement>) => {
    const box = body.current?.getBoundingClientRect();
    if (!box || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
    resize(((e.clientX - box.left) / box.width) * 100, e.type === "pointerup");
  };

  return (
    <AdminProviders theme={adminTheme(dark, font)} navSlot={navSlot}>
      <div
        className="portal-shell bam-admin admin-frame"
        data-theme={theme}
        style={font ? { fontFamily: font } : undefined}
      >
        <header className="af-top">
          <button
            type="button"
            className="icon-btn af-burger"
            aria-label={drawer ? "Close navigation" : "Open navigation"}
            aria-expanded={drawer}
            aria-controls="portal-nav"
            onClick={() => setDrawer((d) => !d)}
          >
            <IconMenu2 size={18} />
          </button>
          <Link href={nav[0]?.href ?? "/"} className="af-brand" aria-label="BuLLM home">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={(dark ? logoDark : logoLight).src} alt="BuLLM" width={177} height={46} />
          </Link>
          <nav aria-label="Breadcrumb" className="af-crumbs">
            <span>{root}</span>
            {(trail ?? (page ? [page] : [])).map((crumb, i, all) => (
              <Fragment key={i}>
                <IconChevronRight size={12} aria-hidden />
                {i === all.length - 1 ? (
                  <strong aria-current="page" title={crumb}>
                    {crumb}
                  </strong>
                ) : (
                  <span title={crumb}>{crumb}</span>
                )}
              </Fragment>
            ))}
          </nav>
          <div className="af-right">
            {!phone && <ModeToggle />}
            <button
              type="button"
              className="icon-btn"
              aria-label={dark ? "Switch to light mode" : "Switch to dark mode"}
              aria-pressed={dark}
              title={dark ? "Switch to light mode" : "Switch to dark mode"}
              onClick={() => setAdminTheme(dark ? "light" : "dark")}
            >
              {dark ? <IconSun size={18} /> : <IconMoon size={18} />}
            </button>
            <NotificationCenter portal="admin" switchAction={switchPortal} />
            <AccountMenu
              user={user}
              other={
                null
              } /* the FDE portal-switch is gone from Admin: account switching is the single path */
            />
          </div>
        </header>
        <div
          ref={body}
          className="af-body"
          data-drawer={drawer || undefined}
          onKeyDown={(e) => e.key === "Escape" && drawer && setDrawer(false)}
          style={{ gridTemplateColumns: `minmax(200px, ${pane}%) 6px minmax(0, 1fr)` }}
        >
          <aside id="portal-nav" className="shell-pane af-nav" aria-label="Navigate">
            <div className="shell-head">
              <h2>Navigate</h2>
            </div>
            {phone && <ModeToggle />}
            {/* A page's own NAVIGATE content (ShellNav); a link in it closes the phone drawer like the list. */}
            <div
              ref={setSlot}
              className="nv-body"
              hidden={!filled}
              onClick={(e) => (e.target as Element).closest("a") && setDrawer(false)}
            />
            <div className="nv-body" hidden={filled}>
              <div className="nv-card">
                <span className="nv-card-title">{root} workspace</span>
                <label className="nv-search">
                  <IconSearch size={14} aria-hidden />
                  <input
                    type="search"
                    placeholder="Search pages"
                    aria-label="Search pages"
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    onKeyDown={(e) => {
                      // #1126: Enter that confirms an IME candidate is not a submit (229: Safari)
                      if (e.nativeEvent.isComposing || e.keyCode === 229) return;
                      if (e.key === "Enter" && items[0]) {
                        setDrawer(false);
                        router.push(items[0].href);
                      }
                    }}
                  />
                </label>
              </div>
              <ul className="nv-list">
                {items.map((item) => {
                  const Icon = ICONS[item.href] ?? IconFolders;
                  const on = item.href === selected;
                  return (
                    <li key={item.href}>
                      <Link
                        href={item.href}
                        className={`nv-item${on ? " on" : ""}`}
                        aria-current={on ? "page" : undefined}
                        title={item.label}
                        onClick={() => setDrawer(false)}
                      >
                        <Icon size={16} aria-hidden />
                        <span className="nv-label">{item.label}</span>
                      </Link>
                    </li>
                  );
                })}
                {!items.length && <li className="nv-none">No page matches “{query}”.</li>}
              </ul>
            </div>
          </aside>
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label="Resize navigation"
            aria-valuenow={Math.round(pane)}
            aria-valuemin={PANE.min}
            aria-valuemax={PANE.max}
            tabIndex={0}
            className="af-divider"
            onPointerDown={(e) => e.currentTarget.setPointerCapture(e.pointerId)}
            onPointerMove={drag}
            onPointerUp={drag}
            onKeyDown={(e) => {
              const step = { ArrowLeft: -2, ArrowRight: 2 }[e.key];
              if (step) resize(pane + step, true);
            }}
          />
          <main className="shell-pane af-work">{children}</main>
          {/* The burger and Escape are the keyboard way to close it; the scrim is for the pointer. */}
          <div className="drawer-scrim" aria-hidden onClick={() => setDrawer(false)} />
        </div>
      </div>
    </AdminProviders>
  );
}

/** The avatar and its menu: who is signed in, the other portal (when allowed) and Sign out. */
function AccountMenu({
  user,
  other,
}: {
  user?: string;
  other: { portal: string; label: string } | null;
}) {
  const [open, setOpen] = useState(false);
  const [canSwitch, setCanSwitch] = useState(false); // several eligible tenant workspaces
  const trigger = useRef<HTMLButtonElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const initial = (user?.trim()[0] ?? "U").toUpperCase();

  const close = (refocus: boolean) => {
    setOpen(false);
    if (refocus) trigger.current?.focus();
  };

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    box.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus();
    // Only offered when BAM's membership rows say this account has more than one workspace.
    void fetch("/api/workspace", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((l: { workspaces?: unknown[] } | null) =>
        setCanSwitch((l?.workspaces?.length ?? 0) > 1),
      )
      .catch(() => setCanSwitch(false));
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  return (
    <div
      className="portal-account"
      ref={box}
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) close(true);
      }}
    >
      <button
        ref={trigger}
        type="button"
        className="portal-avatar"
        aria-label="Account menu"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        {initial}
      </button>
      {open && (
        <div className="portal-menu" role="menu" aria-label="Account">
          <p className="portal-menu-who">Signed in as {user ?? "unknown user"}</p>
          {other && (
            <form
              action={switchPortal}
              onSubmit={() => clearTenantScopedBrowserState(window.localStorage)}
            >
              <input type="hidden" name="portal" value={other.portal} />
              <button type="submit" role="menuitem" className="portal-menu-item">
                {other.label}
              </button>
            </form>
          )}
          {canSwitch && (
            <a role="menuitem" className="portal-menu-item" href="/workspace?switch=1">
              Switch workspace
            </a>
          )}
          <form
            action={signOut}
            onSubmit={() => clearTenantScopedBrowserState(window.localStorage)}
          >
            <button type="submit" role="menuitem" className="portal-menu-item">
              Sign out
            </button>
          </form>
          <form
            action={signOutEverywhere}
            onSubmit={() => clearTenantScopedBrowserState(window.localStorage)}
          >
            <button type="submit" role="menuitem" className="portal-menu-item">
              Sign out everywhere
            </button>
          </form>
        </div>
      )}
    </div>
  );
}
