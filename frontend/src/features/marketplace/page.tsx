"use client";

import { useState } from "react";
import { GlobeIcon, ZapIcon, SparklesIcon, LockIcon, BrainIcon, CodeIcon, ShieldIcon, RocketIcon } from "@/shared/ui/icons";
import { ComingSoon } from "@/shared/ui/ComingSoon";
import { TabBar } from "@/shared/ui/design-system/TabBar";
import { cn } from "@/shared/lib/utils";

const AGENT_FEATURES = [
  {
    icon: <RocketIcon size={16} />,
    title: "Agent Discovery",
    description: "Browse community-built agents with ratings, reviews, and installation stats",
  },
  {
    icon: <BrainIcon size={16} />,
    title: "Agent Composition",
    description: "Chain multiple agents together with automatic handoff and context passing",
  },
  {
    icon: <CodeIcon size={16} />,
    title: "Skill Marketplace",
    description: "Reusable skill packages for common tasks: API integration, data transformation, analysis",
  },
  {
    icon: <ZapIcon size={16} />,
    title: "One-Click Deploy",
    description: "Install agents directly to your workspace with automatic dependency resolution",
  },
  {
    icon: <GlobeIcon size={16} />,
    title: "Version Management",
    description: "Semantic versioning, rollback, and compatibility checking for agent updates",
  },
  {
    icon: <SparklesIcon size={16} />,
    title: "Agent Analytics",
    description: "Usage metrics, performance dashboards, and cost tracking per agent",
  },
];

const MCP_FEATURES = [
  {
    icon: <ShieldIcon size={16} />,
    title: "Secure MCP Registry",
    description: "Curated Model Context Protocol servers with security scanning and attestation",
  },
  {
    icon: <CodeIcon size={16} />,
    title: "MCP Server Templates",
    description: "Scaffold new MCP servers with TypeScript, Python, or Go templates",
  },
  {
    icon: <ZapIcon size={16} />,
    title: "Auto-Discovery",
    description: "Automatically detect and register MCP servers from your infrastructure",
  },
  {
    icon: <LockIcon size={16} />,
    title: "Permission Scoping",
    description: "Fine-grained access control: which agents can use which MCP tools",
  },
  {
    icon: <BrainIcon size={16} />,
    title: "Resource Catalog",
    description: "Browse and subscribe to MCP resources: databases, APIs, file systems",
  },
  {
    icon: <SparklesIcon size={16} />,
    title: "Compliance Reports",
    description: "Audit logs, data flow maps, and compliance dashboards for regulated environments",
  },
];

const PUBLISH_FEATURES = [
  {
    icon: <RocketIcon size={16} />,
    title: "Agent Publishing Pipeline",
    description: "CI/CD integration for automated testing, validation, and publishing",
  },
  {
    icon: <CodeIcon size={16} />,
    title: "Manifest Validation",
    description: "Schema validation, dependency checking, and compatibility matrix generation",
  },
  {
    icon: <GlobeIcon size={16} />,
    title: "Revenue Sharing",
    description: "Optional monetization with transparent revenue splits and payouts",
  },
  {
    icon: <LockIcon size={16} />,
    title: "License Management",
    description: "MIT, Apache, custom licenses with automated compliance checking",
  },
  {
    icon: <SparklesIcon size={16} />,
    title: "Community Feedback Loop",
    description: "Issue tracking, feature requests, and automated changelog generation",
  },
  {
    icon: <BrainIcon size={16} />,
    title: "Quality Gates",
    description: "Automated benchmarking, security scanning, and performance profiling",
  },
];

const TABS = [
  { key: "agents", label: "Agents", icon: <BrainIcon size={14} /> },
  { key: "mcp", label: "MCP Servers", icon: <ShieldIcon size={14} /> },
  { key: "publish", label: "Publish", icon: <RocketIcon size={14} /> },
];

export default function MarketplacePage() {
  const [activeTab, setActiveTab] = useState<string>("agents");

  return (
    <div className="max-w-6xl mx-auto space-y-6 p-6 animate-fade-in">
      <div>
        <h1 className="text-headline font-semibold text-text-primary">Marketplace</h1>
        <p className="mt-1 text-sm text-text-secondary">
          Discover, install, and share agents, skills, and MCP servers
        </p>
      </div>

      <TabBar
        tabs={TABS}
        activeKey={activeTab}
        onChange={setActiveTab}
        variant="pills"
        size="md"
        ariaLabel="Marketplace categories"
      />

      <div className="animate-fade-in" role="tabpanel" aria-label={`${activeTab} tab`} key={activeTab}>
        {activeTab === "agents" && (
          <ComingSoon
            title="Agent Marketplace"
            description="Discover and install community-built agents with one click — from code reviewers to data analysts."
            version="v1.13"
            icon={
              <div className="flex h-16 w-16 items-center justify-center rounded-2xl border border-accent-cyan/15 bg-accent-cyan-muted/10">
                <BrainIcon size={28} className="text-accent-cyan" />
              </div>
            }
            features={AGENT_FEATURES}
          />
        )}

        {activeTab === "mcp" && (
          <ComingSoon
            title="MCP Server Registry"
            description="Secure, curated Model Context Protocol servers for databases, APIs, and tools."
            version="v1.13"
            icon={
              <div className="flex h-16 w-16 items-center justify-center rounded-2xl border border-accent-cyan/15 bg-accent-cyan-muted/10">
                <ShieldIcon size={28} className="text-accent-cyan" />
              </div>
            }
            features={MCP_FEATURES}
          />
        )}

        {activeTab === "publish" && (
          <ComingSoon
            title="Publish & Monetize"
            description="Publish your own agents and MCP servers with built-in CI/CD, analytics, and optional monetization."
            version="v1.13"
            icon={
              <div className="flex h-16 w-16 items-center justify-center rounded-2xl border border-accent-cyan/15 bg-accent-cyan-muted/10">
                <RocketIcon size={28} className="text-accent-cyan" />
              </div>
            }
            features={PUBLISH_FEATURES}
          />
        )}
      </div>
    </div>
  );
}