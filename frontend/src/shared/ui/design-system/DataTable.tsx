"use client";

import { cn } from "@/shared/lib/utils";
import { useState, useMemo, useCallback } from "react";
import type { ReactNode } from "react";
import { ChevronUpIcon, ChevronDownIcon, ChevronRightIcon, CheckIcon, MinusIcon } from "@/shared/ui/icons";

export interface Column<T> {
  key: string;
  header: string;
  render?: (row: T, index: number) => ReactNode;
  sortable?: boolean;
  width?: string;
  align?: "left" | "center" | "right";
  className?: string;
}

export interface DataTableProps<T> {
  columns: Column<T>[];
  data: T[];
  keyExtractor: (row: T) => string;
  sortBy?: string;
  sortDirection?: "asc" | "desc";
  onSort?: (key: string, direction: "asc" | "desc") => void;
  selectable?: boolean;
  selectedKeys?: Set<string>;
  onSelectionChange?: (keys: Set<string>) => void;
  emptyState?: React.ReactNode;
  loading?: boolean;
  loadingVariant?: "spinner" | "skeleton";
  striped?: boolean;
  hoverable?: boolean;
  compact?: boolean;
  className?: string;
  rowClassName?: (row: T, index: number) => string;
  onRowClick?: (row: T, event: React.MouseEvent) => void;
}

