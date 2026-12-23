## Agent

> 此工具需要用户确认后方可执行。

Dispatch a specialized sub-agent with an isolated context. Requires user confirmation.

- Provide `agent_name` exactly as listed and a self-contained `task` (goal, constraints, expected output) — the sub-agent cannot see the conversation.
- The sub-agent returns only its final result; summarize it for the user.
- Approving this call authorizes the sub-agent's internal tools; they are not confirmed one by one.
- Do not dispatch for work you can finish with a single direct tool call.
- **Main Agent only.** Sub-agents must never call this tool; nested dispatch is forbidden and rejected even if it is configured by mistake.
- `background=True` returns a `bg_id` immediately and runs the sub-agent asynchronously.
- Background results are collected passively by `collect_background_results()` at the start of the next AgentLoop turn. If the current turn ends first, the result cannot arrive in this turn: tell the user to send a new message / start a new chat round to receive it.
- Do not poll or dispatch duplicate background agents. If you need the result to continue, do not use `background`.