import { apiFetch } from "@/shared/api/client";

export interface CortexNotification {
  id: number;
  user_id: number;
  type: string;
  title: string;
  message: string;
  read: boolean;
  created_at: string | null;
}

export interface NotificationList {
  notifications: CortexNotification[];
  total: number;
  unread_count: number;
}

export const notificationsApi = {
  list: (unreadOnly = false) =>
    apiFetch<NotificationList>(
      `/notifications${unreadOnly ? "?unread_only=true" : ""}`,
      { noCache: true },
    ),

  markRead: (id: number) =>
    apiFetch<{ ok: boolean }>(`/notifications/${id}/read`, { method: "POST" }),

  markAllRead: () => apiFetch<{ ok: boolean; marked_read: number }>("/notifications/read-all", { method: "POST" }),

  dismiss: (id: number) =>
    apiFetch<{ ok: boolean }>(`/notifications/${id}`, { method: "DELETE" }),
};
