# Browser ↔ backend API (v1)

The backend (`app.py`) is an authenticated, whitelisting proxy in front of the Hermes API Server.
Every `/api/*` route except `/api/login` needs the session cookie (same origin, sent automatically).

**CSRF rule:** every non-GET request MUST send `X-Requested-With: hermes-web`, or it gets 403.
Any **401** means "show the login screen". Errors look like `{"error": {"message": "..."}}` (sometimes `{"error": "..."}` from Hermes: handle both).

## Auth
| Method | Path | Body | Response |
|---|---|---|---|
| POST | `/api/login` | `{"password"}` | 204 · 401 wrong · 429 locked out |
| POST | `/api/logout` | — | 204 |
| GET | `/api/me` | — | `{"ok": true}` |

## Status, models, catalog
| Method | Path | Response |
|---|---|---|
| GET | `/api/health` | `{"status": "ok"\|..., "version", "platforms": {"telegram": "connected", ...}, "active_runs": int\|null}` |
| GET | `/api/models` | `{"current": {"model", "provider"}, "providers": [{"slug", "name", "is_current", "authenticated", "models": [str], "free_tier"}]}` — only providers with `authenticated: true` are useful to pick |
| GET | `/api/skills` | `{"data": [{"name", "description", "category"}]}` (~390 items: filter client-side) |
| GET | `/api/toolsets` | `{"data": [{"name", "label", "description", "enabled", "configured", "tools": [str]}]}` (read-only) |

## Sessions
`Session` fields: `id, title, model, started_at, last_active (unix s), message_count, tool_call_count, input_tokens, output_tokens, reasoning_tokens, cache_read_tokens, estimated_cost_usd, actual_cost_usd, pinned, archived, preview, parent_session_id`. Any may be missing or null.

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/sessions` | — | `{"data": [Session]}`: web sessions, pinned first, then most recently active. Archived rows are included (`archived: true`); the UI hides them unless "Show archived" |
| POST | `/api/sessions` | `{"title"?, "model"?, "provider"?, "reasoning_effort"?}` | 201 `{"session"}`. With model+provider, the model is locked for this chat |
| GET | `/api/sessions/{id}` | — | `{"session"}` (usage numbers for the info panel) |
| PATCH | `/api/sessions/{id}` | any of `{"title", "pinned", "archived"}` | `{"session"}` |
| DELETE | `/api/sessions/{id}` | — | 200 |
| POST | `/api/sessions/{id}/fork` | `{"title"?}` | 201 `{"session"}` (copy of the whole chat; open it) |
| POST | `/api/sessions/{id}/model` | `{"model", "provider", "reasoning_effort"?}` | 200: switches the model for the next turns of this chat |
| GET | `/api/sessions/{id}/messages` | — | `{"data": [Message]}` oldest first |
| POST | `/api/sessions/{id}/chat/stream` | `{"message": str \| [Part]}` | `text/event-stream` (below) |

`reasoning_effort`: `"off" | "low" | "medium" | "high"` (omit = Hermes default).

`Message`: `{"id", "role": "user"|"assistant"|"tool"|"system"|"session_meta", "content": str|[Part]|null, "tool_name"?, "timestamp"?, "reasoning"?}`. Show `user`/`assistant` rows with content; `tool` rows as collapsed chips; skip the rest.

`Part` (attachments): `{"type": "text", "text"}` or `{"type": "image_url", "image_url": {"url": "data:image/png;base64,..."}}`. Images only (png/jpeg/webp/gif), each ≤ 5 MB, ≤ 6 per message, total request ≤ 9 MB (the UI's limits; the server refuses a `Content-Length` over 10,000,000 bytes and image URLs over 7,000,000 characters). A plain string message over 60,000 characters is cut without an error, also in steer and in Claude Code messages; `Part` texts are passed on as they are.

## Runs (a turn in progress)
`run_id` comes from any stream event payload.

| Method | Path | Body | Use |
|---|---|---|---|
| GET | `/api/runs/{run_id}` | — | `{"status": "queued"\|"running"\|"waiting_for_approval"\|"completed"\|"failed"\|"cancelled", "output"?, "error"?}` |
| POST | `/api/runs/{run_id}/stop` | — | stop the agent (the Stop button) |
| POST | `/api/runs/{run_id}/steer` | `{"text"}` | inject guidance into the running turn (typing while it runs) |
| POST | `/api/runs/{run_id}/approval` | `{"choice": "once"\|"session"\|"always"\|"deny", "request_id"?}` | answer `approval.request` |

## Scheduled jobs (Hermes cron)
`Job`: `{"id", "name", "prompt", "schedule_display", "enabled", "state", "next_run_at", "last_run_at", "last_status", "last_error", "model", "provider", "skills": [str]}`.

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/jobs` | — | `{"jobs": [Job]}` |
| POST | `/api/jobs` | `{"name", "prompt", "schedule"}` (`schedule` = cron expr like `0 9 * * *`, or `every 2h`) | created job |
| PATCH | `/api/jobs/{id}` | any of `{"name", "prompt", "schedule"}` | job |
| DELETE | `/api/jobs/{id}` | — | 200 |
| POST | `/api/jobs/{id}/pause` · `/resume` · `/run` | — | job (run = run once now) |

