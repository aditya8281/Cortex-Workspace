export interface User {
  id: string | number;
  username: string;
  full_name?: string;
  nickname?: string;
  role?: string;
  email?: string;
  /** Absolute path of this user's private storage root. */
  storage_root?: string;
  created_at?: string;
}

export interface ApiResponse<T> {
  data: T;
  message?: string;
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  per_page: number;
}

export type LoadingState = "idle" | "loading" | "success" | "error";
