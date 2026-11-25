"use client";

import { useState } from "react";
import { Card } from "@/shared/ui/Card";
import { Button } from "@/shared/ui/Button";
import { Badge } from "@/shared/ui/Badge";
import { Input } from "@/shared/ui/Input";
import { contextPreview, type ContextPreview } from "./api";

export function ContextPreviewCard() {
  const [query, setQuery] = useState("");
  const [preview, setPreview] = useState<ContextPreview | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showPrompt, setShowPrompt] = useState(false);

  const run = async () => {
    const q = query.trim();
    if (!q) return;
    setLoading(true);
    setError(null);
    try {
      setPreview(await contextPreview.preview(q));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Preview failed");
      setPreview(null);
    } finally {
      setLoading(false);
    }
  };

  return (
    <Card className="p-4">
      <div className="mb-1 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-text-primary">Context preview</h2>
        {preview && (
          <Badge variant="default">
            {preview.total_tokens} tokens · {preview.blocks.length} blocks
          </Badge>
        )}
      </div>
      <p className="mb-3 text-xs text-text-muted">
        What Cortex would inject into the system prompt for a question — memory,
        preferences and retrieved context, before any model runs.
      </p>

      <div className="flex gap-2">
        <Input
          placeholder="Ask something, e.g. what do you know about my setup?"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") run();
          }}
        />
        <Button size="sm" onClick={run} loading={loading}>
          Preview
        </Button>
      </div>

      {error && <p className="mt-2 text-xs text-danger">{error}</p>}

      {preview && (
        <div className="mt-4 space-y-3">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            {[
              { label: "Total", value: preview.total_tokens },
              { label: "Fixed", value: preview.fixed_tokens },
              { label: "Budget", value: preview.budget_tokens },
              { label: "Remaining", value: preview.remaining_tokens },
            ].map((s) => (
              <div
                key={s.label}
                className="rounded-lg border border-border-subtle bg-bg-surface px-3 py-2"
              >
                <p className="text-[10px] uppercase tracking-wider text-text-muted">
                  {s.label}
                </p>
                <p className="mt-0.5 font-mono text-sm text-text-primary">{s.value}</p>
              </div>
            ))}
          </div>

          {preview.blocks.length > 0 ? (
            <div className="space-y-2">
              {preview.blocks.map((block, i) => (
                <div
                  key={`${block.provider}-${i}`}
                  className="rounded-lg border border-border-subtle bg-bg-surface p-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <p className="text-xs font-medium text-text-primary">
                      {block.title || block.provider}
                    </p>
                    <span className="font-mono text-[10px] text-text-muted">
                      {block.provider} · {block.tokens} tokens
                    </span>
                  </div>
                  {block.text && (
                    <p className="mt-1 whitespace-pre-wrap text-xs text-text-secondary">
                      {block.text}
                    </p>
                  )}
                  {block.items?.length > 0 && (
                    <ul className="mt-1 list-disc pl-4 text-xs text-text-secondary">
                      {block.items.map((item, j) => (
                        <li key={j}>
                          {typeof item === "string"
                            ? item
                            : (item.title ?? item.text ?? JSON.stringify(item))}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <p className="text-xs text-text-muted">
              No context blocks — nothing about you is relevant to that question.
            </p>
          )}

          {preview.dropped?.length > 0 && (
            <p className="text-xs text-warning">
              {preview.dropped.length} block(s) dropped for budget.
            </p>
          )}

          <div>
            <button
              type="button"
              onClick={() => setShowPrompt((v) => !v)}
              className="text-xs font-medium text-accent hover:text-accent/80 motion-safe:transition-colors"
            >
              {showPrompt ? "Hide" : "Show"} assembled system prompt
            </button>
            {showPrompt && (
              <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap rounded-lg border border-border-subtle bg-bg-surface p-3 font-mono text-[11px] leading-relaxed text-text-secondary">
                {preview.system_prompt || "(empty)"}
              </pre>
            )}
          </div>
        </div>
      )}
    </Card>
  );
}
