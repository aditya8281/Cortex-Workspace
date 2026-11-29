"use client";

import { cn } from "@/shared/lib/utils";
import type { ReactNode } from "react";
import { ChevronRightIcon, ChevronDownIcon, FolderIcon, FileIcon, CodeFileIcon, ImageIcon, DocumentIcon } from "@/shared/ui/icons";

export interface TreeNode<T = any> {
  id: string;
  label: string;
  icon?: ReactNode;
  children?: TreeNode[];
  data?: T;
  disabled?: boolean;
  loading?: boolean;
  expanded?: boolean;
  selected?: boolean;
  hasChildren?: boolean;
}

interface TreeViewProps {
  nodes: TreeNode[];
  onSelect?: (node: TreeNode, event: React.MouseEvent) => void;
  onExpand?: (node: TreeNode, expanded: boolean) => void;
  onLoadChildren?: (node: TreeNode) => Promise<TreeNode[]>;
  selectedKeys?: Set<string>;
  expandedKeys?: Set<string>;
  onSelectionChange?: (keys: Set<string>) => void;
  onExpansionChange?: (keys: Set<string>) => void;
  multiSelect?: boolean;
  showCheckboxes?: boolean;
  allowExpandOnClick?: boolean;
  renderNode?: (node: TreeNode, props: { isExpanded: boolean; isSelected: boolean; depth: number }) => ReactNode;
  className?: string;
  emptyMessage?: string;
  indentSize?: number;
}

function TreeNodeComponent<T>({
  node,
  depth = 0,
  onSelect,
  onExpand,
  onLoadChildren,
  selectedKeys,
  expandedKeys,
  onSelectionChange,
  onExpansionChange,
  multiSelect,
  showCheckboxes,
  allowExpandOnClick,
  renderNode,
  indentSize = 16,
}: {
  node: TreeNode<T>;
  depth: number;
  onSelect?: (node: TreeNode, event: React.MouseEvent) => void;
  onExpand?: (node: TreeNode, expanded: boolean) => void;
  onLoadChildren?: (node: TreeNode) => Promise<TreeNode[]>;
  selectedKeys: Set<string>;
  expandedKeys: Set<string>;
  onSelectionChange?: (keys: Set<string>) => void;
  onExpansionChange?: (keys: Set<string>) => void;
  multiSelect?: boolean;
  showCheckboxes?: boolean;
  allowExpandOnClick?: boolean;
  renderNode?: (node: TreeNode, props: { isExpanded: boolean; isSelected: boolean; depth: number }) => ReactNode;
  indentSize: number;
}) {
  const isExpanded = expandedKeys.has(node.id);
  const isSelected = selectedKeys.has(node.id);
  const hasChildren = node.children && node.children.length > 0;
  const isLoading = node.loading;
  const canExpand = hasChildren || node.hasChildren;

  const handleToggleExpand = async () => {
    if (!canExpand) return;
    
    const newExpanded = !isExpanded;
    const newExpandedKeys = new Set(expandedKeys);
    if (newExpanded) {
      newExpandedKeys.add(node.id);
    } else {
      newExpandedKeys.delete(node.id);
    }
    
    onExpansionChange?.(newExpandedKeys);
    onExpand?.(node, newExpanded);

    if (newExpanded && node.hasChildren && (!node.children || node.children.length === 0) && onLoadChildren) {
      try {
        const children = await onLoadChildren(node);
      } catch (error) {
        console.error("Failed to load children:", error);
      }
    }
  };

  const handleSelect = (e: React.MouseEvent) => {
    e.stopPropagation();
    if (!onSelectionChange) return;
    
    const newSelection = new Set(selectedKeys);
    if (isSelected) {
      newSelection.delete(node.id);
    } else {
      if (!multiSelect) {
        newSelection.clear();
      }
      newSelection.add(node.id);
    }
    onSelectionChange(newSelection);
    onSelect?.(node, e as React.MouseEvent);
  };

  const handleClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (allowExpandOnClick && canExpand) {
      e.stopPropagation();
      handleToggleExpand();
    } else if (!showCheckboxes) {
      handleSelect(e);
    }
  };

  const handleCheckboxChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    e.stopPropagation();
    if (!onSelectionChange) return;
    
    const newSelection = new Set(selectedKeys);
    if (e.target.checked) {
      if (!multiSelect) {
        newSelection.clear();
      }
      newSelection.add(node.id);
    } else {
      newSelection.delete(node.id);
    }
    onSelectionChange(newSelection);
  };

    return (
    <div>
      <div
        className={cn(
          "flex items-center gap-2 rounded px-2 py-1.5",
          "hover:bg-bg-hover transition-colors",
          "cursor-pointer select-none",
        )}
        style={{ paddingLeft: `${depth * indentSize + 8}px` }}
        onClick={handleClick}
        role="treeitem"
        aria-expanded={canExpand ? isExpanded : undefined}
        aria-selected={isSelected}
        aria-disabled={node.disabled}
        aria-level={depth + 1}
        aria-setsize={1}
        aria-posinset={1}
      >
        {canExpand && (
          <button
            onClick={(e) => {
              e.stopPropagation();
              handleToggleExpand();
            }}
            className="flex h-6 w-6 items-center justify-center rounded hover:bg-bg-hover transition-colors"
            aria-label={isExpanded ? "Collapse" : "Expand"}
            aria-expanded={isExpanded}
          >
            {isExpanded ? <ChevronDownIcon size={12} /> : <ChevronRightIcon size={12} />}
          </button>
        )}
        {!canExpand && <span className="w-5" />}
        
        {showCheckboxes && (
          <>
            <label className="sr-only">Select {node.label}</label>
            <input
              type="checkbox"
              checked={isSelected}
              onChange={handleCheckboxChange}
              className="h-4 w-4 rounded border-border-subtle text-accent-red focus:ring-accent-red/40"
              aria-label={`Select ${node.label}`}
            />
          </>
        )}
        
        {renderNode ? (
          renderNode(node, { isExpanded, isSelected, depth })
        ) : (
          <>
            <span className="flex items-center gap-1.5" aria-hidden="true">
              {node.icon || (
                canExpand
                  ? <FolderIcon size={14} className="text-text-muted" />
                  : node.label.endsWith(".ts") || node.label.endsWith(".tsx")
                  ? <CodeFileIcon size={14} className="text-text-muted" />
                  : node.label.endsWith(".png") || node.label.endsWith(".jpg") || node.label.endsWith(".svg")
                  ? <ImageIcon size={14} className="text-text-muted" />
                  : node.label.endsWith(".md") || node.label.endsWith(".txt")
                  ? <DocumentIcon size={14} className="text-text-muted" />
                  : <FileIcon size={14} className="text-text-muted" />
              )}
            </span>
            <span className="truncate text-sm text-text-primary">{node.label}</span>
          </>
        )}
      </div>
      
      {isExpanded && canExpand ? (
        <div role="group" className="overflow-hidden">
          {node.children?.map((child) => (
            <TreeNodeComponent
              key={child.id}
              node={child}
              depth={depth + 1}
              onSelect={onSelect}
              onExpand={onExpand}
              onLoadChildren={onLoadChildren}
              selectedKeys={selectedKeys}
              expandedKeys={expandedKeys}
              onSelectionChange={onSelectionChange}
              onExpansionChange={onExpansionChange}
              multiSelect={multiSelect}
              showCheckboxes={showCheckboxes}
              allowExpandOnClick={allowExpandOnClick}
              renderNode={renderNode}
              indentSize={indentSize}
            />
          ))}
        </div>
      ) : null}
    </div>
  );
}

