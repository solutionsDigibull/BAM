"use client";

// Notification bell + inbox (E10.5): unread badge, polling, mark-read (single + all) and deep links.
// The backend is authoritative on link safety (TD §8.13); this also re-checks before navigating.
import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { Alert, App, Button, Drawer, Empty, List, Tag, Typography, theme } from "antd";
import dayjs from "dayjs";
import relativeTime from "dayjs/plugin/relativeTime";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";

dayjs.extend(relativeTime);

import type { Notification } from "@/contracts";
import { clearTenantScopedBrowserState } from "@/lib/tenant-workspace";
import { API_BASE, toApiError, type ApiError } from "@/providers/data-provider";

import "./notification-center.css";
import { LoadingState } from "./empty-state";
import { NotificationBell } from "./notification-bell";
import { PendingSubmitButton } from "./pending-submit-button";
import {
  EMPTY_INBOX,
  MARK_READ_FAILED,
  POLL_MS,
  UNREAD_PAGE_LIMIT,
  notificationsPath,
  readAllPath,
  readPath,
  safeLink,
  typeLabel,
  type NotificationPage,
} from "./notifications-api";

const when = (value: string) => dayjs(value).fromNow();

export function NotificationCenter({
  portal = "fde",
  switchAction,
}: {
  portal?: "admin" | "fde";
  switchAction?: (formData: FormData) => Promise<void>;
}) {
  const { message } = App.useApp();
  const { token } = theme.useToken();
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [sessionExpired, setSessionExpired] = useState(false);
  const client = useQueryClient();
  const pending = useRef(new Set<string>());
  const allPending = useRef(false);
  const heading = useRef<HTMLHeadingElement>(null);
  // Optimistic overlay on top of the server's `read_at`: set immediately on click, reverted on failure.
  const [locallyRead, setLocallyRead] = useState<ReadonlySet<string>>(new Set());

  // Plain react-query, not Refine's useCustom: a background poll failing (e.g. a transient 401)
  // must never trigger Refine's global auth-error redirect and log the user out from under them.
  const list = useInfiniteQuery<NotificationPage, ApiError>({
    queryKey: ["notification-center", notificationsPath()],
    initialPageParam: null as string | null,
    queryFn: async ({ pageParam, signal }): Promise<NotificationPage> => {
      const params = new URLSearchParams({ limit: String(UNREAD_PAGE_LIMIT) });
      if (pageParam) params.set("cursor", String(pageParam));
      const res = await fetch(`${API_BASE}/${notificationsPath()}?${params}`, {
        signal,
        headers: { accept: "application/json" },
        credentials: "same-origin",
      });
      if (!res.ok) throw await toApiError(res);
      return (await res.json()) as NotificationPage;
    },
    // One fetch on mount always populates the badge; the repeating interval only runs while the
    // drawer is open, so an idle page isn't hitting this endpoint forever in the background.
    getNextPageParam: (last, _pages, _param, params) =>
      last.next_cursor && !params.includes(last.next_cursor) ? last.next_cursor : undefined,
    // Browsing history pauses live updates rather than repeatedly refetching every loaded page.
    refetchInterval: (query) =>
      open &&
      !sessionExpired &&
      (query.state.error as ApiError | null)?.statusCode !== 401 &&
      (query.state.data?.pages.length ?? 1) === 1
        ? POLL_MS
        : false,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: false,
    // A failed poll doesn't need its own retry/backoff: the next cycle already is one.
    retry: false,
  });

  const postRead = async (path: string) => {
    const response = await fetch(`${API_BASE}/${path}`, {
      method: "POST",
      credentials: "same-origin",
      headers: { accept: "application/json" },
    });
    if (!response.ok) throw await toApiError(response);
  };
  const markOne = useMutation<void, ApiError, string>({
    mutationFn: (id) => postRead(readPath(id)),
  });
  const markAll = useMutation<void, ApiError>({ mutationFn: () => postRead(readAllPath()) });

  const byId = new Map<string, Notification>();
  for (const page of list.data?.pages ?? [])
    for (const n of page.items ?? []) if (!byId.has(n.id)) byId.set(n.id, n);
  const items = [...byId.values()];
  const expired = sessionExpired || (list.error as ApiError | null)?.statusCode === 401;
  const isRead = (n: Notification) => Boolean(n.read_at) || locallyRead.has(n.id);
  const unreadCount = items.filter((n) => !isRead(n)).length;

  const revert = (id: string) =>
    setLocallyRead((prev) => {
      const next = new Set(prev);
      next.delete(id);
      return next;
    });

  const markRead = (n: Notification) => {
    if (expired || isRead(n) || pending.current.size || allPending.current) return;
    pending.current.add(n.id);
    setLocallyRead((prev) => new Set(prev).add(n.id));
    markOne.mutate(n.id, {
      onError: (error) => {
        if ((error as ApiError).statusCode === 401) setSessionExpired(true);
        revert(n.id);
        void message.error(MARK_READ_FAILED);
      },
      onSettled: () => {
        pending.current.delete(n.id);
        void list.refetch();
      },
    });
  };

  const markAllRead = () => {
    const ids = items.filter((n) => !isRead(n)).map((n) => n.id);
    if (expired || ids.length === 0 || allPending.current || pending.current.size) return;
    allPending.current = true;
    setLocallyRead((prev) => new Set([...prev, ...ids]));
    markAll.mutate(undefined, {
      onError: (error) => {
        if ((error as ApiError).statusCode === 401) setSessionExpired(true);
        setLocallyRead((prev) => {
          const next = new Set(prev);
          for (const id of ids) next.delete(id);
          return next;
        });
        void message.error(MARK_READ_FAILED);
      },
      onSettled: () => {
        allPending.current = false;
        void list.refetch();
      },
    });
  };

  const onItemClick = (n: Notification) => {
    markRead(n);
    const link = safeLink(n.link);
    if (link) {
      setOpen(false);
      router.push(link);
    }
  };

  return (
    <>
      <NotificationBell
        count={unreadCount}
        partial={list.hasNextPage}
        onOpen={() => setOpen(true)}
      />
      <Drawer
        title={
          <h2 ref={heading} tabIndex={-1} style={{ margin: 0, fontSize: "inherit" }}>
            Notifications
          </h2>
        }
        open={open}
        onClose={() => setOpen(false)}
        width="min(420px, 100vw)"
        className="notification-center"
      >
        {list.isLoading ? <LoadingState /> : null}
        {expired ? (
          <Alert
            type="warning"
            showIcon
            message="Your session has ended"
            description="Sign in again to read your notifications."
            action={<Button href="/api/session/end">Sign in again</Button>}
          />
        ) : list.error ? (
          <Alert
            type="error"
            showIcon
            message="Could not load notifications"
            description={(list.error as ApiError).message}
            action={
              <Button disabled={list.isFetching} onClick={() => void list.refetch()}>
                Retry notifications
              </Button>
            }
          />
        ) : null}
        {!list.isLoading && !expired && (!list.error || !!list.data) ? (
          items.length === 0 ? (
            <Empty description={EMPTY_INBOX} style={{ padding: "48px 0" }} />
          ) : (
            <>
              <Button
                type="link"
                disabled={unreadCount === 0 || markAll.isPending || markOne.isPending}
                onClick={markAllRead}
                style={{ marginBottom: 8, paddingLeft: 0 }}
              >
                Mark all read
              </Button>
              <List
                dataSource={items}
                renderItem={(n) => {
                  const link = safeLink(n.link);
                  const read = isRead(n);
                  return (
                    <List.Item
                      key={n.id}
                      style={{
                        background: read ? undefined : "rgba(22, 119, 255, 0.06)",
                        paddingInline: 8,
                      }}
                    >
                      <List.Item.Meta
                        title={
                          <>
                            {portal === "admin" && link && switchAction ? (
                              <form
                                action={switchAction}
                                onSubmit={() => {
                                  markRead(n);
                                  clearTenantScopedBrowserState(window.localStorage);
                                }}
                              >
                                <input type="hidden" name="portal" value="fde" />
                                <input type="hidden" name="next" value={link} />
                                <PendingSubmitButton className="notification-open" type="text">
                                  {n.title}
                                </PendingSubmitButton>
                              </form>
                            ) : (
                              <button
                                type="button"
                                className="notification-open"
                                disabled={expired || (portal === "admin" && !!link)}
                                onClick={() => onItemClick(n)}
                              >
                                {n.title}
                              </button>
                            )}
                            {!read ? (
                              <Tag color="blue" style={{ marginLeft: 8 }}>
                                New
                              </Tag>
                            ) : null}
                          </>
                        }
                        description={
                          <>
                            <Typography.Paragraph
                              style={{ marginBottom: 4 }}
                              ellipsis={{ rows: 2 }}
                            >
                              {n.body}
                            </Typography.Paragraph>
                            <Typography.Text
                              type="secondary"
                              style={{ fontSize: 12, color: token.colorTextSecondary }}
                            >
                              {typeLabel(n.type)} · {when(n.created_at)}
                              {portal === "admin" && link ? " · FDE sign-in required" : ""}
                              {link === null && n.link ? " · link unavailable" : ""}
                            </Typography.Text>
                          </>
                        }
                      />
                    </List.Item>
                  );
                }}
              />
              {list.hasNextPage && (
                <Button
                  disabled={list.isFetching}
                  loading={list.isFetchingNextPage}
                  onClick={() => void list.fetchNextPage()}
                >
                  Load older notifications
                </Button>
              )}
              {(list.data?.pages.length ?? 0) > 1 && (
                <div className="notification-history">
                  <Typography.Paragraph
                    type="secondary"
                    style={{ color: token.colorTextSecondary }}
                  >
                    Live updates are paused while you browse older notifications.
                  </Typography.Paragraph>
                  <Button
                    disabled={list.isFetching}
                    onClick={() => {
                      // This button disappears with history; leave keyboard focus inside the drawer.
                      heading.current?.focus();
                      client.setQueryData<typeof list.data>(
                        ["notification-center", notificationsPath()],
                        (data) =>
                          data
                            ? {
                                ...data,
                                pages: data.pages.slice(0, 1),
                                pageParams: data.pageParams.slice(0, 1),
                              }
                            : data,
                      );
                      void list.refetch();
                    }}
                  >
                    Show latest notifications
                  </Button>
                </div>
              )}
            </>
          )
        ) : null}
      </Drawer>
    </>
  );
}
