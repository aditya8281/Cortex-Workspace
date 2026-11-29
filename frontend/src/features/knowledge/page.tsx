"use client";

import { useState } from "react";
import { BrainIcon, SearchIcon, CodeIcon, BoltIcon, GlobeIcon, SparklesIcon, FolderIcon, GraphIcon } from "@/shared/ui/icons";
import { ComingSoon } from "@/shared/ui/ComingSoon";
import { Button } from "@/shared/ui/Button";
import { TabBar } from "@/shared/ui/design-system/TabBar";
import { cn } from "@/shared/lib/utils";

const KNOWLEDGE_FEATURES = [
  {
    icon: <GraphIcon size={16} />,
    title: "Knowledge Graph Visualization",
    description: "Interactive graph showing entities, relationships, and connections across your codebase",
  },
  {
    icon: <SearchIcon size={16} />,
    title: "Semantic Search",
    description: "Natural language queries over indexed documents, code, and entities with vector embeddings",
  },
  {
    icon: <BrainIcon size={16} />,
    title: "Entity Extraction",
    description: "Automatic extraction of classes, functions, types, and domain concepts from source code",
  },
  {
    icon: <FolderIcon size={16} />,
    title: "Multi-Repository Indexing",
    description: "Index and connect knowledge across multiple repositories and documentation sources",
  },
  {
    icon: <CodeIcon size={16} />,
    title: "Code-to-Doc Linking",
    description: "Bidirectional links between implementation code and generated documentation",
  },
  {
    icon: <BoltIcon size={16} />,
    title: "Real-time Sync",
    description: "Incremental updates as files change, keeping the graph current with your codebase",
  },
  {
    icon: <GlobeIcon size={16} />,
    title: "Cross-Project References",
    description: "Trace dependencies and shared entities across microservices and monorepos",
  },
  {
    icon: <SparklesIcon size={16} />,
    title: "AI-Powered Insights",
    description: "Automatic pattern detection, architectural analysis, and knowledge gap identification",
  },
];

const GRAPH_FEATURES = [
  {
    icon: <GraphIcon size={16} />,
    title: "Interactive Graph Canvas",
    description: "Zoom, pan, and explore the knowledge graph with force-directed layouts",
  },
  {
    icon: <SearchIcon size={16} />,
    title: "Graph Query Language",
    description: "Traverse relationships with Cypher-like queries: find paths, neighbors, subgraphs",
  },
  {
    icon: <BrainIcon size={16} />,
    title: "Subgraph Extraction",
    description: "Extract focused subgraphs for specific domains, teams, or architectural layers",
  },
  {
    icon: <SparklesIcon size={16} />,
    title: "Temporal Navigation",
    description: "View graph snapshots at any point in time to understand evolution",
  },
  {
    icon: <CodeIcon size={16} />,
    title: "Code Navigation",
    description: "Jump from graph nodes directly to source code in your editor or GitHub",
  },
  {
    icon: <GlobeIcon size={16} />,
    title: "Export & Sharing",
    description: "Export subgraphs as JSON, GraphML, or embeddable interactive widgets",
  },
];

const SEARCH_FEATURES = [
  {
    icon: <SearchIcon size={16} />,
    title: "Hybrid Search",
    description: "Combines vector similarity, keyword matching, and graph traversal for best results",
  },
  {
    icon: <BrainIcon size={16} />,
    title: "Natural Language Queries",
    description: "Ask questions in plain English: 'Show me all auth-related services'",
  },
  {
    icon: <CodeIcon size={16} />,
    title: "Code-Aware Filtering",
    description: "Filter by language, framework, repository, or ownership",
  },
  {
    icon: <SparklesIcon size={16} />,
    title: "Semantic Snippets",
    description: "AI-generated summaries for each result with relevance highlights",
  },
  {
    icon: <BoltIcon size={16} />,
    title: "Saved Searches & Alerts",
    description: "Save frequent queries and get notified when new relevant content appears",
  },
  {
    icon: <GlobeIcon size={16} />,
    title: "Team Knowledge Sharing",
    description: "Share search views, annotate results, and build collective understanding",
  },
];

const TABS = [
  { key: "overview", label: "Overview", icon: <BrainIcon size={14} /> },
  { key: "graph", label: "Graph", icon: <GraphIcon size={14} /> },
  { key: "search", label: "Search", icon: <SearchIcon size={14} /> },
];

export default function KnowledgePage() {
  const [activeTab, setActiveTab] = useState<string>("overview");

  return (
    <div className="max-w-6xl mx-auto space-y-6 p-6 animate-fade-in">
      <div>
        <h1 className="text-headline font-semibold text-text-primary">Knowledge</h1>
        <p className="mt-1 text-sm text-text-secondary">
          Unified knowledge graph, semantic search, and code intelligence
        </p>
      </div>

      <TabBar
        tabs={TABS}
        activeKey={activeTab}
        onChange={setActiveTab}
        variant="pills"
        size="md"
        ariaLabel="Knowledge features"
      />

      <div className="animate-fade-in" role="tabpanel" aria-label={`${activeTab} tab`} key={activeTab}>
        {activeTab === "overview" && (
          <ComingSoon
            title="Knowledge Graph"
            description="A unified knowledge layer connecting code, docs, and runtime data into a queryable graph."
            version="v1.09"
            icon={
              <div className="flex h-16 w-16 items-center justify-center rounded-2xl border border-accent-cyan/15 bg-accent-cyan-muted/10">
                <BrainIcon size={28} className="text-accent-cyan" />
              </div>
            }
            features={KNOWLEDGE_FEATURES}
          />
        )}

        {activeTab === "graph" && (
          <ComingSoon
            title="Graph Visualization"
            description="Interactive exploration of your codebase as a knowledge graph with entities, relationships, and temporal navigation."
            version="v1.09"
            icon={
              <div className="flex h-16 w-16 items-center justify-center rounded-2xl border border-accent-cyan/15 bg-accent-cyan-muted/10">
                <GraphIcon size={28} className="text-accent-cyan" />
              </div>
            }
            features={GRAPH_FEATURES}
          />
        )}

        {activeTab === "search" && (
          <ComingSoon
            title="Semantic Search"
            description="Natural language search across code, docs, and entities with hybrid vector and graph retrieval."
            version="v1.09"
            icon={
              <div className="flex h-16 w-16 items-center justify-center rounded-2xl border border-accent-cyan/15 bg-accent-cyan-muted/10">
                <SearchIcon size={28} className="text-accent-cyan" />
              </div>
            }
            features={SEARCH_FEATURES}
          />
        )}
      </div>
    </div>
  );
}