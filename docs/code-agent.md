# The Code tab: a local coding agent driven from the phone

Status: **Stage 1 (core), Stage 3 (iOS + web) and the server half of Stage 4 (APNs) are built and tested
off-device. Not yet run end to end:** the container image has not been built, no agent has run against
the real model, and push needs its server key (setup at the bottom). Stage 2, the head-to-head test that
picks the agent, is tooling ready to run (`agent/bakeoff/bakeoff.py`).

## What it is

Chat → **Code** on the iPhone (and the desktop). Describe a change; an off-the-shelf coding agent —
**pi**, **omp** or **Qwen Code**, whichever wins the head-to-head — explores the repo in a sealed
container and writes a plan. You approve it (or reply to revise it), get a push when it has a question
or is done, review the diff and the test run on the phone, and tap **Push & open PR**.

There is **one agent**. Lunaschal is not a second one: it is the agent's client (ACP over stdio, the
role Zed plays for its agents) and its model proxy. The Chat delegate (`backend/delegate/`) is
unrelated and untouched — chat and the coding agent only share the GPU.

```
iPhone Code page ──/api/code──▶ Flask: routes + worker + ACP driver ──docker exec -i──▶ container (the agent)
                                     ▲                                                  │ http://127.0.0.1:8080
                                     └── proxy on the task's Unix socket ◀── socat ─────┘ (--network none)
                                          │ service.slot(GPU, P2, 'code_agent')
                                          ▼
                                     llama-server
```

## Why it is shaped like this

**Asynchronous because the model is slow.** ~34 tok/s generation, ~450 tok/s prefill: a real task is
tens of minutes. So a task is a row that moves between the worker and a person —
`queued → planning → awaiting_plan → (approve) → queued → running → testing → done` — and every state
a person waits on (`awaiting_plan`, `needs_input`, `done`, `error`, `interrupted`, plus `stuck` from
the proxy) is a push notification. **Each phase is its own worker run with its own agent process**: a
plan left unapproved overnight holds neither the worker nor a process. The ACP session resumes across
runs with `session/load` where the agent supports it; otherwise the next session's prompt carries the
task and the approved plan. The container stays up between phases.

**A task that stopped short can be finished rather than continued** (`worker.finish_task`, the
Finish button on the phone and the web). A build whose clone is still there is queued once more as
phase `finish`: the driver starts no agent, and does to the clone exactly what the end of a turn
does (commit what is uncommitted, bundle, import, diff, test), so it lands on `done` and can be
pushed, or on `finished` if there was nothing in it. Anything else (a question, a plan, a build
whose clone is gone) is closed straight away as `finished`, a closed state like `discarded` except
that the transcript and the last answer are what it is for. The run sets the phase back to `build`
first, so a finish that fails leaves an ordinary failed build that Continue can hand back to the
agent.

**One task at a time.** The GPU lane has two slots and chat needs one.

**The proxy, not the agent, talks to llama-server.** Every model request the agent makes goes through
`backend/ai/service.py` at background priority, so a chat message preempts it, the GPU pause stops it,
and Settings → Logs shows it (label `code_agent`). Three things happen there the agent never sees:

- _Preemption becomes a slow reply._ The upstream request is closed (freeing the server slot), re-queued
  behind the chat call, and sent again unchanged. Responses are therefore always **buffered** — a replay
  must not duplicate tokens — and a streaming agent gets SSE `: keepalive` comments meanwhile.