function Checkbox({ checked, indeterminate, disabled, onChange }: {
  checked: boolean;
  indeterminate?: boolean;
  disabled?: boolean;
  onChange?: (checked: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={indeterminate ? "mixed" : checked}
      aria-disabled={disabled}
      onClick={() => !disabled && onChange?.(!checked)}
      disabled={disabled}
      className={cn(
        "relative flex h-4 w-4 items-center justify-center rounded border border-border-subtle",
        "bg-bg-surface text-accent-red",
        "hover:bg-bg-hover transition-colors",
        "disabled:opacity-50 disabled:cursor-not-allowed",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent-red/40 focus-visible:ring-offset-2",
      )}
    >
      {checked && <CheckIcon className="h-3 w-3" />}
      {indeterminate && <MinusIcon className="h-1 w-3" />}
    </button>
  );
}

export function DataTable<T>({
  columns,
  data,
  keyExtractor,
  sortBy,
  sortDirection,
  onSort,
  selectable = false,
  selectedKeys = new Set(),
  onSelectionChange,
  emptyState,
  loading = false,
  loadingVariant = "skeleton",
  striped = true,
  hoverable = true,
  compact = false,
  className,
  rowClassName,
  onRowClick,
}: DataTableProps<T>) {
  const allSelected = data.length > 0 && data.every((row) => selectedKeys.has(keyExtractor(row)));
  const someSelected = data.some((row) => selectedKeys.has(keyExtractor(row))) && !allSelected;

  const handleSelectAll = () => {
    if (!onSelectionChange) return;
    if (allSelected) {
      onSelectionChange(new Set());
    } else {
      onSelectionChange(new Set(data.map(keyExtractor)));
    }
  };

  if (loading) {
    return (
      <div className={cn("rounded-lg border border-border-subtle bg-bg-elevated", className)}>
        <div className="overflow-x-auto">
          <table className="w-full border-collapse" role="grid">
            <thead>
              <tr className="border-b border-border-subtle">
                {selectable && <th className="p-3 w-12" />}
                {columns.map((col) => (
                  <th
                    key={col.key}
                    className={cn(
                      "p-3 text-left text-xs font-semibold text-text-muted uppercase tracking-wider",
                      col.align === "center" && "text-center",
                      col.align === "right" && "text-right",
                      col.className,
                    )}
                    style={{ width: col.width }}
                  >
                    {col.header}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...Array(5)].map((_, i) => (
                <tr key={i} className="border-b border-border-subtle">
                  {selectable && <td className="p-3" />}
                  {columns.map(() => (
                    <td key={Math.random()} className="p-3">
                      <div className="h-4 bg-bg-surface rounded animate-pulse w-3/4" />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    );
  }

  if (data.length === 0) {
    return (
      <div className={cn("rounded-lg border border-border-subtle bg-bg-elevated", className)}>
        <div className="p-12 text-center">
          {emptyState || (
            <div className="flex flex-col items-center gap-3 text-text-muted">
              <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" className="text-text-muted/40">
                <path d="M3 3h18v18H3z" strokeWidth="1.5" />
                <path d="M3 9h18" strokeWidth="1.5" />
                <path d="M9 3v18" strokeWidth="1.5" />
              </svg>
              <p className="text-sm text-text-muted">No data available</p>
            </div>
          )}
        </div>
      </div>
    );
  }

  const sortedData = useMemo(() => {
    if (!sortBy || !onSort) return data;
    return [...data].sort((a, b) => {
      const aVal = (a as any)[sortBy];
      const bVal = (b as any)[sortBy];
      if (aVal === bVal) return 0;
      const direction = sortDirection === "asc" ? 1 : -1;
      return aVal > bVal ? direction : -direction;
    });
  }, [data, sortBy, sortDirection, onSort]);

  const handleRowClick = (row: T, event: React.MouseEvent<HTMLTableRowElement>) => {
    if (onRowClick) {
      onRowClick(row, event);
    }
  };

  const handleSelectRow = (rowKey: string, event: React.MouseEvent) => {
    event.stopPropagation();
    if (!onSelectionChange) return;
    const newSelection = new Set(selectedKeys);
    if (newSelection.has(rowKey)) {
      newSelection.delete(rowKey);
    } else {
      newSelection.add(rowKey);
    }
    onSelectionChange(newSelection);
  };

  return (
    <div className={cn("rounded-lg border border-border-subtle bg-bg-elevated overflow-hidden", className)}>
      <div className="overflow-x-auto">
        <table className="w-full border-collapse" role="grid">
          <thead>
            <tr className={cn("border-b border-border-subtle bg-bg-surface/50", "sticky top-0 z-10")}>
              {selectable && (
                <th className="p-3 w-12" scope="col">
                  <Checkbox
                    checked={allSelected}
                    indeterminate={someSelected}
                    onChange={handleSelectAll}
                  />
                </th>
              )}
              {columns.map((col) => (
                <th
                  key={col.key}
                  scope="col"
                  className={cn(
                    "p-3 text-left text-xs font-semibold text-text-muted uppercase tracking-wider",
                    "cursor-pointer select-none",
                    col.align === "center" && "text-center",
                    col.align === "right" && "text-right",
                    col.sortable && "hover:text-text-primary",
                    col.className,
                  )}
                  style={{ width: col.width }}
                  onClick={() => col.sortable && onSort?.(col.key, sortBy === col.key && sortDirection === "asc" ? "desc" : "asc")}
                  aria-sort={sortBy === col.key ? (sortDirection === "asc" ? "ascending" : "descending") : "none"}
                >
                  <div className="flex items-center gap-1.5">
                    {col.header}
                    {col.sortable && (
                      <span className="flex items-center" aria-hidden="true">
                        {sortBy === col.key ? (
                          sortDirection === "asc" ? <ChevronUpIcon size={12} /> : <ChevronDownIcon size={12} />
                        ) : (
                          <ChevronUpIcon size={12} className="opacity-30" />
                        )}
                      </span>
                    )}
                  </div>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {sortedData.map((row, index) => {
              const rowKey = keyExtractor(row);
              const isSelected = selectedKeys.has(rowKey);
              return (
                <tr
                  key={rowKey}
                  className={cn(
                    "border-b border-border-subtle transition-colors",
                    "last:border-b-0",
                    hoverable && "hover:bg-bg-hover/50",
                    striped && index % 2 === 1 && "bg-bg-surface/30",
                    compact && "h-10",
                    isSelected && "bg-accent/5",
                    rowClassName?.(row, index),
                    onRowClick && "cursor-pointer",
                  )}
                  onClick={(e) => handleRowClick(row, e as React.MouseEvent<HTMLTableRowElement>)}
                  onDoubleClick={(e) => e.stopPropagation()}
                >
                  {selectable && (
                    <td className="p-3">
                      <Checkbox
                        checked={isSelected}
                        onChange={() => handleSelectRow(keyExtractor(row), {} as React.MouseEvent)}
                      />
                    </td>
                  )}
                  {columns.map((col) => (
                    <td
                      key={col.key}
                      className={cn(
                        "p-3",
                        col.align === "center" && "text-center",
                        col.align === "right" && "text-right",
                        col.className,
                      )}
                      onClick={(e) => e.stopPropagation()}
                    >
                      {col.render ? col.render(row, index) : (row as any)[col.key]}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
