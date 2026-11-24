import type { TaskPlan, TaskStep } from "../api";

const statusStyles: Record<string, string> = {
  pending: "bg-text-muted/10 text-text-muted",
  running: "bg-accent/10 text-accent",
  completed: "bg-success/5 text-success",
  failed: "bg-danger/5 text-danger",
  cancelled: "bg-warning/5 text-warning",
  active: "bg-accent/10 text-accent",
};

const stepStatusStyles: Record<string, string> = {
  pending: "bg-text-muted/10 text-text-muted",
  running: "bg-accent/10 text-accent",
  completed: "bg-success/5 text-success",
  failed: "bg-danger/5 text-danger",
  skipped: "bg-warning/5 text-warning",
};

function StepResult({ step }: { step: TaskStep }) {
  if (!step.result) return null;
  const text =
    typeof step.result === "string"
      ? step.result
      : JSON.stringify(step.result, null, 2);
  return (
    <pre className="mt-1 max-h-32 overflow-auto rounded bg-bg-surface p-2 font-mono text-[11px] leading-relaxed text-text-secondary">
      {text}
    </pre>
  );
}

export function TaskPlanCard({
  plan,
  busyStep,
  onExecuteStep,
  onSkipStep,
  onCancelPlan,
}: {
  plan: TaskPlan;
  busyStep?: number | null;
  onExecuteStep?: (plan: TaskPlan, stepIndex: number) => void;
  onSkipStep?: (plan: TaskPlan, stepIndex: number) => void;
  onCancelPlan?: (plan: TaskPlan) => void;
}) {
  const active = plan.status === "active" || plan.status === "running";
  const steps = plan.steps ?? [];

  return (
    <div className="bg-bg-elevated rounded-lg border border-border-subtle p-4 hover:shadow-md motion-safe:transition-shadow">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-title font-medium text-text-primary truncate">
            {plan.goal}
          </p>
          <div className="mt-1 flex items-center gap-2">
            <span className="font-mono text-xs text-text-muted">
              #{plan.id}
            </span>
            <span
              className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${statusStyles[plan.status] ?? "bg-text-muted/10 text-text-muted"}`}
            >
              {plan.status}
            </span>
            {plan.confidence != null && (
              <span className="font-mono text-xs text-text-muted">
                {Math.round(plan.confidence * 100)}%
              </span>
            )}
          </div>
        </div>
        {active && onCancelPlan && (
          <button
            type="button"
            onClick={() => onCancelPlan(plan)}
            className="shrink-0 px-2 py-1 rounded-md text-xs font-medium text-danger bg-danger/10 hover:bg-danger/20 motion-safe:transition-colors"
          >
            Cancel
          </button>
        )}
      </div>

      {steps.length > 0 && (
        <div className="mt-3 space-y-1.5">
          <p className="text-label uppercase text-text-muted tracking-wider text-[10px]">
            Steps
          </p>
          <ul className="space-y-1">
            {steps.map((step, i) => {
              const deps = step.depends_on ?? [];
              const blocked = deps.some(
                (d) =>
                  steps[d] &&
                  steps[d].status !== "completed" &&
                  steps[d].status !== "skipped",
              );
              const busy = busyStep === i;
              return (
                <li
                  key={i}
                  className="flex items-start gap-2 text-sm text-text-secondary"
                >
                  <span
                    className={`mt-0.5 inline-flex items-center justify-center w-5 h-5 rounded-full text-[10px] font-medium shrink-0 ${stepStatusStyles[step.status] ?? "bg-text-muted/10 text-text-muted"}`}
                  >
                    {step.step}
                  </span>
                  <div className="min-w-0 flex-1">
                    <span className="line-clamp-2">{step.description}</span>
                    {step.status !== "pending" && (
                      <span className="ml-2 text-[10px] uppercase tracking-wider text-text-muted">
                        {step.status}
                      </span>
                    )}
                    {step.error && (
                      <span className="block mt-0.5 text-danger text-xs">
                        {step.error}
                      </span>
                    )}
                    <StepResult step={step} />
                    {active &&
                      step.status === "pending" &&
                      (onExecuteStep || onSkipStep) && (
                        <div className="mt-1.5 flex items-center gap-2">
                          {onExecuteStep && (
                            <button
                              type="button"
                              disabled={busy || blocked}
                              title={
                                blocked
                                  ? `Depends on step ${deps
                                      .filter(
                                        (d) =>
                                          steps[d] &&
                                          steps[d].status !== "completed" &&
                                          steps[d].status !== "skipped",
                                      )
                                      .join(", ")}`
                                  : undefined
                              }
                              onClick={() => onExecuteStep(plan, i)}
                              className="px-2 py-0.5 rounded text-[11px] font-medium bg-accent/15 text-accent hover:bg-accent/25 disabled:opacity-40 disabled:cursor-not-allowed motion-safe:transition-colors"
                            >
                              {busy ? "Running…" : "Execute"}
                            </button>
                          )}
                          {onSkipStep && (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => onSkipStep(plan, i)}
                              className="px-2 py-0.5 rounded text-[11px] font-medium text-text-muted hover:text-text-secondary hover:bg-bg-elevated disabled:opacity-40 disabled:cursor-not-allowed motion-safe:transition-colors"
                            >
                              Skip
                            </button>
                          )}
                          {blocked && (
                            <span className="text-[10px] text-text-muted">
                              waiting on step {deps.join(", ")}
                            </span>
                          )}
                        </div>
                      )}
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      <div className="mt-3 flex items-center gap-4 text-xs text-text-muted font-mono">
        <span>{new Date(plan.created_at).toLocaleDateString()}</span>
        {plan.estimated_duration_ms != null && (
          <span>~{(plan.estimated_duration_ms / 1000).toFixed(1)}s est</span>
        )}
        {plan.actual_duration_ms != null && (
          <span>{(plan.actual_duration_ms / 1000).toFixed(1)}s actual</span>
        )}
      </div>
    </div>
  );
}
