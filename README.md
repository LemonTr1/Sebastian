# Sebastian — 多 Agent 智能任务助手

> 本项目源自一次大学课程设计，因具有一定参考价值，故开源分享。

[English](README_EN.md) | 中文

[![Python](https://img.shields.io/badge/Python-%3E%3D3.10-blue)](https://python.org)
[![License](https://img.shields.io/badge/License-MIT-green)](LICENSE)
[![Version](https://img.shields.io/badge/Version-v1.0.0-orange)]()

Sebastian 是一个基于 LLM 的多 Agent 智能任务助手，同时提供终端 CLI 与浏览器 Web 控制台两种交互方式：主控 Agent 负责调度多个专业化子 Agent，在隔离沙箱中执行代码、操作文件、搜索网络，并具备跨会话的长期记忆能力。本项目源于一次大学课程设计，涵盖架构设计、安全防御与工程化实现等多个方面。

---

## 目录

- [Sebastian — 多 Agent 智能任务助手](#sebastian--多-agent-智能任务助手)
  - [目录](#目录)
  - [设计哲学](#设计哲学)
    - [1. 声明式设计 —— 配置即能力](#1-声明式设计--配置即能力)
    - [2. 指挥与执行分离 —— 主控 Agent 不直接执行任务](#2-指挥与执行分离--主控-agent-不直接执行任务)
    - [3. 永不信任 LLM —— 模型输出须先通过安全检查](#3-永不信任-llm--模型输出须先通过安全检查)
    - [4. 隔离优于信任 —— 以边界保障安全](#4-隔离优于信任--以边界保障安全)
    - [5. 优雅降级 —— 允许故障，但必须具备自恢复能力](#5-优雅降级--允许故障但必须具备自恢复能力)
    - [6. 人机协同 —— 机器提出请求，人类做出决定](#6-人机协同--机器提出请求人类做出决定)
  - [架构概览](#架构概览)
  - [核心特性](#核心特性)
    - [多 Agent 协作](#多-agent-协作)
    - [流式 Markdown 渲染](#流式-markdown-渲染)
    - [工具系统](#工具系统)
    - [记忆系统](#记忆系统)
    - [安全体系](#安全体系)
    - [人机协同审批](#人机协同审批)
    - [Agent 提问](#agent-提问)
    - [沙箱系统](#沙箱系统)
    - [Hook 系统](#hook-系统)
    - [上下文压缩](#上下文压缩)
    - [定时任务](#定时任务)
    - [斜杠命令补全](#斜杠命令补全)
    - [会话管理](#会话管理)
    - [规划/执行双模式](#规划执行双模式)
    - [技能系统](#技能系统)
  - [快速开始](#快速开始)
    - [环境要求](#环境要求)
    - [安装](#安装)
    - [配置 API Key](#配置-api-key)
    - [启动](#启动)
  - [CLI 命令](#cli-命令)
    - [启动命令](#启动命令)
    - [对话内命令](#对话内命令)
    - [思考强度](#思考强度)
  - [Web 模式](#web-模式)
    - [启动与登录](#启动与登录)
    - [会话与聊天页](#会话与聊天页)
    - [文件上传与附件](#文件上传与附件)
    - [HITL、中断与命令](#hitl中断与命令)
    - [数据存储与接口](#数据存储与接口)
  - [项目结构](#项目结构)
  - [技术栈](#技术栈)
  - [许可证](#许可证)
  - [版本](#版本)

---

## 设计哲学

Sebastian 的每一项设计决策都对应一条明确的设计原则。理解这些原则，即把握了整个系统的设计脉络。

### 1. 声明式设计 —— 配置即能力

**原则**：扩展系统能力不应以修改核心代码为前提。

**实现**：子 Agent 定义集中在 `settings.json` 的 `agents.subagents` 中；首次启动会从 `src/settings.json` 复制到 `~/.sebastian/.settings.json`，之后以该文件为准。技能仍以 Markdown 文件定义：

- 新增子 Agent → 在 `src/settings.json` 或 `~/.sebastian/.settings.json` 的 `agents.subagents` 中添加配置
- 新增技能 → 在 `~/.sebastian/skills/<name>/SKILL.md` 添加一份定义文件

无需修改任何代码，重启即生效。系统的可扩展性由配置约定与文件系统约定（Convention over Configuration）保证，而非硬编码或插件 API。

### 2. 指挥与执行分离 —— 主控 Agent 不直接执行任务

**原则**：一个 Agent 若同时承担指挥与执行职责，其上下文规模将难以控制。

**实现**：Brain Agent（主控 Agent）仅负责意图解析与任务分派（triage）——理解用户意图、规划任务、调度子 Agent、汇总结果。五个子 Agent（CodeWriter / CodeReviewer / PlanAgent / TestRunner / WebSearchAgent）各自维护独立的 LLM 上下文、专属工具集与系统提示词，任务完成后即被销毁。职责单一，提示词聚焦，上下文不受干扰。

### 3. 永不信任 LLM —— 模型输出须先通过安全检查

**原则**：LLM 的输出属于不可信的生成内容，其中任何命令、路径或 URL 均可能被诱导为攻击载荷。

**实现**：LLM 生成的每一条命令在执行前，均须经过路径策略校验与平台沙箱隔离：

```
LLM 输出 → [路径策略] 按 settings.json 的 deny_read / read_only 校验（不限制 $HOME）
         → [沙箱] 平台沙箱按同一配置限制文件读写（Linux: bubblewrap；macOS: sandbox-exec）
```

任何单一防护层被绕过均不会导致整体防线失效——纵深防御的意义在于消除单点故障。

### 4. 隔离优于信任 —— 以边界保障安全

**原则**：与其依赖对代码行为的假设，不如从机制上限制其能力。

**实现**：系统在三个层次上实施隔离：

| 隔离层次 | 手段 | 隔离对象 |
|----------|------|---------|
| 进程级 | 代码在平台沙箱中执行（Linux: bubblewrap；macOS: sandbox-exec） | 宿主文件系统（只读挂载）、敏感目录（隐藏/拒绝访问）、系统能力（`cap-drop ALL`） |
| 交互级 | 终端审批/提问共用 `TERMINAL_IO_LOCK` | 多个 Agent 同时抢 stdin |
| 上下文级 | 子 Agent 独立上下文，任务完成即销毁 | 子 Agent 之间的对话污染与嵌套调度 |

### 5. 优雅降级 —— 允许故障，但必须具备自恢复能力

**原则**：LLM 上下文窗口有限、API 服务会出现波动、模型可能返回空响应——故障属于常态而非例外。

**实现**：三层容错机制递进配合：

- **3 层上下文压缩管线**：大结果落盘 → 微压缩 → LLM 摘要，确保上下文不超限
- **应急反应式压缩**：API 返回 `context_length_exceeded` 时立即压缩并重试（最多 3 次），对话不中断
- **指数退避重试**：API 故障自动重试（最多 5 次）；推理模型返回空内容时记录日志并降级处理，而非静默失效

### 6. 人机协同 —— 机器提出请求，人类做出决定

**原则**：自动化不等同于无人化。不可逆操作的最终决定权应始终保留给用户。

**实现**：危险操作（bash / write / edit / agent 调度）执行前，系统在终端展示工具名、来源 Agent 和参数，等待 `y/N` 确认；审批与提问都是阻塞的普通 `input()`，不做提示符重绘。同时，记忆系统使 Sebastian 能够在跨会话间记录用户偏好与约束——记忆内容均来源于用户在对话中的明确表述。

---

## 架构概览

```
┌──────────────────────────────────────────────────────────────────┐
│                        CLI (Typer)                                │
│                        Brain Agent                                │
└─────────────────────────────┬────────────────────────────────────┘
                              │ 流式输出 + 记忆注入
         ┌────────────────────▼─────────────────────┐
         │              Brain Agent                  │
         │  · 意图解析与任务分派（Triage）            │
         │  · 任务规划（Todo Manager）                │
         │  · 记忆系统（选择 / 提取 / 整合）          │
         │  · 技能加载（Skill Registry）              │
         │  · 子Agent调度                             │
         └──┬──────────┬──────────┬──────────┬──────┘
            │          │          │          │
    ┌───────▼──┐ ┌─────▼────┐ ┌──▼────┐ ┌──▼────────┐
    │CodeWriter│ │CodeReview│ │TestRnr│ │WebSearchAg│
    │ 6 tools  │ │ 4 tools  │ │5 tools│ │  2 tools  │
    └──────────┘ └──────────┘ └───────┘ └───────────┘

    所有工具调用经过 Hook 管道：
    PreToolUse → [日志记录] → [终端 HITL 确认]
    执行过程经过安全管道：
    路径策略（settings.json） → 平台沙箱（bubblewrap / sandbox-exec）
```

**Brain Agent（主控 Agent）** 是唯一与用户交互的顶层 Agent，其系统提示词包含：安全底线、任务规划指令、可用技能与子 Agent 清单，以及动态注入的记忆索引；各工具的使用说明则随工具的 JSON Schema 一起下发。Web 模式（`src/web`）通过 FastAPI 复用同一 Brain Agent 与 Hook/压缩管线，由 `RunManager` 负责后台运行、HITL 交互、中断与定时任务消费，详见 [Web 模式](#web-模式)。

---

## 核心特性

### 多 Agent 协作

Brain Agent 通过 `agent` 工具将子任务路由至专业化子 Agent；子 Agent 完成任务后被销毁，仅将最终结果返回给 Brain 进行自然语言汇总。子 Agent 定义集中在 `settings.json` 的 `agents.subagents` 中（首次启动复制到 `~/.sebastian/.settings.json`），支持用户级覆盖。

| 系统默认子 Agent        | 工具集 | 职责 |
|--------------------|--------|------|
| **code-writer**     | read, ls, glob, write, edit, grep | 阅读并理解现有代码，生成新代码 |
| **code-reviewer**   | read, ls, glob, grep | 审查代码质量、风格与潜在问题 |
| **plan-agent**      | read, ls, grep, glob, bash | 只读调研并产出可执行实施计划 |
| **test-runner**     | read, ls, bash, grep, glob | 执行测试并汇报结果（禁止修改测试代码） |
| **web-search-agent** | web_search, web_fetch | 网络搜索与网页内容提取 |

### 流式 Markdown 渲染

Brain 的流式 token 经过 `console` 按行渲染：标题、粗体/斜体、行内代码、列表、引用、代码块围栏；未闭合的尾行在流结束时 flush。输出由同一把写锁串行化，不会把两段回复混在同一行。开启思考时，思考链以 `Thinking...` 开头、暗灰流式输出，结束后打印分隔线再输出回复；输入行是普通 `input()`，提示符为 `> `（Plan/YOLO 显示 `[PLAN]> ` / `[YOLO]> `），审批与提问直接在终端读取一行。

### 工具系统

所有工具注册于中央 `ToolsRegistry`，每项工具包含四个属性：名称、实现函数、JSON Schema、HITL 标记。工具按 Agent 分配——Brain Agent 可用 16 项内置工具，并在接入 MCP server 后动态追加其暴露的工具；子 Agent 的工具集在运行时动态注册（子 Agent 不允许嵌套调度其他子 Agent）。

| 工具 | HITL | 说明 |
|------|:----:|------|
| `bash` | ✓ | 在平台沙箱中执行 Shell 命令（Linux: bubblewrap；macOS: sandbox-exec） |
| `read` | | 读取文件（文本单次上限 10MB，超出需用偏移量+行数分片；图片 png/jpg/jpeg/webp/gif/bmp ≤15MB 以多模态加载供视觉模型查看；无扩展名或未知扩展名时按文件头识别图片） |
| `write` | ✓ | 覆盖写入文件（阻止 PDF/DOCX） |
| `edit` | ✓ | 精确字符串查找替换（支持 replaceAll） |
| `ls` | | 列出目录内容 |
| `glob` | | 通配符匹配文件 |
| `grep` | | 正则内容搜索 |
| `web_search` | | DuckDuckGo 网页搜索（超时保护；DDGS 失败自动降级百度搜索） |
| `web_fetch` | | 网页正文提取（DDGS 失败自动降级 requests+BeautifulSoup） |
| `todo` | | 任务规划与进度可视化 |
| `load_skill` | | 加载技能文档 |
| `agent` | ✓ | 调度子 Agent |
| `schedule_job` | ✓ | 注册 cron 定时任务（五段表达式，可选持久化） |
| `cancel_job` | ✓ | 取消定时任务（含尚未消费的触发） |
| `list_jobs` | | 列出当前定时任务 |
| `question` | | 终端向用户提问（编号选项 + 自由输入，默认 300s 超时；超时/取消返回未作答） |

### MCP 工具接入

Sebastian 通过 stdio 方式接入第三方 MCP server，把 server 暴露的工具动态注册进 `ToolsRegistry`，Brain Agent 即可像使用内置工具一样调用。启用需在 `settings.json` 的 `mcp` 段配置：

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

- **命名**：工具名以 `<server>__<tool>` 形式注册（如 `my-server__read_file`），避免与内置工具或多 server 重名冲突。
- **审批**：MCP 工具一律按 HITL 工具注册，调用前必须经人工确认（`/yolo` 模式除外），与内置破坏性工具保持一致。
- **日志分流**：启动时只有 server 握手成功才同时打印终端与写入日志；server 自身的 stderr 一律导向 `get_log` 日志文件（前缀 `[mcp:<server>]`），不回显终端。
- **优雅降级**：MCP 全局关闭、某个 server 启动/枚举失败，或 fastmcp 未安装时，只记日志并跳过，不影响 CLI 启动。
- **配置位置**：用户 `~/.sebastian/settings.json` 优先，缺失/损坏时回退到项目内置 `src/settings.json`。

### 记忆系统

记忆常开，存放在 `~/.sebastian/.memory/`：`MEMORY.md` 只做索引，同目录其它 markdown 存条目。Agent **不会每轮读取**；用户说出稳定偏好时才写入，本任务确实需要旧偏好时才读索引。索引缺失时自动创建。对该目录下文件的写/改不弹 HITL。

### 安全体系

路径策略 + 人机确认：

| 层级 | 模块 | 职责 |
|------|------|------|
| 路径层 | `path_policy.py` | 仅按 settings.json 的 `deny_read` / `read_only` 校验（解析符号链接后判断，不限制 `$HOME`） |
| 确认层 | 终端 HITL 确认 | 破坏性操作须经用户确认方可执行 |

### 人机协同审批

HITL 使用终端确认（`src/utils/interaction.py`）：

- 危险工具（bash / write / edit / agent 调度）执行前，在终端展示工具名、来源 Agent 和参数。
- 默认 `[y/N]`；空输入、EOF、非交互终端、300 秒未响应一律拒绝。
- 所有工具参数打印前会清洗 ANSI 转义，防止终端注入。
- 输入串行化由 `TERMINAL_IO_LOCK` 保证：同一时刻只有一个终端提示在等待输入。
- **子 Agent 内部工具不再逐个审批**：主 Agent 的 `agent` 调度仍需审批，批准即授权该子 Agent 在其工具集内执行；审批时请看清 `agent_name` 和 `task`。
- 子 Agent 与流式回复的输出直接写入终端（`console`），不做提示符重绘。
- 不依赖 Tkinter / `DISPLAY` / `python3-tk`，SSH、WSL、无桌面环境可用。

### Agent 提问

`question` 工具让 Brain Agent 主动向用户提问并同步等待作答：

- **提问 ≠ 审批**：审批回答“是否允许执行”（布尔值），提问回答“具体选什么/是什么”（文本），因此 `question` **不是 HITL 工具**。
- 终端展示问题与 2-6 个互斥选项；用户可输入编号，也可直接输入自由文本。
- 空回答会重新提示；默认 300 秒超时（`timeout` 可调，5-3600），超时默认拒绝。
- 结果为结构化状态：`answered` / `timeout` / `cancelled` / `unavailable` / `error`。非 `answered` 时附带 `hint`，引导 Agent 用默认值继续或在正文中提问。
- 非交互终端返回 `unavailable`；Plan 模式下可用。

### 沙箱系统

代码执行按平台选择后端：**Linux 使用 bubblewrap 命名空间隔离，macOS 使用系统内置的 sandbox-exec（Seatbelt）**：

- **Linux**：PID、IPC、UTS、cgroup 隔离；`--cap-drop ALL` 丢弃全部能力；宿主文件系统只读挂载，`~` 可写；敏感路径（`.ssh`、`.aws`、浏览器配置、凭据存储、Shell 历史等）以 tmpfs 覆盖隐藏；配置路径（`.bashrc`、`.gitconfig`、语言工具链等）只读挂载
- **macOS**：通过动态生成的 SBPL 配置限制写入范围（仅 `~`、临时目录与标准流可写），对敏感路径同时拒绝读写；`deny_read` 是「拒绝访问」而非 tmpfs 隐藏。`sandbox-exec` 已被 Apple 标记为弃用，但当前 macOS 仍可用；如系统移除该命令，可设置 `sandbox.enabled=false` 显式降级
- 环境变量白名单：仅透传 `PATH` / `LANG` / `TERM` / `TZ` 等基础变量，`LLM_API_KEY` 等密钥不会进入沙箱；需要额外变量时在 `settings.json` 的 `sandbox.env_allow` 显式列出
- 网络由 `unshare_net` 控制：默认 `false`（允许网络）；设为 `true` 时 Linux 使用 `--unshare-net`，macOS 使用 `(deny network*)`
- 执行超时 180 秒；Linux 下沙箱生命周期与父进程绑定，父进程退出时沙箱随之终止
- 用户 `settings.json` 存在时：`deny_read` / `read_only` 以用户声明为准（显式空列表也会覆盖默认名单），未声明时沿用默认配置；标量键缺失时回退默认配置。用户文件缺失或解析失败时整体使用默认配置
- 若 `sandbox.enabled=false`，命令将直接在宿主机执行（日志会打印一次性告警），此时仅靠 HITL 兜底

### Hook 系统

事件驱动的插件机制，在 Agent 生命周期的三个节点注入自定义逻辑：

| 事件 | 触发阶段 | 已注册钩子 |
|------|----------|-----------|
| **PreToolUse** | 工具执行前 | 调用日志 + 终端 HITL 确认 |
| **PostCompletion** | LLM 响应完成后 | Token 消耗累计 |
| **Stop** | 一轮对话结束后 | 本轮 Token 消耗汇总 + 上下文占用统计（着色） |

### 上下文压缩

**每轮 AgentLoop 自动评估**、按 token 预算逐层触发的三层递进式压缩管线（所有阈值相对模型上下文窗口计算，窗口由 `.env` 中的模型名动态解析，陌生模型按 128K 兜底）：

1. **大结果落盘**：单条工具结果超上限（5% 窗口 token）时立即持久化至磁盘（sha256 内容寻址去重），上下文仅保留路径与头尾预览——大内容从源头不进上下文
2. **微压缩**：总 token 超过 50% 窗口时，旧工具结果**先落盘再替换**为占位符（无损，可随时重读）
3. **LLM 摘要**：总 token 超过 75% 窗口时调用 API **分段摘要**（单次输入恒有界，不会溢出），原始对话存档为 transcript，system 提示词与最近一轮完整工具周期保留；保留尾部再按 token 预算收口（同样无损，原文已落盘），避免单轮内堆积的文本撑爆窗口后压缩无法收敛

触发指标统一为 token——不按消息条数裁剪。条数阈值与窗口大小无关，在长窗口下会抢跑并饿死微压缩/摘要，且裁剪不落盘会不可逆地丢掉关键消息。

上下文溢出时另触发**应急反应式压缩**（压缩后重建请求，最多 3 次重试，可收敛）；每轮对话结束终端显示当前上下文占用（按 75%/95% 阈值着色）；`/compact` 命令可手动触发。压缩管线采用启发式 token 估算（CJK≈1、其他≈0.25/字符），不引入额外依赖。

**TODO 计划注入与压缩**：`<TODO>` 块允许被压缩，不进入保护名单。AgentLoop 在每轮压缩与后台结果收集之后、首次模型调用之前，检查当前任务计划的快照是否还在上下文中——只有缺失时才追加；工具执行后也按同一规则刷新。因此历史副本被摘要掉后当前计划仍可见，同时状态未变化时不会每轮累积重复的 `<TODO>` 块。

**防重复读取四道防线**：占位符自带落盘指引（sha256/大小/分页提示）；已落盘文件清单注入 system 提示词（Brain 与子 Agent，最近 20 条环形淘汰）；同内容重复落盘自动告警；累计 ≥3 次触发熔断警告——LLM 不会陷入"读大文件→被压缩→再读"的循环。

### 定时任务

`schedule_job` / `cancel_job` / `list_jobs` 提供 Unix 五段 cron 调度（分钟 小时 日 月 星期，周日=0）。注册与取消需要人工审批；任务可选择 `durable=true` 持久化到 `~/.sebastian/.scheduled_jobs.json`，下次启动自动恢复。调度线程每秒匹配一次，命中后进入消费队列；待执行任务只在 REPL 轮次边界由主线程处理，避免与终端输入/审批抢 stdin。`agent_lock` 的所有权统一在 `run_agent()`：整个用户轮次或 cron 轮次持锁执行，`/plan`、`/approvals`、`/yolo`、`/compact`、`/quit` 也持同一把锁，因此上下文和模式不会被并发修改。cron 在 Plan 下临时切 Build，执行完恢复 Plan；取消任务时也会移除尚未消费的触发。

#### 底层运行机制

```text
1. 启动
   start_scheduler()
     → load_durable_jobs()        # .scheduled_jobs.json
     → Thread(cron_scheduler_loop, daemon=True)

2. 注册
   schedule_job(cron="*/2 * * * *", prompt="run date", durable=True)
     → 写入 scheduled_jobs
     → durable=True 时立即写 .scheduled_jobs.json
     → 该工具是 HITL，注册前需要黄色审批

3. 触发
   调度线程每 1 秒检查一次（不是每 2 分钟检查一次）
     → cron_matches 命中 → cron_queue.append(job)
   REPL 下一轮边界 _run_pending_cron_jobs()
     → run_agent() 抢 agent_lock（用户轮次忙时等待）
     → run_stream(None) 消费队列
     → 注入 <SYSTEM_REMINDER>定时任务触发：run date</SYSTEM_REMINDER>
     → LLM 调 bash(date)，bash 仍需 HITL 审批
       （Plan 下会临时切 Build，但不会跳过审批；YOLO 才免审批）

4. 关闭
   scheduler daemon 线程随进程退出
   durable 任务还在 .scheduled_jobs.json
   下次启动 start_scheduler() 恢复
```

补充：

- **非 durable 任务只执行一次**：调度命中后立即从 `scheduled_jobs` 移除；只有 `durable=true` 的任务会持续按 cron 重复。
- **只在 REPL 轮次边界执行**：用户停在输入行时不会运行 cron，任务会等到下一次提交/回车后再执行，避免冲散输入和 HITL 审批。
- **更新时机**：durable 任务在注册时写盘；执行命中本身不再重复写盘，任务定义保持不变。

### 斜杠命令补全

输入 `/` 时，prompt_toolkit 会实时过滤并展示候选斜杠命令（网格排列）；唯一前缀按 Enter 会补全并执行（如 `/yo` → `/yolo`），多个候选时保留菜单等待继续选择。非 TTY / dumb 终端自动回退到普通 `input()`；输出先做 ANSI 清洗再写入终端。

### 会话管理

- CLI 会话保存为 JSONL 文件：`~/.sebastian/session/{session_id}.jsonl`
- 退出时自动保存，`sebastian -s <SESSION_ID>` 恢复会话；自动保留最近 10 个会话
- 对话内支持 `/compact` 手动压缩
- Web 会话独立保存在 `~/.sebastian/sessions/web/{session_id}.jsonl`，`sessions` 表作索引，详见 [Web 模式](#web-模式)

### 规划/执行/免审批三模式

Sebastian 提供 **Plan（/plan，只读规划）**、**Build（/approvals，审批执行）** 与 **Auto（/yolo，免审批执行）** 三种模式，登录默认 Build：

- `/plan` 进入 Plan：Brain 仅可用 `read` / `glob` / `grep` / `ls` / `todo` / `web_search` / `web_fetch` / `load_skill` / `question`，执行类工具（`bash` / `write` / `edit` / `agent` / `schedule_job` / `cancel_job` / `list_jobs`）从工具 schema 中移除并被拒绝执行；system 提示词动态注入"以调研与规划为主"的行为引导，并要求模型在计划完成后主动询问用户：立即退出执行还是修改计划
- `/approvals` 恢复 Build（审批执行）：全部工具可用，HITL 工具（`bash` / `write` / `edit` / `agent` / `schedule_job` / `cancel_job` / 全部 MCP 工具）执行前在终端等待人工审批
- `/yolo` 进入 YOLO（Auto）：全部工具可用，且**所有工具调用跳过人工审批**（仅写日志，不在终端打印），请谨慎使用；`/approvals` 恢复审批
- cron 唤醒在 Plan 下会临时以 Build 执行，结束后恢复 Plan；终端的 `> ` / `[PLAN]> ` / `[YOLO]> ` 提示当前模式

### 技能系统

技能文档存放于 `~/.sebastian/skills/<name>/SKILL.md`（YAML frontmatter + Markdown 正文），Brain Agent 通过 `load_skill` 工具按需加载。技能完全可插拔，添加或删除文件无需修改代码。

---

## 快速开始

### 环境要求

- **操作系统**：Linux 或 macOS
- **Python**：>= 3.10
- **沙箱依赖**：Linux 需安装 `bubblewrap`（`sudo apt install bubblewrap`）；macOS 使用系统内置 `sandbox-exec`，无需额外安装
- **网络**：可访问 DeepSeek API（或任何兼容 OpenAI API 格式的后端）

### 安装

```bash
# 1. 克隆仓库
git clone <your-repo-url> Sebastian
cd Sebastian

# 2. 一键安装（推荐）：检测/安装平台沙箱依赖，创建 .venv 并安装项目
chmod +x install.sh
./install.sh
```

`install.sh` 支持 `--python 3.12`、`--venv DIR`、`--skip-bwrap`、`--dry-run`。Linux 上会自动检测/安装 bubblewrap；macOS 上只检测系统内置的 `sandbox-exec`。它会在 `~/.local/bin/sebastian` 创建启动器，并把该目录永久写入当前 shell 的配置文件（zsh: `~/.zshrc`；bash: `~/.bashrc` 或 `~/.bash_profile`），之后直接运行 `sebastian` 即可，**不需要手动激活虚拟环境**；当前终端如需立即生效，执行 `source` 对应配置文件。

也可以手动安装：

```bash
pip install -e .
# Linux
sudo apt install bubblewrap
# macOS 无需安装沙箱依赖（使用系统自带 sandbox-exec）
# Web 模式额外依赖
pip install fastapi uvicorn jinja2 sqlmodel "pwdlib[argon2]" python-multipart
```

运行安全相关单测：

```bash
python test/run_all.py
```

### 配置 API Key

```bash
# 交互式配置向导（API Key 输入时前缀明文显示、其余以 * 掩码）
sebastian setup
```

配置写入项目根目录 `.env`：

```bash
LLM_MODEL=deepseek-v4-flash
LLM_API_KEY=sk-your-key
LLM_BASE_URL=https://api.deepseek.com
```

支持任何兼容 OpenAI API 格式的服务（OpenAI、DeepSeek、Ollama、vLLM 等）。

`setup` 只配置模型、API Key 与 Base URL，**不能设置思考强度**。启动后默认开启思考且为中等强度；只有对话内 `/model` 可以调整思考强度。

### 启动

```bash
sebastian
```

也可以以 Web 模式启动浏览器控制台：

```bash
sebastian daemon                          # 默认监听 127.0.0.1:8000
sebastian daemon --host 0.0.0.0 --port 9000
```

浏览器打开 `http://127.0.0.1:8000`，首次登录默认管理员用户名为当前系统用户名，初始密码 `admin`，登录后会强制修改用户名/密码。Web 模式使用 FastAPI / Uvicorn / Jinja2 / SQLModel / pwdlib 等依赖，若从零安装需确保它们已安装（如 `pip install fastapi uvicorn jinja2 sqlmodel "pwdlib[argon2]" python-multipart`）。

```
Welcome lem0ntr1！I'm Sebastian. [输入 'quit' 退出]

> 帮我写一个计算斐波那契数列的 Python 脚本并运行它
------------------------
[TOOL] Brain_Agent 创建并运行斐波那契脚本
------------------------
已创建 fib.py，并运行得到 fib(10) = 55。
------------------------
[ctx: 11.1%] [tokens: 12345]
> quit
会话已保存，使用：sebastian -s 20260812-1530-a7f3 即可恢复会话
Bye
```

---

## CLI 命令

### 启动命令

```bash
sebastian                       # 标准启动（新建会话）
sebastian -v / --version        # 显示版本
sebastian -s <SESSION_ID>       # 恢复指定会话
sebastian --session <SESSION_ID>
sebastian setup                 # API 配置向导（密钥掩码输入）
sebastian daemon [--host 127.0.0.1] [--port 8000]   # 启动 Web 控制台（前台运行，Ctrl+C 退出）
```

### 对话内命令

| 命令 | 说明 |
|------|------|
| `quit` / `/quit` / `/exit` | 保存会话并退出 |
| `/plan` | 进入 Plan 只读规划模式（仅调研/规划工具可用） |
| `/approvals` | 进入审批执行模式（Build，全部工具可用，危险操作需审批） |
| `/yolo` | 进入 YOLO 免审批模式（全部工具可用，不再人工审批） |
| `/model` | 设置思考强度：关闭 / 中等（默认）/ 最高，仅当前会话生效 |
| `/compact` | 手动触发上下文 LLM 摘要压缩 |
| `/cron` | 列出所有定时任务 |
| `/background` | 列出正在运行的后台任务 |
| `/tools` | 列出主 Agent 可调用的工具及简要描述 |
| `/help` | 列出所有命令的用法 |
| `Ctrl+C` / `Ctrl+D` | 中断当前操作并保存会话退出 |

会话会在每轮 AgentLoop 的关键节点自动落盘（用户消息、助手回复、工具结果写入后），`Ctrl+C`、`Ctrl+D`、`SIGTERM`、`SIGHUP` 也会先保存再退出；`kill -9` 无法捕获，最多丢失最后一条尚未落盘的消息。恢复会话时若发现 `tool_calls` 缺少对应的 `tool` 响应，会自动补一条“中断”占位结果，保证 OpenAI 消息契约。

### 思考强度

`setup` 只写入模型、API Key 与 Base URL，**不能设置思考强度**。启动后默认开启思考且为中等强度；只有对话内 `/model` 可以调整思考强度，三档为关闭 / 中等 / 最高。设置仅当前会话生效，模型仍由 `.env` 的 `LLM_MODEL` 决定。

部分模型强制思考、无法关闭（如 Grok 4.x、GLM-5.3、Kimi K3、Gemini 4），`/model` 菜单会置灰并说明原因；厂商由 `LLM_BASE_URL` 自动识别。

---

## Web 模式

`sebastian daemon` 提供与 CLI 共用同一套 Brain Agent / 工具 / Hook / 压缩管线的浏览器控制台：FastAPI 负责页面与 JSON 接口，Jinja2 服务端渲染页面，SQLModel + SQLite 负责管理员、登录会话与会话索引；交互采用「HTTP 请求 + 前端轮询」，暂不做 SSE 流式输出。

### 启动与登录

- 前台启动 uvicorn，启动时同步 Web 会话索引，并启动 cron 调度线程与消费线程；`Ctrl+C` 退出。
- 首次启动时若 `admin` 表为空，自动创建管理员：用户名 = 当前系统用户名，初始密码 `admin`，`must_change_passwd=True`。
- 登录：`GET /login` 渲染表单，`POST /login` 校验通过后写入一条 `admin_session` 记录，并向浏览器下发 `session` Cookie；首次登录会强制跳转 `/change-password`。
- 登录态采用**服务端会话**：Cookie 只保存 `secrets.token_urlsafe(32)` 随机 token（`HttpOnly`、`SameSite=Lax`、7 天有效），服务端 `admin_session` 表保存 token、用户名与过期时间；登出会删除记录并清 Cookie，旧 token 立即失效；每次登录会顺带清理已过期会话。
- 修改密码/用户名：校验当前密码、新密码至少 5 位、两次输入一致、用户名未被占用；支持同时修改用户名（主键），并同步 `admin_session` 中的用户名；首页提供「修改密码」链接。
- 本地默认通过 HTTP 访问，Cookie 的 `secure=False`；对外部署时应置于 HTTPS 反向代理之后并将 `secure` 改为 `True`。

### 会话与聊天页

- 页面布局：左侧 1/3 为可滚动历史会话列表（新建 `＋`、重命名 `✎`、删除 `×`，点击加载历史），右侧 2/3 为消息区，底部为输入框、`+` 文件按钮以及发送/中断按钮。
- 会话文件：`~/.sebastian/sessions/web/{session_id}.jsonl`，一行一条消息；`sessions` 表仅作索引（`session_id` / `title` / `updated_at`）。标题取首条用户消息（去掉附件标记与 `<SYSTEM_REMINDER>` 标签后截断 30 字）或由用户手动重命名（最长 80 字）；删除会话会同时删除 jsonl 与索引行。
- 写盘策略：跳过 system 消息、去除图片 base64，采用原子替换写入；用户输入、助手消息、工具结果每次变化都会写检查点，运行结束或异常时兜底保存；加载历史时自动修复悬空 `tool_call`（补一条中断占位 tool 消息）以保持 OpenAI 消息契约。
- 对话执行：发送后后端为该会话启动一次运行（全局同一时间只允许一个运行，重复提交返回 409）；运行期间前端每 700ms 轮询 `GET /api/runs/{run_id}`，思考内容、工具调用与工具结果随检查点写入并通过 `GET /api/sessions/{id}/messages` 增量同步；完成后完整回复（非流式）追加到页面并用内置零依赖 Markdown 渲染器显示。
- 上下文与压缩：Web 会话同样经过 `CompactionPipeline`（每轮模型调用前评估大结果落盘 / 微压缩 / 摘要，溢出时触发反应式压缩），也支持 `/compact` 手动压缩；CLI 与 Web 会话文件相互隔离（`~/.sebastian/session/` 与 `~/.sebastian/sessions/web/`）。
- 运行中刷新或重新打开会话：`GET /api/sessions/{id}/active-run` 返回当前运行与待处理交互，前端自动恢复轮询以及审批/提问卡片。

### 文件上传与附件

- 输入框左侧 `+` 支持上传任意类型文件（不支持目录），单文件上限 10 MB；服务端将内容复制到 `/tmp/sebastian_web_<随机串>_<清洗后的文件名>`，原文件不会被修改。
- 发送时前端将每个文件的 `/tmp` 路径以 `<href='/tmp/...' />` 的形式放在用户输入之前，提示 LLM 读取对应副本；浏览器上传不会暴露本机原始路径。
- `/tmp` 副本不会自动删除，由系统清理或后续手动处理。

### HITL、中断与命令

- **审批 / 提问卡片**：Web 模式下 `hitl_hook` 与 `question` 工具会把交互登记为 interaction 并阻塞等待，前端在输入框上方弹出与输入框等宽的卡片；点击允许/拒绝/提交回答后调用 `/api/interactions/{id}/resolve`，成功后卡片消失。交互默认 300 秒超时。
- **中断**：运行中「发送」按钮变为实心方块，点击调用 `POST /api/runs/{run_id}/cancel`；流式输出、等待审批/提问可立即中断，正在阻塞执行的工具会在返回后、下一轮模型调用前停止；被跳过的工具调用会补「已中断」tool 响应，运行状态标记为 `cancelled`。
- **斜杠命令**：输入框支持 `/` 补全，提交后通过 `POST /api/commands` 执行，支持 `/help`、`/tools`、`/cron`、`/background`、`/model`、`/compact`、`/plan`、`/approvals`、`/yolo`；Web 不提供 `/quit`、`/exit`（使用侧栏退出登录）。`/model` 无参数会给出三档思考强度选项卡片，可点击或直接输入 `/model <编号>` / 数字编号切换；`/plan` 与 `/yolo` 会在输入框前显示 `[PLAN]` / `[YOLO]` 标识。
- **定时任务**：Web 进程启动时同样会启动 cron 调度与消费线程；到期任务在固定的「定时任务会话」（`CRON_SESSION_ID`）中执行并写入 Web 会话文件，刷新页面即可在左侧看到；Plan 模式下 cron 临时以 Build 执行，结束后恢复 Plan；若定时任务需要工具审批，打开该会话即可看到卡片。

### 数据存储与接口

Web 数据库为 `src/web/database/sessions.db`（SQLite），包含三张表：`admin`（管理员，用户名主键、Argon2id 密码哈希、强制改密标记）、`admin_session`（登录会话 token、用户名、时间戳与过期时间）、`sessions`（Web 会话索引）。会话消息正文保存在 `~/.sebastian/sessions/web/*.jsonl`。

主要路由：

| 类型 | 路由 | 说明 |
|------|------|------|
| 页面 | `GET/POST /login`、`POST /logout` | 登录 / 退出；表单 `x-www-form-urlencoded`，成功 303 跳转，失败 400 重渲染 |
| 页面 | `GET /`、`GET/POST /change-password` | 会话列表与聊天页 / 修改密码 |
| 会话 | `POST /api/sessions`、`PATCH /api/sessions/{id}`、`DELETE /api/sessions/{id}` | 新建、重命名、删除（执行中返回 409） |
| 会话 | `GET /api/sessions/{id}/messages`、`GET /api/sessions/{id}/active-run` | 历史消息 / 当前运行与待处理交互 |
| 运行 | `POST /api/sessions/{id}/runs`、`GET /api/runs/{id}`、`POST /api/runs/{id}/cancel` | 发起对话（202）、轮询状态、中断 |
| 交互 | `GET /api/runs/{id}/interactions`、`POST /api/interactions/{id}/resolve` | 查询并提交审批/提问结果 |
| 其他 | `POST /api/uploads`、`POST /api/commands` | 上传文件、执行斜杠命令 |

JSON 接口未登录返回 `401`，未完成首次改密返回 `403`；错误统一为 `{"detail": "..."}`。更完整的字段与状态机说明见 `.trae/documents/Web前端API契约.md`。

---

## 项目结构

```
Sebastian/
├── cli.py                          # CLI入口（交互循环、会话保存/恢复、setup密钥掩码输入）
├── pyproject.toml                  # 项目元数据与依赖（setuptools）
├── requirements.txt                # 依赖清单（版本下限与注释）
├── install.sh                      # 一键安装（uv/沙箱依赖/.venv/启动器/PATH）
├── .env                            # API密钥配置（gitignore保护）
│
├── src/
│   ├── config.py                   # LLM客户端配置（OpenAI兼容）
│   ├── agent_runner.py             # Agent核心引擎（对话循环/流式输出/HITL锁定/周期压缩）
│   │
│   ├── agents/
│   │   └── brain_agent.py          # Brain Agent 中央调度器（分派/任务规划/技能/子Agent/记忆）
│   │
│   ├── tools/
│   │   ├── tools_registry.py       # 工具注册中心（单例，按Agent分配，HITL标记）
│   │   └── toolkits/               # 16项内置工具 + MCP桥接
│   │       ├── bash.py             # 沙箱命令执行
│   │       ├── read.py / write.py / edit.py / ls.py / glob.py / grep.py
│   │       ├── web_search.py / web_fetch.py
│   │       ├── question.py         # 终端提问（选项 + 自由输入）
│   │       ├── mcp.py              # 启动时把MCP server工具动态注册进ToolsRegistry
│   │       ├── todo_manager.py     # 任务规划/进度提醒
│   │       ├── skill_registry.py   # 技能文档加载
│   │       ├── cron_job.py         # 定时任务工具（注册/取消/列表）
│   │       └── subagent.py         # 子Agent生成/调度/动态工具注册
│   │
│   ├── sandbox/
│   │   ├── base.py                 # 沙箱公共逻辑：配置合并/环境白名单
│   │   ├── bubblewrap.py           # Linux bwrap 沙箱管理器
│   │   ├── seatbelt.py             # macOS sandbox-exec（SBPL）后端
│   │   ├── __init__.py             # 按平台选择后端的工厂
│   │   └── settings.json           # 沙箱配置（隐藏路径/只读路径）
│   │
│   ├── mcp/                        # MCP客户端接口（仅stdio传输）
│   │   ├── config.py               # 读settings.json的mcp段（用户→项目默认两级回退）
│   │   └── stdio_client.py         # 同步Wrapper：连接/握手/列工具/调工具/关闭
│   │
│   ├── hooks/                      # Event-driven钩子系统
│   │   ├── hooks_registry.py       # 钩子注册中心（3事件）
│   │   ├── pre_tool_use/           # 日志记录 + 终端 HITL 确认
│   │   ├── post_completion/        # Token统计
│   │   └── stop/                   # Token汇总 + 上下文占用统计
│   │
│   ├── prompts/                    # 可复用提示词片段
│   │   ├── security.md             # 安全底线（路径/命令/凭据/网络）
│   │   └── tools/                  # 工具说明书（并入对应工具 JSON Schema 的 description）
│   │
│   ├── utils/                      # 工具函数
│   │   ├── memory_system.py        # .memory/ 索引 + 条目，开关与提示词
│   │   ├── compaction_pipeline.py  # 3层上下文压缩管线（预算驱动/无损降级/分段摘要）
│   │   ├── model_windows.py        # 模型名→上下文窗口解析（.env 动态映射）
│   │   ├── thinking.py             # 厂商识别与思考强度参数映射
│   │   ├── thinking_state.py       # 会话级思考强度状态（/model）
│   │   ├── interaction.py          # 终端审批/提问（阻塞 input）
│   │   ├── completion_input.py     # REPL 输入：prompt_toolkit 斜杠补全（仅补全）
│   │   ├── slash_commands.py       # 斜杠命令清单与前缀匹配
│   │   ├── console.py              # 终端输出：emit/流式 Markdown 渲染
│   │   ├── exceptions.py           # 自定义异常
│   │   ├── path_policy.py          # 按 settings.json 校验路径
│   │   ├── tokens_caculator.py     # 累计Token计数
│   │   ├── session_id_container.py # 会话ID容器
│   │   ├── user_info.py            # 当前OS用户名
│   │   ├── datetime_utils.py       # 格式化时间
│   │   ├── cron_job_manager.py     # cron 调度线程/队列/持久化
│   │   └── load_prompt.py          # 提示词片段加载
│   │
│   ├── web/                        # Web 模式（FastAPI + Jinja2 + SQLModel）
│   │   ├── app.py                  # 页面与 JSON API 路由
│   │   ├── daemon.py               # `sebastian daemon` 入口（uvicorn + cron 调度）
│   │   ├── database/
│   │   │   └── sql_manager.py      # SQLModel 模型与 SQLManager（admin/admin_session/sessions）
│   │   ├── service/                # 业务层
│   │   │   ├── login.py            # 密码校验
│   │   │   ├── account.py          # 改密 / 改名
│   │   │   ├── session.py          # 登录会话与认证依赖
│   │   │   ├── web_session.py      # Web 会话 jsonl 读写、标题与消息契约修复
│   │   │   ├── run_manager.py      # 后台运行 Agent、HITL 交互、中断、cron 消费
│   │   │   └── commands.py         # Web 斜杠命令
│   │   └── templates/              # Jinja2 页面（base/login/change_password/index）
│   │
│   └── logs/
│       └── app_log.py              # 日志（写入 ~/.sebastian/logs/）
```

用户数据目录（`~/.sebastian/`）：

```
~/.sebastian/
├── settings.json       # 用户配置（mcp/sandbox 等）
├── .settings.json      # 子Agent配置（首次从 src/settings.json 复制）
├── skills/             # 技能文档（SKILL.md）
├── .memory/            # MEMORY.md 索引 + 条目文件
├── session/            # CLI 会话存档（JSONL，保留最近10个）
├── sessions/web/       # Web 会话存档（JSONL，每个会话一个文件）
├── logs/               # 应用日志
├── .scheduled_jobs.json  # 持久化定时任务
├── .transcripts/       # 上下文压缩时的对话存档
└── .task_outputs/      # 大工具结果落盘
```

Web 模式数据库默认位于项目内的 `src/web/database/sessions.db`；上传的文件副本位于 `/tmp/sebastian_web_*`。

---

## 技术栈

| 分类 | 技术 |
|------|------|
| **语言** | Python >= 3.10 |
| **CLI 框架** | Typer |
| **REPL 补全** | prompt_toolkit（输入 `/` 时实时过滤候选；非 TTY 回退 `input()`） |
| **LLM SDK** | OpenAI（兼容 DeepSeek / OpenAI / Ollama / vLLM） |
| **沙箱隔离** | bubblewrap（Linux 命名空间）/ sandbox-exec（macOS Seatbelt） |
| **终端审批** | 阻塞 `input()`（无提示符重绘，无图形依赖） |
| **网页搜索** | DuckDuckGo（ddgs）+ 百度搜索（baidusearch，降级） |
| **网页正文提取** | ddgs + requests + beautifulsoup4 + lxml（降级） |
| **MCP 客户端** | fastmcp（stdlib + MCP SDK，stdio 传输） |
| **Web 框架** | FastAPI + Uvicorn（Jinja2 服务端模板，无前端构建步骤） |
| **Web 认证与存储** | 服务端 Session（SQLModel + SQLite，pwdlib Argon2id） |
| **配置管理** | python-dotenv |
| **构建系统** | setuptools |

依赖控制原则：核心依赖保持精简，仅保留代码实际使用的 pip 包——CLI/LLM/配置类（typer、prompt_toolkit、openai、python-dotenv）、网页搜索与正文提取降级类（ddgs、baidusearch、requests、beautifulsoup4、lxml）、MCP 客户端（fastmcp）；Web 模式额外使用 fastapi、uvicorn、jinja2、sqlmodel、pwdlib[argon2]、python-multipart。

---

## 许可证

MIT License

## 版本

**v1.0.0**
