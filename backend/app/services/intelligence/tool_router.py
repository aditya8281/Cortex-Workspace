"""Intent-based tool routing — determines when to use tools before the LLM decides.

Works with ALL model sizes:
- Small models (3-8B): may ignore TOOL_CALL syntax entirely. The router
  detects obvious tool-needing intents and forces tool execution.
- Large models (14B+): can decide tool usage via native function calling.
  The router acts as a safety net and pre-flight validation.

Strategy:
1. Keyword/pattern matching for high-confidence tool triggers
2. Negative detection — identify casual chat to suppress random tool calls
3. LLM classification for ambiguous cases (only when keyword match is weak)
4. Native Ollama tool_calls for models that support them
5. Text-based TOOL_CALL: syntax for models that don't
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class ToolIntent:
    """Result of intent analysis — which tools to offer and which to force."""

    tools_needed: list[str] | None = None
    forced_tool: str | None = None
    forced_args: dict[str, str] = field(default_factory=dict)
    confidence: float = 0.0
    reasoning: str = ""


# ── Negative patterns: messages that definitely DO NOT need tools ──────

# Casual greetings, acknowledgments, purely conversational
_CASUAL_PATTERNS = [
    r"^(?:hey|hello|hi|yo|sup|howdy|hey there|hi there|heyy?)\s*[.!]*$",
    r"^(?:good|great|nice|awesome|perfect|ok|okay|thanks|thank you|ty|thx)\s*[.!]*$",
    r"^(?:yes|no|yeah|nope|yep|nah|sure|maybe)\s*[.!]*$",
    r"^(?:lol|lmao|lmfao|rofl|haha|hehe)\s*$",
    r"^(?:what's up|sup|wassup|how are you|how's it going|how are things)\s*\??$",
    r"^(?:bye|goodbye|see ya|cya|gotta go)\s*[.!]*$",
    r"^(?:i|i'm|im|i am) .*(?:fine|good|great|ok|tired|busy)\s*[.!]*$",
    r"^(?:that's|thats|that is) (?:cool|nice|awesome|interesting|funny)\s*[.!]*$",
    r"^can you (?:hear|see|read|smell|taste|feel|sense)\b",
    r"^(?:are you|do you|can you) (?:real|alive|conscious|sentient|a person|human|there)\b",
    r"^what (?:are|can) you (?:do|help|tell|show)\b",
    r"^(?:tell me|say|give me) (?:a |something |some |an )?(?:joke|fact|story|poem|quote|riddle)\s*",
    r"^(?:what do you think|what's your opinion|opinion on)\b",
    r"^(?:are you|can you) (?:sure|certain|serious|joking|kidding)\s*\??$",
    # NOTE: deliberately no catch-all "I need" — "I need help with X" shouldn't
    # be classified as casual chat; let the LLM decide naturally.
    r"^what (?:do you|are you|can you|should i)\b",
    r"^(?:explain|describe|define)\s",
    r"^(?:do you|can you|will you|could you)\s+(?:know|think|believe|understand)\b",
    # Casual follow-ups — acknowledging a response
    r"^(?:ok|okay|got it|i see|makes sense|understood|right|fair enough|alright)\s*[.!]*$",
    r"^ok\s+(?:got|i\s+see|makes\s+sense|that)\b",
    r"^(?:that makes sense|that helps|that's helpful|that clarifies it|good to know)\s*[.!]*$",
    r"^(?:interesting|fascinating|cool|neat|awesome|nice)\s*[.!]*$",
    r"^that['']s (?:what I thought|what I figured|what I needed)\s*[.!]*$",
    # Conversation management
    r"^(?:moving on|anyway|so[,.]|next thing|speaking of)\b",
    r"^can you (?:repeat|say that again|clarify|elaborate)\s*\??$",
    r"^(?:i|we) (?:should|need to|gotta|have to|must) (?:move on|change topic|talk about)\b",
]

# ── Keyword patterns for high-confidence tool triggers ──────────────

_SEARCH_PATTERNS = [
    # Explicit search triggers — unambiguous, user is asking for a web lookup
    r"\bsearch\s+(?:the\s+)?(?:web|internet|google|online)\b",
    r"\b(?:look|look\s+up|find)\s+(?:it|this|that|out|the)\s+(?:on|in|at)\s+(?:the\s+)?(?:web|internet|google|online)\b",
    r"\blook\s+up\s+(?:the\s+)?(?:latest|news|weather|current|recent|price|prices|cost|info|information)\b",
    # Time-sensitive queries — need current data
    r"\b(?:what['']s|whats)\s+(?:the\s+)?(?:latest|newest|current|recent)\b",
    r"\bwhat (?:is|are|was|were)\s+.*\b(?:in 2024|in 2025|in 2026|today|now|current(?:ly)?)\b",
    r"\bhow (?:do|does|to|is)\s+.*\b(?:in 2024|in 2025|in 2026)\b",
    r"\bwho (?:is|was|are|were)\s+.*\b(?:in 2024|in 2025|in 2026|today|now|current(?:ly)?)\b",
    # Weather
    r"\bweather\s+(?:in|at|for|forecast|today|tonight|tomorrow)\b",
    r"\b(?:is it|will it|going to)\s+(?:rain|snow|sunny|cloudy|storm)\b",
    # News / current events
    r"\b(?:news|headlines|latest)\s+(?:about|on|from|today)\b",
    r"\b(?:what['']s|whats)\s+(?:happening|going on|new)\s+(?:in|with|at)\b",
    # Event/result queries (won, played, created — dynamic data)
    r"\bwho (?:played|won|created|directed|wrote)\b",
    # Location/availability queries
    r"\bwhere (?:can i|do i)\b",
    r"\bwhen (?:will|is)\s+(?:the\s+)?(?:next|upcoming|latest)\b",
    r"\bhow (?:much|many)\s+.*\b(?:cost|price|worth|available)\b",
    # Common typos
    r"\bwebserch\b",
    r"\bsearhc\b",
    r"\bwe[bs]earch\b",
    r"\b(?:google|ddg|duckduckgo|bing|yahoo)\b",
]

# NOTE on removed patterns: `\btell me about\b`, `\bwhat (?:is|are)\b`, `\bwho (?:is|was|are|were)\b`,
# `\bwhere (?:is|are|was|were)\b`, `\bwhen (?:did|was|were)\b`, `\bwhy\b`, and `\bhow (?:much|many|far|long|old)\b`
# were removed because they match common-knowledge questions (e.g., "tell me about React", "who is Einstein")
# that don't need web_search. The LLM handles these naturally. Only time-sensitive, location, or
# explicitly-search-requesting queries now trigger the web_search intent.

_WRITE_FILE_PATTERNS = [
    r"\b(?:write|save|create)\s+(?:a\s+)?(?:file|essay|document|report|note|letter|script)\b",
    r"\bsave\s+(?:this|it|that)\s+(?:to|in|as)\b",
    r"\bwrite\s+(?:this|it|that)\s+(?:to|into|as)\b",
    r"\bcreate\s+(?:a\s+)?(?:file|document)\s+(?:named?|called?|at|in)\b",
    r"\b(?:edit|update|modify|change|append)\s+(?:the\s+)?(?:file|code|config)\b",
]

_EXEC_PATTERNS = [
    r"\b(?:run|execute|install|pip|npm|apt|brew|docker)\b",
    r"\b(?:compile|build|make|test|deploy)\s+",
    r"\b(?:check|show)\s+(?:my\s+)?(?:disk|memory|cpu|process|port|pid|storage|space|usage)\b",
    r"\b(?:list|show)\s+(?:all\s+)?(?:files|directories|folders)\b",
    # "show me/my X" queries — common pattern for system info
    r"\bshow\s+(?:me|my)\s+(?:the\s+)?(?:processes?|running|disk|memory|cpu|storage|space|usage|ports?|pids?|system|logs)\b",
    r"\bfree\s+up\s+(?:disk|memory|space|storage|ram)\b",
    # System info
    r"\b(?:how (?:much|many)|what['']s)\s+(?:ram|memory|cpu|disk|storage|space|usage)\b",
    r"\b(?:free|available|used)\s+(?:memory|disk|space|ram)\b",
    r"\b(?:top|htop|ps|processes?|running)\s+(?:process(?:es)?|list)\b",
]

_READ_FILE_PATTERNS = [
    r"\b(?:read|open|show|cat|display)\s+(?:the\s+)?(?:file|content)\b",
    r"\bwhat(?:'s| is) (?:in|inside)\s+(?:the\s+)?(?:file|document)\b",
    r"\bshow\s+(?:me\s+)?(?:the\s+)?(?:code|source|script)\s+(?:in|of|for)\b",
    r"\b(?:view|cat|dump|print)\s+(?:file|content|code)\b",
]

_GIT_PATTERNS = [
    r"\b(?:git\s+log|git\s+diff|git\s+status|git\s+show)\b",
    r"\b(?:what|show)\s+(?:did|has)\s+.*(?:commit|change|push)\b",
    r"\b(?:recent|latest|last)\s+(?:commits?|changes?)\b",
    r"\bgit\s+(?:checkout|branch|merge|rebase|pull|push|add|commit)\b",
]

_FILE_SEARCH_PATTERNS = [
    r"\b(?:find|search|locate)\s+(?:a\s+)?(?:file|folder|directory)\b",
    r"\bfind\s+(?:a|the|that|my)\s+(?:file|folder|directory|config|code|script)\b",
    r"\bfind\s+me\s+(?:a|the|that)\s+(?:file|folder|directory|config|code|script)\b",
    r"\bsearch\s+(?:for\s+)?(?:a\s+)?(?:file|files|folder|directory)(?:\s+(?:called|named|with))?\b",
    r"\b(?:where|what)\s+(?:is|are)\s+(?:the\s+)?(?:file|folder|directory)\s+(?:called|named|at|for)\b",
    r"\bgrep\s+(?:for|in|through|across)\b",
    r"\bsearch\s+(?:code|files|source|project)\b",
    r"\b(?:find|search)\s+(?:class|function|method|variable|constant)\s+(?:called|named)\b",
]


def _match_patterns(text: str, patterns: list[str]) -> bool:
    """Check if text matches any of the given regex patterns."""
    lower = text.lower()
    return any(re.search(p, lower) for p in patterns)


def _is_casual_chat(message: str) -> bool:
    """Detect purely conversational messages that need no tools.

    Returns True when the message is just chatting — no tool invocation needed.
    """
    stripped = message.strip()
    if not stripped:
        return True

    # Empty or very short single-word messages
    if len(stripped.split()) <= 2 and len(stripped) < 20 and _match_patterns(stripped, _CASUAL_PATTERNS):
        return True

    # Full matches against casual patterns
    return _match_patterns(stripped, _CASUAL_PATTERNS)


def classify_intent_tools(message: str) -> ToolIntent:
    """Classify which tools a message needs based on keyword patterns.

    Returns high-confidence tool assignments for obvious cases.
    Returns explicit "no tools needed" for casual chat.
    Returns empty tools_needed for ambiguous cases (let LLM decide).
    """
    lower = message.lower()

    # ── Negative: casual chat → explicitly NO tools needed ──────────
    if _is_casual_chat(message):
        # High confidence that no tools are needed for casual chat
        return ToolIntent(
            tools_needed=None,
            confidence=0.95,
            reasoning="Casual chat — no tools needed",
        )

    # ── File search / grep ──────────────────────────────────────
    if _match_patterns(message, _FILE_SEARCH_PATTERNS):
        return ToolIntent(
            tools_needed=["search_path", "grep_files"],
            confidence=0.8,
            reasoning="Message requests file or code search",
        )

    # ── Web search: strong signals ──────────────────────────────
    if _match_patterns(message, _SEARCH_PATTERNS):
        return ToolIntent(
            tools_needed=["web_search"],
            confidence=0.9,
            reasoning="Message requests web information",
        )

    # ── File writing ───────────────────────────────────────────
    if _match_patterns(message, _WRITE_FILE_PATTERNS):
        # Try to extract the file path
        path_match = re.search(
            r"(?:to|in|as|at|named?|called?)\s+[\"']?([^\s\"']+)[\"']?",
            lower,
        )
        args: dict[str, str] = {}
        if path_match:
            args["path"] = path_match.group(1)
        return ToolIntent(
            tools_needed=["write_file"],
            forced_tool="write_file",
            forced_args=args,
            confidence=0.85,
            reasoning="Message requests file creation",
        )

    # ── Shell execution ────────────────────────────────────────
    if _match_patterns(message, _EXEC_PATTERNS):
        # Extract the command — usually everything after "run"/"execute"
        cmd_match = re.search(r"(?:run|execute)\s+(.+?)(?:\s*$)", lower)
        args = {}
        if cmd_match:
            args["command"] = cmd_match.group(1).strip()
        return ToolIntent(
            tools_needed=["exec_command"],
            confidence=0.8,
            reasoning="Message requests command execution",
        )

    # ── File reading ───────────────────────────────────────────
    if _match_patterns(message, _READ_FILE_PATTERNS):
        path_match = re.search(
            r"(?:file|content)\s+(?:called?|named?|at|in|of)?\s*[\"']?([^\s\"']+)[\"']?",
            lower,
        )
        args = {}
        if path_match:
            args["path"] = path_match.group(1)
        return ToolIntent(
            tools_needed=["read_file"],
            confidence=0.8,
            reasoning="Message requests file reading",
        )

    # ── Git operations ─────────────────────────────────────────
    if _match_patterns(message, _GIT_PATTERNS):
        if re.search(r"\bgit\s+log\b", lower) or re.search(r"recent|latest|last.*commit", lower):
            return ToolIntent(
                tools_needed=["git_log"],
                confidence=0.85,
                reasoning="Message requests git log",
            )
        if re.search(r"\bgit\s+diff\b", lower) or re.search(r"what.*change", lower):
            return ToolIntent(
                tools_needed=["git_diff"],
                confidence=0.85,
                reasoning="Message requests git diff",
            )
        if re.search(r"\bgit\s+status\b", lower):
            return ToolIntent(
                tools_needed=["git_status"],
                confidence=0.9,
                reasoning="Message requests git status",
            )
        return ToolIntent(
            tools_needed=["git_log", "git_status"],
            confidence=0.7,
            reasoning="Message requests git info (unclear which)",
        )

    # ── No tool needed — let LLM decide naturally ──────────────
    return ToolIntent(
        tools_needed=[],
        confidence=0.5,
        reasoning="No obvious tool trigger detected",
    )


def build_tool_choice_hint(intent: ToolIntent) -> str:
    """Build a hint for the LLM about what tools to use (or NOT to use).

    Injected into the system prompt when intent router detects a tool need.
    Helps small models that might otherwise ignore the tool list.
    Returns empty string when no explicit tool need or when casual chat is detected.
    """
    # ── Explicit negative: casual chat — NO tool calls ──────────
    if intent.tools_needed is None:
        return (
            "\n\nNOTE: This is casual conversation. DO NOT call any tools. "
            "Just respond naturally.\n"
        )

    if not intent.tools_needed:
        return (
            "\n\nNOTE: This message doesn't clearly require any tools. "
            "Only call a tool if you are certain the user explicitly asked for "
            "an action (file read/write, web search, command execution, etc.). "
            "When in doubt, just answer naturally without calling tools.\n"
        )

    if intent.forced_tool:
        args_str = ", ".join(f"{k}={v!r}" for k, v in intent.forced_args.items())
        return (
            f"\n\nIMPORTANT: This message requires the {intent.forced_tool} tool. "
            f"You MUST use it. Format: TOOL_CALL: {intent.forced_tool}({args_str})\n"
        )

    tool_list = ", ".join(intent.tools_needed)
    return f"\n\nHINT: This message likely needs these tools: {tool_list}. Use TOOL_CALL format if appropriate.\n"
