"use client";

import { cn } from "@/shared/lib/utils";
import type { ReactNode } from "react";

interface LoadingStateProps {
  variant?: "spinner" | "skeleton" | "dots" | "pulse";
  size?: "sm" | "md" | "lg" | "xl";
  text?: string;
  className?: string;
  showText?: boolean;
}

export function LoadingState({
  variant = "spinner",
  size = "md",
  text,
  className,
  showText = true,
}: LoadingStateProps) {
  const sizeClasses = {
    spinner: {
      sm: "h-4 w-4 border-[2px]",
      md: "h-6 w-6 border-[2px]",
      lg: "h-8 w-8 border-[3px]",
      xl: "h-12 w-12 border-[3px]",
    },
    dots: {
      sm: "h-1.5 w-1.5",
      md: "h-2 w-2",
      lg: "h-3 w-3",
      xl: "h-4 w-4",
    },
    pulse: {
      sm: "h-3 w-full",
      md: "h-4 w-full",
      lg: "h-6 w-full",
      xl: "h-8 w-full",
    },
    skeleton: {
      sm: "h-3",
      md: "h-4",
      lg: "h-6",
      xl: "h-8",
    },
  };

  const textSizeClasses = {
    sm: "text-xs",
    md: "text-sm",
    lg: "text-base",
    xl: "text-lg",
  };

  const Spinner = () => (
    <svg
      className={cn(
        "animate-spin text-accent-red",
        sizeClasses.spinner[size],
      )}
      xmlns="http://www.w3.org/2000/svg"
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={size === "sm" ? 3 : 2.5}
      aria-hidden="true"
    >
      <circle
        className="opacity-25"
        cx="12"
        cy="12"
        r="10"
        stroke="currentColor"
        strokeWidth={size === "sm" ? 3 : 2.5}
      />
      <path
        className="opacity-75"
        fill="currentColor"
        d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
      />
    </svg>
  );

  const Dots = () => (
    <div className="flex items-center gap-1" aria-hidden="true">
      {[0, 1, 2].map((i) => (
        <div
          key={i}
          className={cn(
            "rounded-full bg-accent-red animate-bounce",
            sizeClasses.dots[size],
          )}
          style={{ animationDelay: `${i * 150}ms` }}
        />
      ))}
    </div>
  );

  const Pulse = () => (
    <div
      className={cn(
        "rounded bg-gradient-to-r from-accent-cyan/20 via-accent-cyan/5 to-accent-cyan/20 bg-[length:200%_100%] animate-pulse",
        sizeClasses.pulse[size],
      )}
      aria-hidden="true"
    />
  );

  const Skeleton = ({ width = "100%" }: { width?: string }) => (
    <div
      className={cn(
        "rounded bg-gradient-to-r from-bg-surface via-bg-hover to-bg-surface bg-[length:200%_100%] animate-pulse",
        sizeClasses.skeleton[size],
      )}
      style={{ width }}
      aria-hidden="true"
    />
  );

  const loader = {
    spinner: <Spinner />,
    dots: <Dots />,
    pulse: <Pulse />,
    skeleton: <Skeleton width="200px" />,
  }[variant];

  return (
    <div className={cn("flex flex-col items-center justify-center gap-3", className)}>
      <div className="flex items-center justify-center" aria-hidden="true">
        {loader}
      </div>
      {showText && text && (
        <p className={cn("text-text-muted font-medium", textSizeClasses[size])}>
          {text}
        </p>
      )}
    </div>
  );
}

// Full-page loading overlay
export function LoadingOverlay({
  text = "Loading...",
  variant = "spinner",
  size = "lg",
}: {
  text?: string;
  variant?: "spinner" | "dots" | "pulse";
  size?: "sm" | "md" | "lg" | "xl";
}) {
  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-bg-base/95 backdrop-blur-sm"
      role="status"
      aria-live="polite"
      aria-label={text}
    >
      <LoadingState variant={variant} size={size} text={text} />
    </div>
  );
}

// Inline loading for buttons/actions
export function InlineLoading({
  size = "sm",
}: {
  size?: "sm" | "md";
}) {
  return <LoadingState variant="spinner" size={size} showText={false} />;
}
