"use client";

import { useEffect, useRef, useState, useCallback, forwardRef, useImperativeHandle } from "react";
import type { ReactNode } from "react";
import { cn } from "@/shared/lib/utils";
import { CopyIcon, CheckIcon, ChevronDownIcon, MinimizeIcon, MaximizeIcon } from "@/shared/ui/icons";

export interface CodeEditorProps {
  value: string;
  onChange: (value: string) => void;
  language?: string;
  theme?: "light" | "dark";
  readOnly?: boolean;
  placeholder?: string;
  showLineNumbers?: boolean;
  showCopyButton?: boolean;
  maxHeight?: string;
  minHeight?: string;
  fontSize?: number;
  fontFamily?: string;
  tabSize?: number;
  wrap?: boolean;
  highlightLine?: number;
  className?: string;
  onCopy?: () => void;
  "aria-label"?: string;
}

const LANGUAGES = [
  "typescript",
  "javascript",
  "python",
  "rust",
  "go",
  "json",
  "yaml",
  "markdown",
  "bash",
  "sql",
  "html",
  "css",
  "dockerfile",
] as const;

export const CodeEditor = forwardRef<any, CodeEditorProps>((props, ref) => {
  const {
    value,
    onChange,
    language = "typescript",
    theme = "dark",
    readOnly = false,
    placeholder = "Start typing...",
    showLineNumbers = true,
    showCopyButton = true,
    maxHeight = "400px",
    minHeight = "200px",
    fontSize = 13,
    fontFamily = "JetBrains Mono, ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace",
    tabSize = 2,
    wrap = true,
    highlightLine,
    className,
    onCopy,
    "aria-label": ariaLabel = "Code editor",
  } = props;

  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useImperativeHandle(ref, () => ({
    focus: () => {
      textareaRef.current?.focus();
    },
    getValue: () => value,
  }));
  const [copied, setCopied] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [showLanguageMenu, setShowLanguageMenu] = useState(false);

  const handleCopy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
      onCopy?.();
    } catch (err) {
      console.error("Failed to copy:", err);
    }
  }, [value, onCopy]);

  const handleKeyDown = useCallback((e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Tab" && !readOnly) {
      e.preventDefault();
      const start = e.currentTarget.selectionStart;
      const end = e.currentTarget.selectionEnd;
      const spaces = " ".repeat(2);
      const newValue = value.slice(0, start) + spaces + value.slice(end);
      onChange(newValue);
      setTimeout(() => {
        if (textareaRef.current) {
          textareaRef.current.selectionStart = textareaRef.current.selectionEnd = start + 2;
        }
      }, 0);
    }
  }, [readOnly, value, onChange]);

  const handleChange = useCallback((e: React.ChangeEvent<HTMLTextAreaElement>) => {
    onChange(e.target.value);
  }, [onChange]);

  const handleLanguageChange = (lang: string) => {
    setShowLanguageMenu(false);
    // Language change would typically trigger syntax highlighting update
  };

  return (
    <div
      ref={isFullscreen ? undefined : undefined}
      className={cn(
        "relative flex flex-col rounded-lg border border-border-subtle bg-bg-elevated overflow-hidden",
        "font-mono",
        isFullscreen && "fixed inset-0 z-50 rounded-none border-none",
        className,
      )}
      style={{
        maxHeight: isFullscreen ? "100vh" : maxHeight,
        minHeight: isFullscreen ? "100vh" : minHeight,
        fontSize: `${fontSize}px`,
        fontFamily,
      }}
      role="textbox"
      aria-label={ariaLabel}
      aria-multiline="true"
      aria-readonly={readOnly}
    >
      {/* Toolbar */}
      <div className="flex items-center justify-between px-3 py-2 border-b border-border-subtle bg-bg-surface/50 flex-wrap gap-2">
        <div className="flex items-center gap-2">
          {/* Language selector */}
          <div className="relative">
            <button
              type="button"
              onClick={() => setShowLanguageMenu(!showLanguageMenu)}
              className="flex items-center gap-1.5 px-2 py-1 rounded text-xs font-medium text-text-secondary bg-bg-elevated border border-border-subtle hover:bg-bg-hover hover:text-text-primary motion-safe:transition-colors"
              aria-haspopup="listbox"
              aria-expanded={showLanguageMenu}
              aria-label="Select language"
            >
              <span className="font-mono">{language}</span>
              <ChevronDownIcon size={10} className={cn("text-text-muted", showLanguageMenu && "rotate-180")} />
            </button>
            {showLanguageMenu && (
              <div className="absolute top-full left-0 mt-1 min-w-[140px] rounded-lg border border-border-subtle bg-bg-elevated shadow-elevated py-1 z-10 animate-fade-in">
                {LANGUAGES.map((lang) => (
                  <button
                    key={lang}
                    onClick={() => handleLanguageChange(lang)}
                    className={cn(
                      "w-full px-3 py-1.5 text-left text-xs font-mono",
                      "hover:bg-bg-hover",
                      language === lang && "bg-accent/10 text-accent-red",
                    )}
                    role="option"
                    aria-selected={language === lang}
                  >
                    {lang}
                  </button>
                ))}
              </div>
            )}
          </div>

          {highlightLine && (
            <span className="px-2 py-1 rounded text-[10px] font-mono text-text-muted bg-bg-surface border border-border-subtle">
              Line {highlightLine}
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5 ml-auto">
          {showCopyButton && value && (
            <button
              onClick={handleCopy}
              className={cn(
                "flex items-center gap-1.5 px-2 py-1.5 rounded text-xs font-medium",
                "text-text-muted hover:text-text-primary",
                "bg-bg-elevated border border-border-subtle",
                "hover:bg-bg-hover motion-safe:transition-colors",
                "disabled:opacity-50",
              )}
              aria-label="Copy to clipboard"
              disabled={!value}
            >
              {copied ? <CheckIcon size={12} /> : <CopyIcon size={12} />}
              <span>{copied ? "Copied" : "Copy"}</span>
            </button>
          )}

          <button
            onClick={() => setIsFullscreen(!isFullscreen)}
            className="p-1.5 rounded text-text-muted hover:text-text-primary hover:bg-bg-hover motion-safe:transition-colors"
            aria-label={isFullscreen ? "Exit fullscreen" : "Enter fullscreen"}
          >
            {isFullscreen ? <MinimizeIcon size={14} /> : <MaximizeIcon size={14} />}
          </button>
        </div>
      </div>

      {/* Language dropdown portal */}
      {showLanguageMenu && (
        <div
          className="fixed inset-0 z-40"
          onClick={() => setShowLanguageMenu(false)}
          aria-hidden="true"
        />
      )}

      {/* Editor */}
      <div className={cn("flex-1 relative overflow-auto", isFullscreen && "h-[calc(100vh-48px)]")}>
        <textarea
          ref={textareaRef}
          value={value}
          onChange={handleChange}
          onKeyDown={handleKeyDown}
          readOnly={readOnly}
          placeholder={placeholder}
          spellCheck={false}
          className={cn(
            "w-full h-full p-4 resize-none outline-none",
            "bg-transparent text-text-primary placeholder:text-text-muted/60",
            "selection:bg-accent-red/30",
            showLineNumbers && "pl-12",
            !wrap && "whitespace-pre",
            "tab-size-2",
          )}
          style={{
            fontSize: `${fontSize}px`,
            fontFamily,
            tabSize,
            lineHeight: 1.6,
          }}
          aria-label={ariaLabel}
          aria-multiline="true"
          aria-readonly={readOnly}
        />
        
        {/* Line numbers */}
        {showLineNumbers && (
          <div
            className="absolute left-0 top-0 bottom-0 w-10 flex flex-col items-end pr-2 pt-4"
            aria-hidden="true"
            style={{
              fontSize: `${fontSize}px`,
              lineHeight: 1.6,
              fontFamily,
            }}
          >
            {value.split("\n").map((_, i) => (
              <div
                key={i}
                className={cn(
                  "w-full h-[1.6em] text-right pr-2 text-[10px] font-mono select-none",
                  "text-text-muted/40",
                  highlightLine === i + 1 && "text-accent-red font-medium",
                )}
              >
                {i + 1}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Status bar */}
      <div className="flex items-center justify-between px-3 py-1.5 border-t border-border-subtle bg-bg-surface/50 text-[10px] text-text-muted">
        <div className="flex items-center gap-3">
          <span className="font-mono">{value.split("\n").length} lines</span>
          <span className="font-mono">{value.length} chars</span>
          <span className="px-1.5 py-0.5 rounded text-text-muted bg-bg-elevated border border-border-subtle">
            {language}
          </span>
        </div>
        <div className="flex items-center gap-2">
          <span>{wrap ? "⎋ Wrap" : "No wrap"}</span>
          <span>Spaces: {tabSize}</span>
          <span>UTF-8</span>
        </div>
      </div>
    </div>
  );
});

CodeEditor.displayName = "CodeEditor";