- _Tool calls written inside the thinking block are repaired_ (`toolfix.py`). Qwen 3.5/3.6 sometimes opens
  `<tool_call>` before closing its reasoning (llama.cpp #20837, #22684); llama-server then files the call
  as reasoning and the agent sees a turn that "finished" having done nothing. Turning thinking off
  prevents it (that is what the app's own tool loop does), but Qwen needs thinking for anything
  non-trivial, so the proxy **promotes** a complete, schema-valid call to a real `tool_calls` entry,
  **pokes** the model to re-emit a broken one (at most twice), and otherwise records **stuck**.
- _A capped think, and a floor on `max_tokens` above it_ (60k): every turn carries llama-server's
  `reasoning_budget_tokens` (48k unless the harness sent its own) with the app's wrap-up message, and
  `max_tokens` leaves at least 12k for the answer beyond it. Qwen's model card sets no thinking budget,
  only a 32k–81,920-token output length, so the cap stops a runaway rather than rationing reasoning; a
  harness that sends no budget (omp, Qwen Code) could otherwise think through the whole ceiling and
  end the turn having done nothing. The answer's floor is what the old 32k ceiling was for: at 8k,
  file writes were cut off and saved half-written
  ([doug.sh's omp tuning notes](https://doug.sh/posts/tuning-a-local-coding-agent-oh-my-pi/)).
- _Qwen's coding sampler_ (temperature 0.6, top-p 0.95, top-k 20, min-p 0, presence 0), filled in
  where the agent sent none. The `[qwen36]` preset runs Qwen's general-thinking sampler (1.0) because
  it serves every `chat_json` call in the app; without this the agent would write code at 1.0.

Every `call` event also records llama-server's `prompt_n` / `cache_n` as `prefilled` / `cached`, and
the terminal shows them ("Model: 4s · 1.2k new, 148k cached"). Qwen3.6 is a hybrid model, and
llama.cpp is known to throw its prompt cache away on hybrids (#22746, #21831). At 150k tokens that is
minutes of prefill, which otherwise just looks like a slow model. If it happens on the server, the fix
is `cache-ram` / `ctx-checkpoints` in `llama/presets.ini`.

## Lookups: the library, the repo's wiki, and the web

The container has no network, so the agent's lookups go to the host through its model socket:
`GET/POST /lunaschal/tools[/<name>]` on the proxy, called by a pi extension
(`agent/config/pi/extensions/lunaschal.js`) and an omp one (`agent/config/omp/extensions/lunaschal.js`, same
endpoint; it converts the host's JSON Schemas to omp's Zod builder and registers the tools `essential`/`read`).
Qwen Code has neither, so it has no lookups. The host runs them with the app's own toolboxes
(`backend/codeagent/lookups.py`):

| Tool                                                                          | Backed by                                                                                  | Offered when                                                                     |
| ----------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------- |
| `library_search` / `library_read`                                             | the offline library: Kiwix plus the docs packages                                          | always                                                                           |
| `web_research`                                                                | the Chat tab's research delegate, searching through **Tavily on the code agent's own key** | Settings → Research → Code agent is on (default) and a key is saved              |
| `repo_wiki_search` / `repo_wiki_read`                                         | the repo's nightly code-wiki notes plus research notes                                     | the repo has notes                                                               |
| `code_map`                                                                    | the repo's graphify graph (of the mirror, so main, not the agent's edits)                  | the repo has a graph                                                             |
| `github_issue_create`                                                         | GitHub's issues API, called by the host as the machine account                             | a `github_agent_token` is saved and the repo's remote is on GitHub               |
| `server_logs` / `inference_activity` / `app_state` / `db_schema` / `db_query` | the **running** app, read-only (`backend/codeagent/live.py`)                               | the repo is Lunaschal itself (its `schema.sql` and `codeagent/lookups.py` exist) |

Rules:

- **The endpoint is the boundary, not the extension.** The agent owns `$HOME` and can curl the
  socket. So names are checked against what the task was offered, arguments and results are clipped,
  and each task has a budget of 200 lookups and 20 web runs.
- **Library first.** The library tools and the delegate share one `ResearchTools`, so the Chat tab's
  gate holds across the whole task: the web is refused until the library has been searched (and read,
  if it found anything). An inherently current question can skip it (`current: true`).
- **The web researcher's own model turns run at P2** and yield to chat like the agent's.
- **`github_issue_create` is the one lookup that writes, and it writes outside the clone.** It exists
  so a question can end in an issue: talk the problem through in an ask task, then tell the agent to
  file it. There is no review card — the agent files it directly, which is why the guards sit on the
  host: at most **3 issues per task, counted from `agent_task_issues`** (so a resumed session or a
  restarted server cannot earn a fresh allowance), a repeat of a title this task already filed
  returns that issue instead of a duplicate, title and body are clipped, and every body ends with a
  footer naming the task. **The row is written before the request**: if GitHub's answer is lost (a
  timeout, a dropped connection, a 5xx), the issue may exist, so the row stays unconfirmed, counts
  toward the cap, and a retry first looks for the row's hidden marker in the repository's issues. It
  files again only once GitHub has listed none at least a minute later. Every `@name` gets a
  zero-width space after the `@`, code included, so text the agent picked up somewhere cannot
  notify people; code copied out of an issue can carry that invisible character. The token stays on the host; the agent supplies only the title and body.
  Each filing is a row (the clients link it beside the PR), a `proxy` lookup event (the terminal
  line), and a push. pi and omp tasks can file issues, in any mode; Qwen Code has
  no lookups, so it cannot.
- **Tavily is selected per call stack** (`web.search_override`), so the app's Brave/SearXNG quota is
  neither spent nor needed. Pages are still fetched by the host's SSRF-guarded fetcher. The search
  circuit breaker is shared with the app's provider, so a Tavily outage also pauses the app's search
  for the cooldown.
- **The live tools only read, and only when the repo is this app.** Journals use Settings → Logs's
  unit allowlist and argv builder (the agent names a key, never a unit or time) and are scrubbed of
  credential-shaped text. The database is a second `mode=ro` connection with `query_only` and an
  authorizer allowing `SELECT` only. **Tables are an allowlist** (`live.ALLOWED_TABLES`: `llm_jobs`,
  `server_oddities*`, `newspaper_*`, `knowledge_*`, `agent_*`, `merged_prs`, `mobile_sync_state`, the
  fanfic scan/limit ledgers, `job_email_scans`, plus the schema); every content table (journal, email,
  chat, food, spending, location, health, writing...), every FTS and shadow table, credentials and
  profile text are refused by default, so a new table is invisible until someone allows it. **Every
  allowed table is also a column allowlist** (`live.COLUMN_ALLOWLIST`; `settings` uses
  `SETTINGS_ALLOWLIST`): only ids, kinds, statuses, counters, timestamps and the like are readable, all
  other columns read NULL so `SELECT *` still works, and a column added later is hidden until allowed.
  Content-bearing ones (`llm_jobs.payload`/`error`, `fanfic_browser_requests.html`/`url`,
  `newspaper_issues.markup`, `agent_tasks.prompt`/`plan`/`test_output`, `agent_task_events.payload`,
  `agent_approvals.request`/`response`, `merged_prs.body`, source/meta4 URLs) are never exposed.
  `dbstat` and `sqlite_dbpage` are denied; `sqlite_master` remains readable (the schema tools need it),
  so table names are visible, which is accepted since the DDL is in the repo. `pragma_*` table functions are denied, cells are clipped
  to 160 characters, rows capped at 50, and queries are interrupted after 3 s (checked every 1000 VM
  instructions). 60 live reads per task, charged only once the arguments validate. `redact()` also
  scrubs env-style names (`LLAMA_API_KEY=`, `JWT_SECRET=`), whole `Cookie`/`Set-Cookie`/`Authorization` header values to end of line, URL userinfo, `sessionid=` and a bare `password x`. A checkout counts as this app only if its
  `schema.sql` defines `llm_jobs` and `codeagent/live.py` exists (forks still qualify; it is a
  marker, not a security boundary). There is deliberately **no live write**: a fix
  reaches the app only as a reviewed pull request. A fresh session on this repo is told what it can
  see (`driver.LUNASCHAL_NOTE`), including to keep the user's personal text out of commits and issues.
- **Slow lookups send whitespace keepalives** before their JSON: Node's `fetch` gives up on a
  response that is silent for five minutes, and a web run can take longer.

Web access here is a deliberate exception to "unattended work gets no web"
(`backend/research/CLAUDE.md`), made at the user's request.

## Isolation

The container (`backend/codeagent/container.py`) runs with `--network none`, a read-only root, a
sized `/tmp` tmpfs, `--cap-drop ALL`, `no-new-privileges`, the host user's uid, and pid/memory/CPU
limits. Exactly three mounts: the task's clone (`/work`), its `$HOME`, and the socket directory.
**Never the Docker socket.** The model is reached through the proxy's Unix socket, bind-mounted in and
bridged to `127.0.0.1:8080` by socat — the only way out of the container, and it only reaches the
proxy. The socket path is also what identifies the task: there is one proxy per task.

Everything the agent might need from the network is in the image (`agent/Dockerfile`): Python 3.13
with `requirements-agent.txt` (the app's requirements minus the desktop window and speech models — a
test keeps the two in step), the frontend's `node_modules`, and the three agents pinned to versions at
least two weeks old. A new dependency means a rebuild; the worker rebuilds when the hash of the image
inputs changes.

**The host never runs git inside the agent's clone.** The agent can write all of `/work`, including
`.git/config` and `.git/hooks`, and git executes things named there (`core.fsmonitor` on any status,
hooks on push, `diff.external` on diff). So the agent's commits leave the container as a **bundle on
`docker exec`'s stdout** — not even its path is the agent's to choose — and are fetched into a
host-owned bare repo, `out.git`, whose base objects come from the mirror through `alternates`. The
review diff and the push both come from `out.git`. The workspace itself is cloned on the host _before_
the agent exists, with `--no-hardlinks` (shared inodes would let the container corrupt the mirror) and
with `origin` removed.

The plan phase cannot leave changes behind: write permissions are refused at the ACP prompt, and
because pi has no permission system, the tree is `reset --hard` afterwards if dirty.

The **result is measured, not reported**: after the agent finishes, Lunaschal runs the repo's test
command itself (`repos.agent_test_command`, default `npm run test:all` when the repo has it) and that
exit code is what the phone and the PR show.

That run and the agent's own used to be invisible to each other, and it showed: on one task the agent
said "all 2574 tests pass" four times — it had run Vitest — while the driver's `test:all` failed five
backend batches every time, and a follow-up saying so reached an agent that had never seen that run.
So now, in both directions:

- **Every build and follow-up prompt names the command** that decides pass/fail and asks the agent to
  run it, and not to edit test scripts or config to get there (`driver.CHECK_NOTE`).
- **A follow-up starts with the most recent run's result** — passed, or failed with what failed
  (`driver.LAST_CHECK`). It is read from the last `test` event, not the task row: **every build turn
  clears the row's verdict when it starts**, since whatever the turn ends in — done, a question, a
  Stop, an error — the code is no longer what was tested, and a verdict left behind would be shown and
  fed back as current. The event survives that, so the answer to a question still carries the failure
  it was probably about. The test command is read once per turn and passed to both the prompt and the
  run, so the agent is judged by the command it was told to run.
- **The test command's stderr is merged in the shell** (`{ cmd; } 2>&1`). Captured apart and appended,
  every stderr line — a crash, npm's complaint — landed under whichever batch came last.
- **What failed is found before the output is cut** (`testreport.py`). Only the last 200 lines are
  kept, and the end of a batched backend run is its greenest part. The report puts each failing
  batch's header, its `FAILED`/`ERROR` lines and its summary first — or, for a batch with no pytest
  summary at all, that it crashed, with its last lines. Vitest's `FAIL`/`×` lines are found too, and
  anything after the batch runner's closing line (`test:all` runs Vitest next) is its own section
  rather than part of the last batch. Duplicates are dropped within a batch, not across batches, and
  a list cut at `MAX_FAILURE_LINES` says so and still ends on the runner's closing line.
- **Neither client shows a verdict while the agent works** (`testVerdict`). Instead a banner says what
  it is doing and for how long (`activity` / `CodeActivity`, shared wording on web and phone). The
  web reads the event log incrementally (`appendEvents`), as the phone always has: one request returns
  at most 500 events, oldest first, so reading it whole showed a long task's first turn as current.
  The phone's Stop asks first — it sits directly above the reply box.

The image links `node_modules/.vite-temp` and `.vite` into `/tmp`. Vite writes its bundled config
there and copes with `EACCES` but not with `EROFS`, so on the read-only root every Vitest run failed
before starting. The agent's workaround was to change `package.json`'s test script in the branch it
pushed.

## Keeping the agent off `main` (free, on a public repo)

1. **Structural**: the container has no credentials and no remote. Pushing happens on the host, from a
   tap, and `mirror.push` builds exactly one refspec, `refs/heads/agent/<ULID>`, refusing anything else
   before git runs. The token travels as `GIT_CONFIG_*` env vars, never argv or a config file.
2. **GitHub ruleset on `main`** (rulesets are free on public repos): require a pull request, block force
   pushes and deletion. You are on the bypass list.
3. **A machine account** pushes and opens the PR. It is a collaborator but _not_ on the bypass list,
   so GitHub itself refuses its pushes to `main` even if layer 1 had a bug. Your own token would bypass
   layer 2, which is why this is not your token.

## Choosing the agent

|                         | pi                                      | omp                                      | Qwen Code                 |
| ----------------------- | --------------------------------------- | ---------------------------------------- | ------------------------- |
| Version pinned          | 0.87.1 (+ `pi-acp` 0.0.34)              | 18.12.2 (Bun 1.4.3)                      | 0.25.2                    |
| Driven over             | ACP via the `pi-acp` adapter            | native ACP (`omp acp`)                   | native ACP (`qwen --acp`) |
| Prompt size             | minimal — cheapest at 450 tok/s prefill | larger: many tools, subagents            | largest (Gemini CLI fork) |
| Edits                   | retyped text                            | hash-anchored lines: fewer output tokens | retyped text              |
| Permissions             | none (the container is the sandbox)     | over ACP                                 | approval modes            |
| Reports with this model | positive (similar 3080 Ti setup)        | positive after tuning                    | none found                |

**pi and `pi-acp` are pinned as a pair.** pi-acp asks pi for RPC commands older pis lack, and pi
answers an unknown command with an error that carries no request id, so pi-acp waits on it forever. With
pi 0.73.1 (missing `get_available_thinking_levels`) every pi task died at `session/new timed out after
120s`. pi-acp 0.0.34 needs pi ≥ 0.81, which is published as `@earendil-works/pi-coding-agent` (the
`@mariozechner` name stopped at 0.73) and needs Node ≥ 22.19. `test_codeagent_container.py` holds the
Dockerfile to that; recheck the minimum in pi-acp's README whenever either is bumped.

**pi's config for this model** (`agent/config/pi/`; each line is checked against pi 0.87.1's docs and
source, and the important ones are pinned by `test_codeagent_container.py`):

- `compat.thinkingFormat: "qwen-chat-template"` sends `chat_template_kwargs.enable_thinking` and
  `preserve_thinking`. Without it pi sends OpenAI's `reasoning_effort`, which llama-server ignores,
  so the thinking level did nothing. `preserve_thinking` is what Qwen's model card recommends for
  agents. It also keeps the prompt prefix identical turn to turn, which the prompt cache needs.
- `thinkingTokenBudgetField: "reasoning_budget_tokens"` with `defaultThinkingLevel: "high"` (48k in
  `thinkingBudgets`) caps a turn's reasoning, which shares `max_tokens` (60k) with the answer. That
  field, unlike `thinking_budget_tokens`, ends a think with the wrap-up message rather than
  mid-sentence; the proxy renames the other one anyway. A llama.cpp build that predates per-request
  budgets ignores both.
- `contextWindow` is the server's whole `ctx-size` (190k). `kv-unified` lets one slot address the
  whole pool. **All three harnesses compact at 65% of it** (~123k), the app-wide `COMPACT_AT` in
  `backend/ai/llm.py` that Chat uses too, which leaves a full 60k turn free. Each spells it its own
  way: pi as `compaction.reserveTokens: 66500`, omp as `compaction.thresholdPercent: 65` in its
  `config.yml`, Qwen Code as `context.autoCompactThreshold: 0.65` — plus `contextWindowSize`, since
  Qwen Code guesses the window from the model's name and `local` names nothing. Qwen Code also needs
  its request timeout and its 15-minute stream lifetime lifted (`settings.json`, the Dockerfile),
  or it aborts a long think.
- `defaultTools` adds pi's own `grep`/`find`/`ls`: structured, truncated output is easier on a 3B-active
  model than raw shell output.
- `httpIdleTimeoutMs: 0`: the proxy's keepalives already cover a long call. A client timeout would
  only make pi retry, and the GPU would do the work twice.

`agent/entrypoint.sh` refreshes `models.json`, `settings.json` and the extension on every start
(everything else is seeded once), so a task created before an image change still gets them.

The configs in `agent/config/` follow each project's documented format, but **only the head-to-head run
proves them**. Run it on the server:

```sh
.venv/bin/python agent/bakeoff/bakeoff.py --repo lunaschal --commits 5 --harnesses pi,omp,qwen
```

It replays recent small fixes from this repo — each agent starts from the parent commit with only the
commit's tests applied and the commit message as the task — and scores whether the tests pass, wall
time, tokens, and how often the proxy had to rescue a tool call. Set the winner in
`settings.code_agent_harness`. Open questions it should also settle: whether llama-server honours a
per-request reasoning budget; whether pinning a slot (`id_slot`) beats llama-server's own
prompt-similarity slot reuse; how werkzeug behaves serving the proxy on a Unix socket under hour-long
keepalive streams.

A one-off check, also on the server: `python -m backend.codeagent.run --repo lunaschal --harness pi --approve "…"`.

## Limits

- **No iOS builds in the container** (it is Linux). The PR's CI covers it: Actions macOS runners are free
  on public repos, and `apple.yml` already builds the app.
- `kv-unified` means the agent's context comes out of the same 190k pool as chat. The agent may use
  all of it. Compaction keeps it under ~123k plus one turn, and a chat preempts the agent's request. **Not yet
  measured:** whether llama-server evicts an idle agent slot's cache when a long chat needs the room,
  and how much re-prefill the agent's next turn then pays. The `prefilled`/`cached` numbers on each
  model call are how to tell.
- The CLI (`backend.codeagent.run`) shares the GPU properly only within its own process: admission is
  in-memory, so a chat in the server process does not preempt it. The Code tab is the real path.

## One-time setup (manual)

1. **Machine account**: create a second GitHub account, invite it to the repo with write access, create
   a _classic_ PAT with `public_repo` (a fine-grained token cannot act on another user's repo), and
   store it in `settings.github_agent_token`. The same scope lets the agent file issues
   (`github_issue_create`); a private repository needs `repo` instead.
2. **Ruleset** on `main`: require a pull request, block force pushes, block deletion; bypass list = you.
3. **Docker** on the server (already there for the torrent stack). The worker builds the image on first
   use, or build it by hand: `docker build -t lunaschal-agent -f agent/Dockerfile .`
4. **Push notifications**: the App ID has Push enabled and the app is signed with
   `aps-environment: production`. What remains is the server's side: create an APNs auth key (team
   4AG98Q33RQ) and set `APNS_KEY_PATH` and `APNS_KEY_ID` in the server's environment (`APNS_TEAM_ID` defaults to
   `4AG98Q33RQ`, `APNS_TOPIC` to `com.lunaschal.mobile`). Until then the phone registers its token, the
   server sends nothing, and the Code tab works without push.

## Files

- Backend: `backend/codeagent/` (`mirror`, `container`, `proxy`, `toolfix`, `lookups`, `acp`, `driver`,
  `tasks`, `worker`, `github`, `run`), `backend/push/` (`apns`, `notify`), `backend/routes/code_agent.py`,
  `backend/routes/push.py`. Tables: `agent_tasks`, `agent_task_events`, `agent_approvals`,
  `push_devices`.
- Image: `agent/Dockerfile`, `agent/entrypoint.sh`, `agent/config/` (including the pi lookup extension,
  tested by `agent/tests/`), `requirements-agent.txt`.
- iOS: `LunaschalCore/CodeAgent.swift` (models, labels, the unified-diff parser, polling, push payload),
  `CodeAgentAPI.swift`; `App/CodeModel.swift`, `CodeViews.swift`, `CodeFixture.swift` (`-codeFixture`).
- Web: `src/components/Chat/CodeTasks.tsx`, `src/lib/codeTasks.ts`.
