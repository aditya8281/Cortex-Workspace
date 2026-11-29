"use client";

import { useState } from "react";
import { CodeIcon, BrainIcon, GlobeIcon, SettingsIcon, ZapIcon, SparklesIcon } from "@/shared/ui/icons";
import { ComingSoon } from "@/shared/ui/ComingSoon";

type TabKey = "github" | "lsp" | "skills" | "mcp";

const TABS: { key: TabKey; label: string; icon: React.ReactNode; status: "live" | "soon" }[] = [
  { key: "github", label: "GitHub", icon: <GlobeIcon size={14} />, status: "live" },
  { key: "lsp", label: "LSP", icon: <CodeIcon size={14} />, status: "soon" },
  { key: "skills", label: "Skills", icon: <BrainIcon size={14} />, status: "soon" },
  { key: "mcp", label: "MCP", icon: <SettingsIcon size={14} />, status: "soon" },
];

const LSP_FEATURES = [
  {
    icon: <CodeIcon size={16} />,
    title: "Multi-Language Support",
    description: "TypeScript, Python, Go, Rust, and more via language servers",
  },
  {
    icon: <ZapIcon size={16} />,
    title: "Real-time Diagnostics",
    description: "Inline errors, warnings, and hints as you type",
  },
  {
    icon: <SparklesIcon size={16} />,
    title: "Code Intelligence",
    description: "Go-to-definition, find references, hover documentation",
  },
  {
    icon: <SettingsIcon size={16} />,
    title: "Server Management",
    description: "Configure, install, and manage LSP servers per project",
  },
];

const SKILLS_FEATURES = [
  {
    icon: <BrainIcon size={16} />,
    title: "Skill Development Kit",
    description: "Create custom skills with TypeScript and a simple manifest",
  },
  {
    icon: <CodeIcon size={16} />,
    title: "Skill Registry",
    description: "Browse, install, and manage community and local skills",
  },
  {
    icon: <ZapIcon size={16} />,
    title: "Execution Sandbox",
    description: "Securely run skills with resource limits and permissions",
  },
  {
    icon: <SettingsIcon size={16} />,
    title: "Marketplace Integration",
    description: "Publish and discover skills from the community",
  },
];

const MCP_FEATURES = [
  {
    icon: <GlobeIcon size={16} />,
    title: "MCP Server Registry",
    description: "Add, configure, and manage Model Context Protocol servers",
  },
  {
    icon: <CodeIcon size={16} />,
    title: "Tool Exposure",
    description: "Expose local tools and resources to connected LLMs",
  },
  {
    icon: <SparklesIcon size={16} />,
    title: "Resource Templates",
    description: "Dynamic resources with URI templates and parameters",
  },
  {
    icon: <SettingsIcon size={16} />,
    title: "Authentication & Permissions",
    description: "OAuth, API keys, and fine-grained access control",
  },
];

export default function CodePage() {
  const [activeTab, setActiveTab] = useState<TabKey>("github");

  return (
    <div className="flex h-full flex-col">
      {/* Tabs */}
      <div className="flex gap-1 border-b border-border-subtle px-4">
        {TABS.map((t) => (
          <button
            key={t.key}
            onClick={() => setActiveTab(t.key)}
            className={`relative flex items-center gap-1.5 px-3 py-2.5 text-xs font-medium motion-safe:transition-colors motion-safe:duration-150 ${
              activeTab === t.key
                ? "text-text-primary after:absolute after:bottom-0 after:left-2 after:right-2 after:h-0.5 after:rounded-full after:bg-accent-red"
                : "text-text-muted hover:text-text-secondary"
            }`}
          >
            {t.icon}
            {t.label}
            {t.status === "soon" && (
              <span className="ml-1.5 rounded-full bg-accent-cyan/10 px-1.5 py-0.5 text-[10px] text-accent-cyan">v1.12</span>
            )}
          </button>
        ))}
      </div>

      {/* Content */}
      <div className="flex-1 overflow-y-auto p-6">
        {activeTab === "github" && (
          <div className="flex flex-col items-center justify-center h-full text-center">
            <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" className="text-text-muted mb-4">
              <path d="M9 19c-5 1.5-5-2.5-7-3m14 6v-3.87a3.37 3.37 0 0 0-.94-2.61c3.14-.35 6.44-1.54 6.44-7A5.44 5.44 0 0 0 20 4.77 5.07 5.07 0 0 0 19.91 1S18.73.65 16 2.48a13.38 13.38 0 0 0-7 0C6.27.65 5.09 1 5.09 1A5.07 5.07 0 0 0 5 4.77a5.44 5.44 0 0 0-1.5 3.78c0 5.42 3.3 6.61 6.44 7A3.37 3.37 0 0 0 9 18.13V22" />
            </svg>
            <p className="text-sm text-text-muted">Connect a GitHub account in Settings to browse repos and PRs</p>
            <button
              className="mt-4 rounded-lg border border-accent-red/20 bg-accent-red/5 px-4 py-2 text-sm font-medium text-accent-red hover:bg-accent-red/10 motion-safe:transition-colors"
              onClick={() => {}}
            >
              Open Settings → GitHub
            </button>
          </div>
        )}

        {activeTab === "lsp" && (
          <ComingSoon
            title="Language Server Protocol"
            description="Full IDE-grade code intelligence with real-time diagnostics, go-to-definition, and multi-language support."
            version="v1.12"
            icon={
              <div className="flex h-16 w-16 items-center justify-center rounded-2xl border border-accent-cyan/15 bg-accent-cyan-muted/10">
                <CodeIcon size={28} className="text-accent-cyan" />
              </div>
            }
            features={LSP_FEATURES}
          />
        )}

        {activeTab === "skills" && (
          <ComingSoon
            title="Skills Manager"
            description="Build, install, and manage custom skills to extend Cortex capabilities with a secure execution sandbox."
            version="v1.12"
            icon={
              <div className="flex h-16 w-16 items-center justify-center rounded-2xl border border-accent-cyan/15 bg-accent-cyan-muted/10">
                <BrainIcon size={28} className="text-accent-cyan" />
              </div>
            }
            features={SKILLS_FEATURES}
          />
        )}

        {activeTab === "mcp" && (
          <ComingSoon
            title="MCP Server Management"
            description="Add, configure, and manage Model Context Protocol servers to expose tools and resources to connected LLMs."
            version="v1.12"
            icon={
              <div className="flex h-16 w-16 items-center justify-center rounded-2xl border border-accent-cyan/15 bg-accent-cyan-muted/10">
                <SettingsIcon size={28} className="text-accent-cyan" />
              </div>
            }
            features={MCP_FEATURES}
          />
        )}
      </div>
    </div>
  );
}
