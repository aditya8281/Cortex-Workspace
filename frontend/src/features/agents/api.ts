import { apiFetch } from "@/shared/api/client";

export interface Agent {
  id: number;
  name: string;
  description: string | null;
  system_prompt: string;
  model_id: string;
  /** Tool names as stored by the backend (JSON string or null). */
  tools_json: string | null;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface AgentRun {
  id: number;
  agent_id: number;
  user_id: number;
  /** The backend column is `input_text`. */
  input_text: string;
  output: string | null;
  status: "pending" | "running" | "completed" | "failed";
  error: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface AgentStep {
  id: number;
  run_id: number;
  step_number: number;
  /** The backend calls the tool/action name `action`. */
  action: string;
  thought: string | null;
  action_input_json: Record<string, unknown> | null;
  observation: string | null;
  status: string;
  created_at: string;
}

export interface AgentMetrics {
  total_runs: number;
  success_rate: number;
  avg_duration_seconds: number | null;
  total_steps: number;
  avg_steps_per_run: number;
  feedback_summary: Record<string, number>;
}

export const agentsApi = {
  list: () => apiFetch<{ agents: Agent[] }>("/agents"),

  get: (id: number) => apiFetch<Agent>(`/agents/${id}`),

  create: (data: { name: string; description?: string; system_prompt: string; model_id?: string; tools?: string[] }) =>
    apiFetch<Agent>("/agents", {
      method: "POST",
      body: data,
    }),

  update: (id: number, data: Partial<{ name: string; description: string; system_prompt: string; model_id: string; is_active: boolean; tools: string[] }>) =>
    apiFetch<Agent>(`/agents/${id}`, {
      method: "PUT",
      body: data,
    }),

  delete: (id: number) =>
    apiFetch<{ status: string }>(`/agents/${id}`, { method: "DELETE" }),

  listRuns: (agentId?: number, status?: string, limit = 20) => {
    const params = new URLSearchParams();
    if (agentId) params.set("agent_id", String(agentId));
    if (status) params.set("status", status);
    params.set("limit", String(limit));
    return apiFetch<{ runs: AgentRun[] }>(`/agents/runs?${params}`);
  },

  getRun: (runId: number) =>
    apiFetch<{ run: AgentRun; steps: AgentStep[] }>(`/agents/runs/${runId}`),

  startRun: (agentId: number, input: string) =>
    apiFetch<{ status: string; run_id: number }>("/agents/runs", {
      method: "POST",
      body: { agent_id: agentId, input },
    }),

  metrics: () => apiFetch<AgentMetrics>("/agents/metrics"),

  addFeedback: (runId: number, rating: number, comment?: string) =>
    apiFetch<{ status: string; feedback: { id: number; rating: number; comment: string | null } }>(
      `/agents/runs/${runId}/feedback`,
      { method: "POST", body: { rating, comment: comment ?? null } },
    ),

  listFeedback: (runId: number) =>
    apiFetch<{ feedback: Array<{ id: number; rating: number; comment: string | null; created_at: string }> }>(
      `/agents/runs/${runId}/feedback`,
    ),
};
