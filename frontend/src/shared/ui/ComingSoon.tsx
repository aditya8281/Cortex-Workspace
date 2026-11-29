"use client";

import { type ReactNode } from "react";
import { cn } from "@/shared/lib/utils";

interface ComingSoonProps {
  title: string;
  description: string;
  version: string;
  icon?: ReactNode;
  className?: string;
  features?: { icon: ReactNode; title: string; description: string }[];
}

export function ComingSoon({
  title,
  description,
  version,
  icon,
  className,
  features,
}: ComingSoonProps) {
  return (
    <div className="flex h-dvh items-center justify-center bg-bg-base">
      <div
        className={cn(
          "flex flex-col items-center justify-center px-6 py-24 text-center max-w-lg mx-auto",
          className,
        )}
      >
        {icon && (
          <div className="mb-5 flex h-14 w-14 items-center justify-center rounded-xl bg-bg-surface text-text-muted">
            {icon}
          </div>
        )}
        <h1 className="text-headline font-semibold text-text-primary mb-2">
          {title}
        </h1>
        <p className="text-sm text-text-secondary mb-4 leading-relaxed max-w-sm">
          {description}
        </p>
        <span className="inline-flex items-center rounded-full bg-accent/10 px-3 py-1 text-xs font-mono font-semibold text-accent">
          {version}
        </span>
        {features && features.length > 0 && (
          <div className="mt-8 w-full max-w-lg">
            <h2 className="text-sm font-semibold text-text-primary mb-3">Planned features</h2>
            <ul className="space-y-3 text-left">
              {features.map((feature, index) => (
                <li key={index} className="flex gap-3 text-sm text-text-secondary">
                  <span className="flex h-5 w-5 items-center justify-center shrink-0 text-text-muted">{feature.icon}</span>
                  <div>
                    <p className="font-medium text-text-primary">{feature.title}</p>
                    <p className="text-xs text-text-muted">{feature.description}</p>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}
