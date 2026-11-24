"use client";

import { useCallback, useEffect, useState } from "react";
import { Card } from "@/shared/ui/Card";
import { Badge } from "@/shared/ui/Badge";
import { Button } from "@/shared/ui/Button";
import { agentsApi, type AgentRun, type AgentStep } from "../api";

const statusVariant: Record<string, "default" | "success" | "warning" | "danger"> = {
  pending: "warning",
  running: "default",
  completed: "success",
  failed: "danger",
};

export function RunDetail({
  run,
  steps,
}: {
  run: AgentRun;
  steps: AgentStep[];
}) {
  const [rating, setRating] = useState(0);
  const [comment, setComment] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [existing, setExisting] = useState<
    Array<{ id: number; rating: number; comment: string | null; created_at: string }>
  >([]);

  const loadFeedback = useCallback(async () => {
    try {
      const res = await agentsApi.listFeedback(run.id);
      setExisting(res.feedback ?? []);
    } catch {
      // ignore — feedback is supplementary
    }
  }, [run.id]);

  useEffect(() => {
    loadFeedback();
  }, [loadFeedback]);

  const submit = useCallback(async () => {
    if (rating < 1) return;
    setSaving(true);
    setError(null);
    try {
      await agentsApi.addFeedback(run.id, rating, comment.trim() || undefined);
      setRating(0);
      setComment("");
      await loadFeedback();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save feedback");
    } finally {
      setSaving(false);
    }
  }, [run.id, rating, comment, loadFeedback]);

  return (
    <div className="space-y-4">
      <Card className="p-4">
        <div className="flex items-center justify-between mb-3">
          <h3 className="text-title font-semibold text-text-primary">
            Run #{run.id}
          </h3>
          <Badge variant={statusVariant[run.status] ?? "default"}>
            {run.status}
          </Badge>
        </div>
        <div className="space-y-2 text-sm">
          <div>
            <span className="text-text-muted">Input: </span>
            <span className="text-text-primary">{run.input_text}</span>
          </div>
          {run.output && (
            <div>
              <span className="text-text-muted">Output: </span>
              <span className="text-text-primary">{run.output}</span>
            </div>
          )}
          {run.error && (
            <div>
              <span className="text-danger">Error: </span>
              <span className="text-danger">{run.error}</span>
            </div>
          )}
          <div className="text-xs text-text-muted font-mono">
            {run.completed_at
              ? `finished ${new Date(run.completed_at).toLocaleTimeString()}`
              : `started ${new Date(run.created_at).toLocaleTimeString()}`}
          </div>
        </div>
      </Card>

      <Card className="p-4">
        <h4 className="text-sm font-medium text-text-primary mb-3">Feedback</h4>
        {error && <p className="mb-2 text-xs text-danger">{error}</p>}
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-1">
            {[1, 2, 3, 4, 5].map((n) => (
              <button
                key={n}
                type="button"
                onClick={() => setRating(n)}
                aria-label={`Rate ${n} of 5`}
                aria-pressed={rating === n}
                className={`h-7 w-7 rounded-md text-xs font-medium motion-safe:transition-colors ${
                  rating >= n
                    ? "bg-accent/20 text-accent"
                    : "bg-bg-surface text-text-muted hover:text-text-secondary"
                }`}
              >
                {n}
              </button>
            ))}
          </div>
          <input
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="What worked, what didn't?"
            className="min-w-40 flex-1 rounded-lg border border-border-default bg-bg-surface px-3 py-1.5 text-sm text-text-primary placeholder:text-text-muted focus:border-border-input-focus focus:outline-none"
          />
          <Button size="sm" onClick={submit} loading={saving} disabled={rating < 1}>
            Rate run
          </Button>
        </div>
        {existing.length > 0 && (
          <div className="mt-3 space-y-1.5 border-t border-border-subtle pt-3">
            {existing.map((f) => (
              <div key={f.id} className="flex items-start justify-between gap-3">
                <p className="text-xs text-text-secondary">
                  <span className="font-mono text-text-primary">{f.rating}/5</span>
                  {f.comment ? ` — ${f.comment}` : ""}
                </p>
                <span className="font-mono text-[0.625rem] text-text-muted">
                  {new Date(f.created_at).toLocaleDateString()}
                </span>
              </div>
            ))}
          </div>
        )}
      </Card>

      {steps.length > 0 && (
        <Card className="p-4">
          <h4 className="text-sm font-medium text-text-primary mb-3">Steps</h4>
          <div className="space-y-3">
            {steps.map((step) => (
              <div
                key={step.id}
                className="rounded-lg border border-border-subtle p-3"
              >
                <div className="flex items-center gap-2 mb-1">
                  <span className="text-xs font-mono text-text-muted">
                    #{step.step_number}
                  </span>
                  {step.action && (
                    <Badge variant="default">{step.action}</Badge>
                  )}
                  <Badge
                    variant={
                      step.status === "completed"
                        ? "success"
                        : step.status === "failed"
                          ? "danger"
                          : "default"
                    }
                  >
                    {step.status}
                  </Badge>
                </div>
                {step.thought && (
                  <p className="text-xs text-text-secondary mt-1">
                    {step.thought}
                  </p>
                )}
                {step.observation && (
                  <p className="text-xs text-text-muted mt-1 whitespace-pre-wrap">
                    {step.observation}
                  </p>
                )}
              </div>
            ))}
          </div>
        </Card>
      )}
    </div>
  );
}