export function TreeView<T>({
  nodes,
  onSelect,
  onExpand,
  onLoadChildren,
  selectedKeys = new Set(),
  expandedKeys = new Set(),
  onSelectionChange,
  onExpansionChange,
  multiSelect = false,
  showCheckboxes = false,
  allowExpandOnClick = false,
  renderNode,
  className,
  emptyMessage = "No items to display",
  indentSize = 16,
}: TreeViewProps) {
  if (nodes.length === 0) {
    return (
      <div className={cn("flex items-center justify-center py-12 text-text-muted", className)}>
        <div className="flex flex-col items-center gap-3 text-center">
          <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.2" className="text-text-muted/40">
            <path d="M3 9l9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" strokeWidth="1.5" />
            <polyline points="9 22 9 12 15 12" strokeWidth="1.5" />
          </svg>
          <p className="text-sm text-text-muted">{emptyMessage}</p>
        </div>
      </div>
    );
  }

  return (
    <div className={cn("tree-view", className)} role="tree" aria-multiselectable={multiSelect}>
      {nodes.map((node) => (
        <TreeNodeComponent
          key={node.id}
          node={node}
          depth={0}
          onSelect={onSelect}
          onExpand={onExpand}
          onLoadChildren={onLoadChildren}
          selectedKeys={selectedKeys}
          expandedKeys={expandedKeys}
          onSelectionChange={onSelectionChange}
          onExpansionChange={onExpansionChange}
          multiSelect={multiSelect}
          showCheckboxes={showCheckboxes}
          allowExpandOnClick={allowExpandOnClick}
          renderNode={renderNode}
          indentSize={indentSize}
        />
      ))}
    </div>
  );
}
