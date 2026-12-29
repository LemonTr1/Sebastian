# Sebastian — Multi-Agent Intelligent Task Assistant

> This project originated from a university course design and is shared openly for its reference value.

[中文](README.md) | English

[![Python](https://img.shields.io/badge/Python-%3E%3D3.10-blue)](https://python.org)
[![License](https://img.shields.io/badge/License-MIT-green)](LICENSE)
[![Version](https://img.shields.io/badge/Version-v1.0.0-orange)]()

Sebastian is an LLM-powered multi-agent terminal assistant: a central Brain Agent orchestrates specialized sub-agents that execute code in an isolated sandbox, manipulate files, and search the web, backed by long-term memory across sessions. The project originated from a university course design and encompasses architecture design, security defense, and engineering implementation.

---

## Table of Contents

- [Sebastian — Multi-Agent Intelligent Task Assistant](#sebastian--multi-agent-intelligent-task-assistant)
  - [Table of Contents](#table-of-contents)
  - [Design Philosophy](#design-philosophy)
    - [1. Declarative Design — Configuration as Capability](#1-declarative-design--configuration-as-capability)
    - [2. Separation of Command and Execution — The Brain Agent Does Not Execute Tasks](#2-separation-of-command-and-execution--the-brain-agent-does-not-execute-tasks)
    - [3. Never Trust the LLM — Model Output Must Pass Security Checks First](#3-never-trust-the-llm--model-output-must-pass-security-checks-first)
    - [4. Isolation over Trust — Security Through Boundaries](#4-isolation-over-trust--security-through-boundaries)
    - [5. Graceful Degradation — Faults Are Tolerated, Recovery Is Required](#5-graceful-degradation--faults-are-tolerated-recovery-is-required)
    - [6. Human-Machine Collaboration — Machines Request, Humans Decide](#6-human-machine-collaboration--machines-request-humans-decide)
  - [Architecture Overview](#architecture-overview)
  - [Core Features](#core-features)
    - [Multi-Agent Collaboration](#multi-agent-collaboration)
    - [Streaming Markdown Rendering](#streaming-markdown-rendering)
    - [Tool System](#tool-system)
    - [MCP Tool Integration](#mcp-tool-integration)
    - [Memory System](#memory-system)
    - [Security System](#security-system)
    - [Human-in-the-Loop Approval](#human-in-the-loop-approval)
    - [Agent Questions](#agent-questions)
    - [Sandbox](#sandbox)
    - [Hook System](#hook-system)
    - [Context Compaction](#context-compaction)
    - [Scheduled Jobs](#scheduled-jobs)
    - [Slash Command Completion](#slash-command-completion)
    - [Session Management](#session-management)
    - [Plan / Build / Auto Modes](#plan--build--auto-modes)
    - [Skill System](#skill-system)
  - [Quick Start](#quick-start)
    - [Requirements](#requirements)
    - [Installation](#installation)
    - [Configure the API Key](#configure-the-api-key)
    - [Run](#run)
  - [CLI Commands](#cli-commands)
    - [Startup](#startup)
    - [In-Chat Commands](#in-chat-commands)
    - [Thinking Effort](#thinking-effort)
  - [Project Structure](#project-structure)
  - [Tech Stack](#tech-stack)
  - [License](#license)
  - [Version](#version)

---

## Design Philosophy

Every design decision in Sebastian corresponds to an explicit design principle. Understanding these principles means understanding the design of the entire system.

### 1. Declarative Design — Configuration as Capability

**Principle**: Extending system capabilities should not require modifying core code.

**Implementation**: Sub-agent definitions live in `agents.subagents` inside `settings.json`; on first startup the built-in `src/settings.json` is copied to `~/.sebastian/.settings.json`, which is then the runtime source. Skills remain Markdown-defined:

- Add a sub-agent → add an entry under `agents.subagents` in `src/settings.json` or `~/.sebastian/.settings.json`
- Add a skill → place a definition file at `~/.sebastian/skills/<name>/SKILL.md`

No code changes required; effective upon restart. Extensibility is guaranteed by configuration and filesystem conventions (Convention over Configuration), rather than hardcoding or plugin APIs.

### 2. Separation of Command and Execution — The Brain Agent Does Not Execute Tasks

**Principle**: An agent serving as both commander and executor will find its context size hard to control.

**Implementation**: The Brain Agent is responsible only for intent parsing and task triage — understanding user intent, planning tasks, dispatching sub-agents, and summarizing results. The five sub-agents (CodeWriter / CodeReviewer / PlanAgent / TestRunner / WebSearchAgent) each maintain an isolated LLM context, a dedicated toolset, and their own system prompt, and are destroyed upon task completion. Single responsibility, focused prompts, undisturbed context.

### 3. Never Trust the LLM — Model Output Must Pass Security Checks First

**Principle**: LLM output is untrusted generated content; any command, path, or URL it produces could be induced into an attack payload.

**Implementation**: Every command generated by the LLM passes path-policy validation and platform sandbox isolation before execution:

```
LLM output → [Path Policy] validate against deny_read / read_only from settings.json (no $HOME restriction)
           → [Sandbox] enforce the same rules at the OS level (Linux: bubblewrap; macOS: sandbox-exec)
```

Bypassing any single layer never compromises the whole defense — the value of defense in depth lies in eliminating single points of failure.

### 4. Isolation over Trust — Security Through Boundaries

**Principle**: Rather than relying on assumptions about code behavior, constrain its capabilities at the mechanism level.

**Implementation**: Isolation is enforced at three levels:

| Isolation Level | Mechanism | What It Isolates |
|-----------------|-----------|------------------|
| Process-level | Code executes in a platform sandbox (Linux: bubblewrap; macOS: sandbox-exec) | Host filesystem (read-only mount), sensitive directories (hidden/denied), system capabilities (`cap-drop ALL`) |
| Interaction-level | Terminal approval/question share `TERMINAL_IO_LOCK` | Multiple agents racing for stdin |
| Context-level | Sub-agents keep isolated contexts, destroyed after each task | Cross-agent conversation pollution and nested dispatch |

### 5. Graceful Degradation — Faults Are Tolerated, Recovery Is Required

**Principle**: LLM context windows are finite, API services may be unstable, and models may return empty responses — failure is the norm rather than the exception.

**Implementation**: Three tiers of fault tolerance work in combination:

- **3-layer context compaction pipeline**: persist large results → micro-compact → LLM summarization; the context never overflows
- **Reactive compaction**: on `context_length_exceeded` errors, compact immediately and retry (up to 3 times) — conversations never break
- **Exponential backoff retries**: API failures retry up to 5 times; empty responses from reasoning models are logged and handled gracefully instead of failing silently

### 6. Human-Machine Collaboration — Machines Request, Humans Decide

**Principle**: Automation does not mean removing humans from the loop. The final decision on irreversible operations always remains with the user.

**Implementation**: Before dangerous operations (bash / write / edit / agent dispatch) are executed, the terminal shows the tool name, source agent, and arguments, then waits for `y/N`; approvals and questions are plain blocking `input()` prompts with no prompt redraw. Meanwhile, the memory system enables Sebastian to record user preferences and constraints across sessions — all memory content originates from the user's explicit statements in conversation.

---

## Architecture Overview

```
┌──────────────────────────────────────────────────────────────────┐
│                        CLI (Typer)                                │
│                        Brain Agent                                │
└─────────────────────────────┬────────────────────────────────────┘
                              │ streaming output + memory injection
         ┌────────────────────▼─────────────────────┐
         │              Brain Agent                  │
         │  · Intent parsing and task triage         │
         │  · Task planning (Todo Manager)           │
         │  · Memory system (select/extract/merge)   │
         │  · Skill loading (Skill Registry)         │
         │  · Sub-agent dispatch                     │
         └──┬──────────┬──────────┬──────────┬──────┘
            │          │          │          │
    ┌───────▼──┐ ┌─────▼────┐ ┌──▼────┐ ┌──▼────────┐
    │CodeWriter│ │CodeReview│ │TestRnr│ │WebSearchAg│
    │ 6 tools  │ │ 4 tools  │ │5 tools│ │  2 tools  │
    └──────────┘ └──────────┘ └───────┘ └───────────┘

    Every tool call passes through the Hook pipeline:
    PreToolUse → [logging] → [terminal HITL confirmation]
    Execution passes through the security pipeline:
    path policy (settings.json) → platform sandbox (bubblewrap / sandbox-exec)
```

The **Brain Agent** is the only top-level agent interacting with the user. Its system prompt includes: security rules, task planning instructions, available skills and sub-agents, and a dynamically injected memory index; per-tool usage manuals are delivered inside each tool's JSON Schema description.

---

## Core Features

### Multi-Agent Collaboration

The Brain Agent routes subtasks to specialized sub-agents via the `agent` tool; sub-agents are destroyed after completion and return only their final result for natural-language summarization. Sub-agent definitions live in `agents.subagents` inside `settings.json` (copied to `~/.sebastian/.settings.json` on first startup), with user-level overrides supported.

| Sub-Agent | Tools | Role |
|-----------|-------|------|
| **code-writer** | read, ls, glob, write, edit, grep | Read and understand existing code, generate new code |
| **code-reviewer** | read, ls, glob, grep | Review code quality, style, and potential issues |
| **plan-agent** | read, ls, grep, glob, bash | Read-only investigation and concrete implementation planning |
| **test-runner** | read, ls, bash, grep, glob | Run tests and report results (never edits test code) |
| **web-search-agent** | web_search, web_fetch | Web search and page content extraction |

### Streaming Markdown Rendering

Brain streaming tokens are rendered line-by-line by `console`: headings, bold/italic, inline code, lists, quotes, and code fences; an incomplete trailing line is flushed at stream end. A single write lock serializes output, so two replies never mix on the same line. When thinking is enabled, the reasoning stream starts with `Thinking...` in dim gray, followed by a divider before the reply; input is a plain `input()` with `> ` (`[PLAN]> ` / `[YOLO]> ` in Plan/YOLO), and HITL approvals/questions read a line from the same terminal.

### Tool System

All tools are registered in a central `ToolsRegistry`; each tool carries four attributes: name, implementation, JSON Schema, and HITL flag. Tools are allocated per agent — the Brain Agent has access to 16 built-in tools, plus any tools exposed by enabled MCP servers (registered dynamically), while sub-agents receive their toolsets through dynamic registration at runtime (sub-agents are never allowed to dispatch other sub-agents).

| Tool | HITL | Description |
|------|:----:|-------------|
| `bash` | ✓ | Execute shell commands in the platform sandbox (Linux: bubblewrap; macOS: sandbox-exec) |
| `read` | | Read files (text: 10MB cap per read, larger files require offset+limit slices; images png/jpg/jpeg/webp/gif/bmp ≤15MB loaded multimodally for vision models; images with a missing/unknown extension are detected by file header magic bytes) |
| `write` | ✓ | Overwrite files (PDF/DOCX blocked) |
| `edit` | ✓ | Exact find-and-replace (supports replaceAll) |
| `ls` | | List directory contents |
| `glob` | | Pattern-based file matching |
| `grep` | | Regex content search |
| `web_search` | | DuckDuckGo search (timeout-protected) |
| `web_fetch` | | Web page extraction (DDGS with requests+BeautifulSoup fallback) |
| `todo` | | Task planning with progress visualization |
| `load_skill` | | Load a skill document |
| `agent` | ✓ | Dispatch a sub-agent |
| `schedule_job` | ✓ | Register a 5-field cron job (optionally durable) |
| `cancel_job` | ✓ | Cancel a job, including an unconsumed trigger |
| `list_jobs` | | List current scheduled jobs |
| `question` | | Ask the user a question in the terminal (option number or free input; 300s timeout, defaulting to rejection) |

### MCP Tool Integration

Sebastian connects to third-party MCP servers over stdio and dynamically registers their exposed tools into `ToolsRegistry`, so the Brain Agent can call them like built-in tools. Enable them under the `mcp` section of `settings.json`:

```json
{
  "mcp": {
    "enabled": true,
    "connect_timeout": 30,
    "servers": {
      "my-server": {
        "enabled": true,
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem", "~"],
        "env": {},
        "cwd": null
      }
    }
  }
}
```

- **Naming**: tools are registered as `<server>__<tool>` (e.g. `my-server__read_file`) to avoid collisions with built-in tools or multiple servers.
- **Approval**: every MCP tool is registered as a HITL tool and requires manual confirmation before execution (except in `/yolo` mode), matching built-in destructive tools.
- **Log routing**: only a successful handshake prints to both the terminal and the log; a server's own stderr always goes to the `get_log` log file (prefix `[mcp:<server>]`), never echoed to the terminal.
- **Graceful degradation**: if MCP is disabled globally, a server fails to start/list, or fastmcp is not installed, the issue is only logged and skipped — CLI startup is unaffected.
- **Config location**: user `~/.sebastian/settings.json` takes precedence, falling back to the bundled `src/settings.json` when missing or corrupt.

### Memory System

Memory is always enabled and lives in `~/.sebastian/.memory/`: `MEMORY.md` is the index; sibling markdown files hold entries. The agent does **not** read memory every turn — it writes when the user states a stable preference, and reads the index only if this task needs prior prefs. The index is created automatically if missing. Writes/edits under that directory skip HITL.

### Security System

Path policy + human confirmation:

| Layer | Module | Responsibility |
|-------|--------|----------------|
| Path | `path_policy.py` | Validate only against `deny_read` / `read_only` from settings.json (symlinks resolved; no `$HOME` restriction) |
| Confirmation | Terminal HITL | Destructive operations require explicit human approval |

### Human-in-the-Loop Approval

HITL uses terminal confirmation (`src/utils/interaction.py`):

- Before a destructive tool (bash / write / edit / agent dispatch) runs, the terminal shows the tool name, source agent, and arguments.
- Default `[y/N]`; empty input, EOF, non-interactive terminals, and 300 seconds without a response all deny.
- Tool arguments are ANSI-sanitized before printing to prevent terminal injection.
- Input is serialized by `TERMINAL_IO_LOCK`: only one prompt can read stdin at a time.
- **Sub-agent tools are not approved individually**: the main agent's `agent` dispatch still requires approval; approving it authorizes that sub-agent to use its toolset. Check `agent_name` and `task` carefully.
- Sub-agent and streaming reply output are written directly to the terminal (`console`) with no prompt redraw.
- No Tkinter / `DISPLAY` / `python3-tk` dependency; works over SSH, WSL, and headless environments.

### Agent Questions

The `question` tool asks the user for input and waits synchronously:

- **Question ≠ approval**: approval answers "may I execute this?" (boolean); a question answers "what exactly do you want?" (text). `question` is **not** a HITL tool.
- The terminal shows the question and 2-6 mutually exclusive options; the user can enter an option number or free text.
- Empty answers are re-prompted; the default timeout is 300 seconds (`timeout` adjustable, 5-3600), and a timeout defaults to rejection.
- Results are structured: `answered` / `timeout` / `cancelled` / `unavailable` / `error`. Non-`answered` results include a `hint` telling the agent to proceed with defaults or ask in the reply body.
- Non-interactive terminals return `unavailable`; available in Plan mode.

### Sandbox

Code execution selects a backend by platform: **bubblewrap namespace isolation on Linux, and the built-in sandbox-exec (Seatbelt) on macOS**:

- **Linux**: PID, IPC, UTS, and cgroup isolation; `--cap-drop ALL` drops every capability; the host filesystem is mounted read-only, `~` is writable; sensitive paths (`.ssh`, `.aws`, browser profiles, credential stores, shell histories, etc.) are tmpfs-hidden; config paths (`.bashrc`, `.gitconfig`, language toolchains, etc.) are mounted read-only
- **macOS**: a dynamically generated SBPL profile restricts writes to `~`, temporary directories, and standard streams, and denies both read and write access to sensitive paths; `deny_read` means "access denied" rather than tmpfs hiding. `sandbox-exec` is deprecated by Apple but still available on current macOS; if it disappears, set `sandbox.enabled=false` to degrade explicitly
- Environment whitelist: only basic variables (`PATH` / `LANG` / `TERM` / `TZ`, etc.) are passed through, so secrets such as `LLM_API_KEY` never enter the sandbox; list extra variables explicitly under `sandbox.env_allow` in `settings.json`
- Network is controlled by `unshare_net`: `false` (default) allows network access; `true` maps to `--unshare-net` on Linux and `(deny network*)` on macOS
- 180-second execution timeout; on Linux the sandbox lifecycle is bound to the parent process and terminates with it
- When a user `settings.json` exists, `deny_read` / `read_only` come from the user's fields (an explicit empty list overrides the defaults), while undeclared fields fall back to the default config; scalar keys fall back per-key. If the user file is missing or unparseable, the default config is used as a whole
- With `sandbox.enabled=false`, commands run directly on the host (a one-time warning is logged); only HITL remains as a safeguard

### Hook System

An event-driven plugin mechanism injects custom logic at three points of the agent lifecycle:

| Event | Trigger Point | Registered Hooks |
|-------|---------------|------------------|
| **PreToolUse** | Before tool execution | Call logging + terminal HITL confirmation |
| **PostCompletion** | After each LLM response | Token usage accumulation |
| **Stop** | After each conversation turn | Per-turn token summary |

### Context Compaction

**On every AgentLoop turn**, the three-layer progressive compaction pipeline triggers per-layer by token budget (all thresholds are relative to the model context window, dynamically resolved from the model name in `.env`, defaulting to 128K for unknown models):

1. **Persist large results**: a single tool result exceeding the cap (5% of window tokens) is immediately written to disk (sha256 content-addressed dedup); the context keeps only the path plus head/tail previews — oversized content never enters the context
2. **Micro-compact**: when total tokens exceed 50% of the window, older tool results are persisted to disk first, then replaced with placeholders (lossless, re-readable anytime)
3. **LLM summarization**: when total tokens exceed 75% of the window, the conversation is summarized via chunked API calls (each request stays bounded and cannot overflow); the original is archived as a transcript, the system prompt and the latest complete tool cycle are preserved — the retained tail is then capped by the same token budget (also lossless, originals already on disk), so text piled up within a single turn cannot defeat compaction convergence

Triggers are token-based throughout — no message-count trimming. A count threshold is unrelated to window size, so on large windows it fires first and starves the token-based layers; and trimming without persisting irreversibly discards important messages.

Context overflow additionally triggers **reactive compaction** (the retry request is rebuilt from the compacted context, up to 3 retries — guaranteed to converge); at the end of each turn the terminal shows current context usage (colored by the 75%/95% thresholds); `/compact` triggers compaction manually. Token estimation is heuristic (CJK≈1, others≈0.25/char) with no extra dependency.

**TODO plan injection and compaction**: `<TODO>` blocks may be compacted and are not on a protection list. After each turn's compaction and background-result collection, and before the first model call, the AgentLoop checks whether the current task-plan snapshot is still in the context and appends it only when missing. The same rule refreshes it after tool execution. So the current plan remains visible after historical copies are summarized, while unchanged state does not accumulate duplicate `<TODO>` blocks every turn.

**Four anti-reread defenses**: persisted placeholders carry usage guidance (sha256/size/paging hints); the persisted-file registry is injected into the system prompt (Brain and sub-agents, latest 20 entries); re-persisting identical content triggers a warning; ≥3 times triggers a circuit-breaker warning — the LLM cannot get stuck in a "read large file → compacted → re-read" loop.

### Scheduled Jobs

`schedule_job` / `cancel_job` / `list_jobs` provide 5-field Unix cron scheduling (minute hour day month weekday, Sunday=0). Registration and cancellation require human approval; jobs can be persisted with `durable=true` to `~/.sebastian/.scheduled_jobs.json` and restored on the next start. A scheduler thread matches every second and enqueues fired jobs; pending jobs are processed only at REPL turn boundaries by the main thread, so they never compete with terminal input or HITL approval for stdin. Ownership of `agent_lock` is centralized in `run_agent()`: an entire user turn or cron turn holds the lock, and `/plan`, `/approvals`, `/yolo`, `/compact`, `/quit` take the same lock, so the context and mode cannot be mutated concurrently. A cron wake temporarily runs in Build when the mode is Plan, then restores Plan; cancelling a job also removes an unconsumed trigger.

#### Under the Hood

```text
1. Startup
   start_scheduler()
     → load_durable_jobs()        # .scheduled_jobs.json
     → Thread(cron_scheduler_loop, daemon=True)

2. Registration
   schedule_job(cron="*/2 * * * *", prompt="run date", durable=True)
     → writes to scheduled_jobs
     → writes .scheduled_jobs.json immediately when durable=True
     → the tool is HITL: a yellow approval is required before registration

3. Trigger
   The scheduler checks every 1 second (not every 2 minutes)
     → cron_matches hits → cron_queue.append(job)
   Next REPL turn boundary: _run_pending_cron_jobs()
     → run_agent() acquires agent_lock (waits while a user turn is busy)
     → run_stream(None) consumes the queue
     → injects <SYSTEM_REMINDER>定时任务触发：run date</SYSTEM_REMINDER>
     → the LLM calls bash(date); bash still requires HITL approval
       (Plan is temporarily switched to Build, but approval is not skipped; only YOLO is approval-free)

4. Shutdown
   The scheduler daemon thread exits with the process
   Durable jobs remain in .scheduled_jobs.json
   start_scheduler() restores them on the next startup
```

Notes:

- **Non-durable jobs run once**: they are removed from `scheduled_jobs` immediately after firing; only `durable=true` jobs keep repeating on their cron schedule.
- **Turn-boundary execution only**: cron does not run while the user sits at the prompt; it waits until the next submission/Enter, so it cannot disturb the input line or HITL approval.
- **Persistence timing**: durable jobs are written at registration; firing does not rewrite the file, since the job definition is unchanged.

### Slash Command Completion

Typing `/` opens a live command menu filtered as you type (prompt_toolkit, grid layout). Pressing Enter on a unique prefix completes and executes it (e.g. `/yo` → `/yolo`); with multiple matches the menu stays open for further selection. Non-TTY or dumb terminals fall back to plain `input()`; output is ANSI-sanitized before being written to the terminal.

### Session Management

- Sessions are saved as JSONL files: `~/.sebastian/session/{session_id}.jsonl`
- Auto-saved on exit; restored via `sebastian -s <SESSION_ID>`; the 10 most recent sessions are retained
- In-chat: `/compact` compacts manually

### Plan / Build / Auto Modes

Sebastian provides three working modes — **Plan (`/plan`, read-only planning)**, **Build (`/approvals`, approval mode)** and **Auto (`/yolo`, approval-free execution)**, defaulting to Build on login:

- `/plan` enters Plan: the Brain can only use `read` / `glob` / `grep` / `ls` / `todo` / `web_search` / `web_fetch` / `load_skill` / `question`; execution tools (`bash` / `write` / `edit` / `agent` / `schedule_job` / `cancel_job` / `list_jobs`) are removed from the tool schemas and rejected at runtime; the system prompt is dynamically injected with research-and-planning-focused guidance, requiring the model to ask the user whether to execute immediately or revise the plan once it is ready
- `/approvals` restores Build (approval mode): all tools are available, and HITL tools (`bash` / `write` / `edit` / `agent` / `schedule_job` / `cancel_job` / all MCP tools) require manual approval in the terminal before execution
- `/yolo` enters YOLO (Auto): all tools are available and **every tool call skips manual approval** (logged only, not printed to the terminal) — use with caution; `/approvals` restores approval
- A cron wake temporarily runs in Build when the current mode is Plan, then restores Plan; the prompt shows `> ` / `[PLAN]> ` / `[YOLO]> ` for the current mode

### Skill System

Skill documents live in `~/.sebastian/skills/<name>/SKILL.md` (YAML frontmatter + Markdown body), loaded on demand by the Brain Agent through the `load_skill` tool. Skills are fully pluggable — adding or removing files requires no code changes. Deployed example skills include: nmap, theHarvester, tcpdump, tshark, traceroute, whois, SSL certificate checking, subdomain enumeration, and more.

---

## Quick Start

### Requirements

- **OS**: Linux or macOS
- **Python**: >= 3.10
- **Sandbox dependency**: Linux needs `bubblewrap` (`sudo apt install bubblewrap`); macOS uses the built-in `sandbox-exec` with no extra install
- **Network**: access to the DeepSeek API (or any OpenAI-compatible backend)

### Installation

```bash
# 1. Clone the repository
git clone <your-repo-url> Sebastian
cd Sebastian

# 2. One-shot install (recommended): detect/install the platform sandbox dependency,
#    create .venv, and install the project
chmod +x install.sh
./install.sh
```

`install.sh` supports `--python 3.12`, `--venv DIR`, `--skip-bwrap`, and `--dry-run`. On Linux it detects/installs bubblewrap; on macOS it only checks the built-in `sandbox-exec`. It creates a launcher at `~/.local/bin/sebastian` and permanently adds that directory to your shell config (zsh: `~/.zshrc`; bash: `~/.bashrc` or `~/.bash_profile`), so you can run `sebastian` directly — **no manual virtualenv activation is required**. Run `source` on that file to use it in the current terminal. Manual install:

```bash
pip install -e .
# Linux
sudo apt install bubblewrap
# macOS needs no sandbox dependency (uses the built-in sandbox-exec)
```

Run the security unit tests:

```bash
python test/run_all.py
```

### Configure the API Key

```bash
# Interactive setup wizard (the API key input masks everything except the prefix)
sebastian setup
```

Configuration is written to `.env` in the project root:

```bash
LLM_MODEL=deepseek-v4-flash
LLM_API_KEY=sk-your-key
LLM_BASE_URL=https://api.deepseek.com
```

Any OpenAI-API-compatible service is supported (OpenAI, DeepSeek, Ollama, vLLM, etc.).

`setup` only configures the model, API key, and base URL — it **cannot set thinking effort**. Thinking is enabled at medium effort by default; only the in-chat `/model` command can change it.

### Run

```bash
sebastian
```

```
Welcome lem0ntr1！I'm Sebastian. [输入 'quit' 退出]

> Write a Python Fibonacci script and run it
------------------------
[TOOL] Brain_Agent create and run the Fibonacci script
------------------------
Created fib.py and ran it: fib(10) = 55.
------------------------
[ctx: 11.1%] [tokens: 12345]
> quit
会话已保存，使用：sebastian -s 20260812-1530-a7f3 即可恢复会话
Bye
```

---

## CLI Commands

### Startup

```bash
sebastian                       # standard start (new session)
sebastian -v / --version        # show version
sebastian -s <SESSION_ID>       # restore a session
sebastian --session <SESSION_ID>
sebastian setup                 # API configuration wizard (masked key input)
```

### In-Chat Commands

| Command | Description |
|---------|-------------|
| `quit` / `/quit` / `/exit` | Save session and exit |
| `/plan` | Enter Plan read-only planning mode (research/planning tools only) |
| `/approvals` | Enter Build approval mode (all tools, dangerous ops need approval) |
| `/yolo` | Enter YOLO approval-free mode (all tools, no manual approval) |
| `/model` | Set thinking effort: off / medium (default) / max; session-only |
| `/compact` | Manually trigger LLM summarization compaction |
| `/cron` | List all scheduled cron jobs |
| `/background` | List currently running background tasks |
| `/tools` | List tools available to the main Agent with brief descriptions |
| `/help` | Show usage for all commands |
| `Ctrl+C` / `Ctrl+D` | Abort current operation, save session, and exit |

The session is checkpointed at key AgentLoop boundaries (after the user message, assistant reply, and each batch of tool results). `Ctrl+C`, `Ctrl+D`, `SIGTERM`, and `SIGHUP` save before exiting; `kill -9` cannot be caught, so at most the last unsaved message is lost. On restore, any `tool_calls` missing their matching `tool` response are filled with an "interrupted" placeholder result to keep the OpenAI message contract valid.

### Thinking Effort

`setup` only writes the model, API key, and base URL — it **cannot set thinking effort**. On startup, thinking is enabled at medium effort; only the in-chat `/model` command can change it (off / medium / max). The setting is session-only, and the model still comes from `LLM_MODEL` in `.env`.

Some models always think and cannot be turned off (e.g. Grok 4.x, GLM-5.3, Kimi K3, Gemini 4); `/model` greys out that option and explains why. The provider is detected from `LLM_BASE_URL`.

---

## Project Structure

```
Sebastian/
├── cli.py                          # CLI entry (chat loop, session save/restore, masked key setup)
├── pyproject.toml                  # Project metadata & dependencies (setuptools)
├── requirements.txt                # Dependency list (version floors with comments)
├── install.sh                      # One-shot installer (uv/sandbox deps/.venv/launcher/PATH)
├── .env                            # API key config (gitignored)
│
├── src/
│   ├── config.py                   # LLM client config (OpenAI-compatible)
│   ├── agent_runner.py             # Agent core engine (loop/streaming/HITL lock/periodic compaction)
│   │
│   ├── agents/
│   │   └── brain_agent.py          # Brain Agent central dispatcher (triage/planning/skills/sub-agents/memory)
│   │
│   ├── tools/
│   │   ├── tools_registry.py       # Central tool registry (per-agent allocation, HITL flags)
│   │   └── toolkits/               # 16 built-in tools + MCP bridge
│   │       ├── bash.py             # Sandboxed command execution
│   │       ├── read.py / write.py / edit.py / ls.py / glob.py / grep.py
│   │       ├── web_search.py / web_fetch.py
│   │       ├── question.py         # Pop-up question to the user
│   │       ├── mcp.py              # Register MCP server tools into ToolsRegistry at startup
│   │       ├── todo_manager.py     # Task planning / progress reminders
│   │       ├── skill_registry.py   # Skill document loading
│   │       ├── cron_job.py         # Cron tools (schedule/cancel/list)
│   │       └── subagent.py         # Sub-agent spawn/dispatch/dynamic tool registration
│   │
│   ├── sandbox/
│   │   ├── base.py                 # Shared config merge / env whitelist
│   │   ├── bubblewrap.py           # Linux bwrap sandbox manager
│   │   ├── seatbelt.py             # macOS sandbox-exec (SBPL) backend
│   │   ├── __init__.py             # Platform factory
│   │   └── settings.json           # Sandbox config (hidden paths / read-only paths)
│   │
│   ├── mcp/                        # MCP client interface (stdio only)
│   │   ├── config.py               # Reads the mcp section of settings.json (user → bundled fallback)
│   │   └── stdio_client.py         # Sync wrapper: connect/handshake/list/call/close
│   │
│   ├── hooks/                      # Event-driven hook system
│   │   ├── hooks_registry.py       # Hook registry (3 events)
│   │   ├── pre_tool_use/           # Logging + terminal HITL confirmation
│   │   ├── post_completion/        # Token counting
│   │   └── stop/                   # Token summary
│   │
│   ├── prompts/                    # Reusable prompt fragments
│   │   ├── security.md             # Security rules (path/commands/credentials/network)
│   │   └── tools/                  # Tool manuals (merged into each tool's JSON Schema description)
│   │
│   ├── utils/                      # Utilities
│   │   ├── memory_system.py        # .memory/ index + entries, toggle and prompt
│   │   ├── compaction_pipeline.py  # 3-layer context compaction pipeline
│   │   ├── thinking.py             # Provider detection + thinking-effort mapping
│   │   ├── thinking_state.py       # Session-level thinking effort (/model)
│   │   ├── interaction.py          # Terminal approval/question (blocking input)
│   │   ├── completion_input.py     # REPL input: prompt_toolkit slash completion only
│   │   ├── slash_commands.py       # Slash command list and prefix matching
│   │   ├── console.py              # Terminal output: emit/streaming Markdown rendering
│   │   ├── exceptions.py           # Custom exceptions
│   │   ├── path_policy.py          # Path validation driven by settings.json
│   │   ├── tokens_caculator.py     # Cumulative token counter
│   │   ├── session_id_container.py # Session ID container
│   │   ├── user_info.py            # Current OS username
│   │   ├── datetime_utils.py       # Formatted time
│   │   ├── cron_job_manager.py     # Cron scheduler thread / queue / persistence
│   │   └── load_prompt.py          # Prompt fragment loader
│   │
│   └── logs/
│       └── app_log.py              # Logger (writes to ~/.sebastian/logs/)
```

User data directory (`~/.sebastian/`):

```
~/.sebastian/
├── settings.json       # User config (mcp/sandbox, etc.)
├── .settings.json      # Sub-agent config (copied from src/settings.json on first run)
├── skills/             # Skill documents (SKILL.md)
├── .memory/            # MEMORY.md index + entry files
├── session/            # Session archives (JSONL, latest 10 kept)
├── logs/               # Application logs
├── .scheduled_jobs.json  # Durable scheduled jobs
├── .transcripts/       # Conversation archives from context compaction
└── .task_outputs/      # Persisted large tool results
```

---

## Tech Stack

| Category | Technology |
|----------|------------|
| **Language** | Python >= 3.10 |
| **CLI Framework** | Typer |
| **REPL Completion** | prompt_toolkit (live slash filtering while typing `/`; `input()` fallback on non-TTY) |
| **LLM SDK** | OpenAI (compatible with DeepSeek / OpenAI / Ollama / vLLM) |
| **Sandbox Isolation** | bubblewrap (Linux namespaces) / sandbox-exec (macOS Seatbelt) |
| **Terminal Approval** | blocking `input()` (no prompt redraw, no GUI dependency) |
| **Web Search** | DuckDuckGo (ddgs) |
| **Web Extraction** | ddgs + requests + beautifulsoup4 + lxml (degradation) |
| **MCP Client** | fastmcp (stdlib + MCP SDK, stdio transport) |
| **Config Management** | python-dotenv |
| **Build System** | setuptools |

Dependency discipline: core dependencies stay lean — only the pip packages the code actually uses are kept: CLI/LLM/config (typer, prompt_toolkit, openai, python-dotenv), web search & extraction with degradation (ddgs, baidusearch, requests, beautifulsoup4, lxml), and the MCP client (fastmcp), 10 in total, installed on demand.

---

## License

MIT License

## Version

**v1.0.0**
