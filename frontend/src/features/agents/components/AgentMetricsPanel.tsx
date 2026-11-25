import type { AgentMetrics } from "../api";

function Stat({
  label,
  value,
  hint,
}: {
  label: string;
  value: string;
  hint?: string;
}) {
  return (
    <div className="rounded-lg border border-border-subtle bg-bg-surface px-3.5 py-3">
      <p className="text-[10px] uppercase tracking-wider text-text-muted">{label}</p>
      <p className="mt-1 font-mono text-lg text-text-primary">{value}</p>
      {hint && <p className="mt-0.5 text-[11px] text-text-muted">{hint}</p>}
    </div>
  );
}

export function AgentMetricsPanel({ metrics }: { metrics: AgentMetrics }) {
  const rating = Number(metrics.feedback_summary?.avg_rating ?? 0);
  const feedbackCount = Number(metrics.feedback_summary?.count ?? 0);

  return (
    <div>
      <h2 className="text-title font-semibold text-text-primary mb-3">
        Performance
      </h2>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat
          label="Total runs"
          value={String(metrics.total_runs)}
          hint={`${metrics.total_steps} steps recorded`}
        />
        <Stat
          label="Success rate"
          value={`${Math.round(metrics.success_rate * 100)}%`}
          hint={`${metrics.avg_steps_per_run.toFixed(1)} steps per run`}
        />
        <Stat
          label="Avg duration"
          value={
            metrics.avg_duration_seconds != null
              ? `${metrics.avg_duration_seconds.toFixed(1)}s`
              : "—"
          }
          hint={metrics.avg_duration_seconds == null ? "no completed runs" : undefined}
        />
        <Stat
          label="Feedback"
          value={feedbackCount > 0 ? rating.toFixed(2) : "—"}
          hint={feedbackCount > 0 ? `${feedbackCount} ratings` : "no ratings yet"}
        />
      </div>
    </div>
  );
}
