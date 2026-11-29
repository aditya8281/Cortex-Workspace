"use client";

import { cn } from "@/shared/lib/utils";
import type { ReactNode } from "react";

export interface TabItem {
  key: string;
  label: string;
  icon?: ReactNode;
  badge?: string | number;
  disabled?: boolean;
}

interface TabBarProps {
  tabs: TabItem[];
  activeKey: string;
  onChange: (key: string) => void;
  variant?: "pills" | "underline" | "bordered";
  size?: "sm" | "md" | "lg";
  className?: string;
  ariaLabel?: string;
  showBadges?: boolean;
}

export function TabBar({
  tabs,
  activeKey,
  onChange,
  variant = "pills",
  size = "md",
  className,
  ariaLabel = "Tabs",
  showBadges = true,
}: TabBarProps) {
  const sizeClasses = {
    sm: "px-2.5 py-1.5 text-[11px]",
    md: "px-3 py-2 text-xs",
    lg: "px-4 py-2.5 text-sm",
  };

  const variantClasses = {
    pills: "rounded-lg",
    underline: "rounded-none border-b-2",
    bordered: "rounded-lg border",
  };

  const activeStyles = {
    pills: "bg-accent/10 text-text-primary",
    underline: "border-accent-red text-text-primary",
    bordered: "bg-accent/5 border-accent/30 text-text-primary",
  };

  const inactiveStyles = {
    pills: "text-text-muted hover:text-text-secondary hover:bg-bg-surface",
    underline: "text-text-muted hover:text-text-secondary border-transparent",
    bordered: "text-text-muted hover:text-text-secondary hover:border-border-default",
  };

  return (
    <div
      role="tablist"
      aria-label={ariaLabel}
      className={cn(
        "flex items-center gap-1",
        variant === "underline" && "border-b border-border-subtle",
        className,
      )}
    >
      {tabs.map((tab) => (
        <button
          key={tab.key}
          role="tab"
          aria-selected={activeKey === tab.key}
          aria-disabled={tab.disabled}
          onClick={() => !tab.disabled && onChange(tab.key)}
          disabled={tab.disabled}
          className={cn(
            "flex items-center gap-1.5 font-medium motion-safe:transition-all motion-safe:duration-150",
            "focus:outline-none focus-visible:ring-2 focus-visible:ring-accent-red/40 focus-visible:ring-offset-2 focus-visible:ring-offset-bg-base",
            sizeClasses[size],
            variantClasses[variant],
            activeKey === tab.key ? activeStyles[variant] : inactiveStyles[variant],
            tab.disabled && "opacity-50 cursor-not-allowed",
          )}
        >
          {tab.icon && <span className="flex-shrink-0" aria-hidden="true">{tab.icon}</span>}
          <span>{tab.label}</span>
          {showBadges && tab.badge !== undefined && tab.badge !== "" && (
            <span
              className={cn(
                "flex items-center justify-center min-w-[18px] h-4 rounded-full px-1.5 text-[10px] font-medium",
                activeKey === tab.key
                  ? "bg-accent-red text-void"
                  : "bg-bg-surface text-text-muted",
              )}
            >
              {tab.badge}
            </span>
          )}
        </button>
      ))}
    </div>
  );
}