## Stream events
SSE frames: `event: <name>` + `data: <json>`. Each payload also carries `session_id` and `run_id`, except the `error` and `done` this backend sends itself when Hermes cannot be reached or refuses.

| event | payload | UI |
|---|---|---|
| `run.started` | `user_message`, `runtime` (`{model, provider}`) | remember `run_id`; show model name on the turn |
| `message.started` | `message.id` | start assistant block |
| `assistant.delta` | `delta` | append (markdown re-render) |
| `assistant.commentary` | `text`, `already_streamed` | muted line (skip if `already_streamed`) |
| `tool.progress` | `tool_name` (`"_thinking"` = reasoning), `delta` | collapsible "Thinking…" |
| `tool.started` / `tool.completed` / `tool.failed` | `tool_name`, `preview`, `tool_call_id`? | tool chip |
| `approval.request` | `choices[]`, `command`?, `description`?, `request_id`? | inline approval card |
| `assistant.completed` | `content` | final text (authoritative) |
| `run.completed` / `run.failed` / `run.cancelled` | `error`?, `usage`? | end of turn |
| `run.queued` | `status` | "queued" note |
| `error` | `message` | inline error |
| `done` | — | stream end |

The run keeps going on the server when the tab closes. When a chat is opened and its last message is from the user with no answer after it, poll `/messages` every 3 s (max 10 min) and show a "still working…" indicator.

## Claude Code: runs and approvals
- `POST /api/claude/runs` `{message, model?, session_id?, mode?}` starts a run; `GET /api/claude/runs/{id}/stream` follows it from the start; `POST .../stop` stops it.
- `mode` (`ask` | `edits` | `full`) counts only for a new chat. Change an existing one with `POST /api/claude/sessions/{id}/mode` `{mode}`.
- `POST /api/claude/runs/{id}/approval` `{request_id, choice}` with `choice` = `once` | `edits` | `full` | `deny`. Send only a choice the event offered: `edits` is offered for file edits only, and is a refusal for anything else. `edits` and `full` also change the chat's mode. These differ from the Hermes choices above.

## Claude Code: messages during a run
- `POST /api/claude/runs/{id}/queue` `{message}` → 201. Answered in order after the current turn, in the same run. 409: the run is just ending, send it as a new run after `done`. 429: 20 are waiting.
- `POST /api/claude/runs/{id}/queue/{item}/cancel` → 200, or 409 if it has started.
- Stream events: `queue` `{items: [{id, text}]}` (what still waits) and `user.message` `{text}` (one of them starts now). Stop, or a failed turn, leaves the rest unsent.

## Claude Code: photos
- `POST /api/claude/photos` raw image bytes, one photo (≤ 100 MB) → 201 `{name}`. 400: not a photo the server can open.
- `GET /api/claude/photos/{name}` → small WebP preview.
- `POST /api/claude/runs` and `/queue` take `photos: [name]`, any number; `message` may then be empty. `queue` items and `user.message` carry `photos` too. History gives such messages as `Part[]` with `image_url.url` = `/api/claude/photos/{name}`.

## Agents and tasks
| Method | Path | Body | Use |
|---|---|---|---|
| GET | `/api/agents` | — | registered agents |
| PUT · DELETE | `/api/agents/{name}` | agent fields (PUT) | add or change · remove (400 while it has unfinished tasks and is removed or changes kind) |
| GET | `/api/agents/{name}/prompt` | — | text to paste into an external agent |
| GET · POST | `/api/tasks` | `{"agent", "title", "body"}` (POST) | list · assign a task |
| | | | title ≤ 200, body and retry text ≤ 30,000 characters (cut without an error); the list holds up to 100 that are not archived, unfinished ones first |
| GET | `/api/tasks/{id}` | — | task with comments, runs and files |
| POST | `/api/tasks/{id}/{retry\|stop\|archive}` | `{"text"?}` (retry) | act on a task |

## 척척 (photo → draft)
States: `queued` → `writing` → `review` → `done`, or `question`, `attention`, `stopped`. Nothing is published by the server.

| Method | Path | Body | Use |
|---|---|---|---|
| GET | `/api/works` | — | `{"flows", "jobs"}` |
| POST | `/api/works` | `{"flow", "fields", "channels", "photos": count}` | 201 `{"id"}` |
| PUT | `/api/works/{id}/photos/{n}` | JPEG bytes (≤ 6 MB) | upload one photo |
| GET | `/api/works/{id}/photos/{n}?channel=` | — | the photo as uploaded, or as edited for a channel |
| GET | `/api/works/{id}` | — | job with its draft |
| POST | `/api/works/{id}/start` · `/finish` · `/retry` · `/stop` | — | begin · take the draft · try again · stop |
| POST | `/api/works/{id}/answer` | `{"text"}` | answer a question, or say what to change in the draft |
