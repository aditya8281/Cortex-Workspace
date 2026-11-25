"use client";

import { useCallback, useEffect, useState } from "react";
import { Card } from "@/shared/ui/Card";
import { Button } from "@/shared/ui/Button";
import { Badge } from "@/shared/ui/Badge";
import { Skeleton } from "@/shared/ui/Skeleton";
import { notificationsApi, type CortexNotification } from "@/features/notifications/api";

function when(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export default function NotificationsPage() {
  const [items, setItems] = useState<CortexNotification[]>([]);
  const [unread, setUnread] = useState(0);
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await notificationsApi.list(unreadOnly);
      setItems(res.notifications ?? []);
      setUnread(res.unread_count ?? 0);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load notifications");
    } finally {
      setLoading(false);
    }
  }, [unreadOnly]);

  useEffect(() => {
    load();
  }, [load]);

  const markRead = useCallback(
    async (id: number) => {
      try {
        await notificationsApi.markRead(id);
        await load();
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to mark as read");
      }
    },
    [load],
  );

  const markAllRead = useCallback(async () => {
    try {
      await notificationsApi.markAllRead();
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to mark all as read");
    }
  }, [load]);

  const dismiss = useCallback(
    async (id: number) => {
      try {
        await notificationsApi.dismiss(id);
        await load();
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to dismiss notification");
      }
    },
    [load],
  );

  return (
    <div className="space-y-6 p-6">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-headline font-semibold text-text-primary">Notifications</h1>
          <p className="mt-1 text-sm text-text-muted">
            {unread > 0 ? `${unread} unread` : "All caught up"}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant={unreadOnly ? "neural" : "ghost"}
            size="sm"
            onClick={() => setUnreadOnly((v) => !v)}
          >
            {unreadOnly ? "Showing unread" : "Show unread"}
          </Button>
          <Button variant="ghost" size="sm" onClick={markAllRead} disabled={unread === 0}>
            Mark all read
          </Button>
        </div>
      </header>

      {error && (
        <Card className="border-danger/30 p-3">
          <p className="text-xs text-danger">{error}</p>
        </Card>
      )}

      {loading ? (
        <div className="space-y-3">
          <Skeleton className="h-16 w-full" />
          <Skeleton className="h-16 w-full" />
        </div>
      ) : items.length === 0 ? (
        <Card className="p-6 text-center">
          <p className="text-sm text-text-muted">
            {unreadOnly ? "No unread notifications." : "Nothing here yet."}
          </p>
        </Card>
      ) : (
        <Card className="p-4">
          {items.map((n) => (
            <div
              key={n.id}
              className="flex items-start justify-between gap-3 border-b border-border-subtle py-3 last:border-b-0"
            >
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <p className="truncate text-sm font-medium text-text-primary">{n.title}</p>
                  {!n.read && <Badge variant="default">new</Badge>}
                  <Badge variant="warning">{n.type}</Badge>
                </div>
                <p className="mt-0.5 text-xs text-text-secondary">{n.message}</p>
                <p className="mt-1 font-mono text-[0.625rem] uppercase tracking-wider text-text-muted">
                  {when(n.created_at)}
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                {!n.read && (
                  <Button variant="ghost" size="sm" onClick={() => markRead(n.id)}>
                    Mark read
                  </Button>
                )}
                <Button
                  variant="danger"
                  size="sm"
                  onClick={() => dismiss(n.id)}
                  aria-label={`Dismiss ${n.title}`}
                >
                  Dismiss
                </Button>
              </div>
            </div>
          ))}
        </Card>
      )}
    </div>
  );
}
