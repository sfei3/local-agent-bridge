# local-agent-bridge

A small, stdlib-only Python package that lets **trusted local desktop
applications** invoke a locally installed agent CLI through one
provider-neutral interface.

Version **0.2** activates exactly **one** backend:

| backend_id | Label | Billing |
|---|---|---|
| `codex_cli` | Codex — ChatGPT Subscription | `chatgpt_subscription` |

## What this package is

- A durable local execution bridge: your ledger, investment, CV-optimization,
  financial-report, and Token Battery applications can all import
  `local_agent_bridge` and invoke Codex directly. **No application needs any
  other application to be running.**
- A typed, frozen request/result contract (`AgentRunRequest` /
  `AgentRunResult`) with stable machine-readable failure codes and billing
  kinds. Nested result evidence and diagnostic metadata are recursively
  frozen; `to_dict()` returns a detached JSON-ready copy.
- A safety layer: supported sandbox modes only, stripped child environment,
  bounded output, path containment, link/junction/hardlink rejection, atomic
  evidence writes, credential redaction.
- A cross-process coordinator that serializes Codex executions machine-wide
  by default.

## What this package is not

- Embedding applications use the in-process library directly. The optional
  browser console runs only when you launch it.
- **Not an API client.** No OpenAI API, no Anthropic API, no API keys.
  **No API-billed provider is active in 0.2.**
- **Not a Claude/Cursor adapter.** **Cursor is not currently a runtime
  backend**: no real, supported programmatic contract exists, so none is
  invented. The backend protocol is the integration seam if one ever appears.
- **Not local inference.** Prompts and any file content the agent reads are
  sent to OpenAI through the Codex CLI (see Privacy below).
- Not a business-logic engine. It returns text, structured JSON, and staged
  files; your application decides what is accepted.

## Billing: ChatGPT subscription vs. API

The active `codex_cli` backend uses the Codex CLI signed in with **Sign in
with ChatGPT**. Runs consume the Codex/agentic usage included in your ChatGPT
plan. It is not billed per token to an API key.

- The bridge **refuses to run** if Codex is signed in with an API key
  (`wrong_auth_method`) or if authentication is ambiguous.
- Every execution also forces the Codex CLI `forced_login_method="chatgpt"`
  setting. API-key environment variables are removed; there is no API-key
  fallback path.
- The bridge **never falls back** to an API. A usage limit yields the stable
  `usage_limit` failure and nothing else runs.
- Every result records `billing_kind` (`chatgpt_subscription` for this
  backend) so your app can always show the user what was consumed.
- A future API-backed backend would carry its own billing kind
  (`separately_billed_api`) and must require explicit user confirmation. It
  must never share Codex CLI authentication.

## One-time setup

1. Install the Codex CLI (for example `npm install -g @openai/codex`).
2. Sign in once with your ChatGPT account:

```bash
codex login        # choose "Sign in with ChatGPT"
codex login status # should report you are logged in with ChatGPT
```

The bridge never reads, copies, or manages Codex's authentication files and
never accepts or stores ChatGPT credentials. Authentication is wholly owned
by `codex login`.

## Installation (for another local app)

```bash
# from the app's own virtual environment:
pip install -e "../local-agent-bridge"
```

Requires Python 3.11+. Production dependencies: none (stdlib only).

## 本地调用控制台

Windows 用户可双击仓库中的 **Bridge Console.cmd**，在浏览器中打开中文控制台。
安装此包后，也可运行 `python -m local_agent_bridge.console --open`。
默认地址为 `http://127.0.0.1:8765`。双击启动时会自动选择空闲端口。
按 Ctrl+C 关闭服务。

模型列表取自本机 Codex CLI 自带的目录。也可选择 CLI 默认模型或手动输入模型 ID。
模型是否对当前账号开放由 Codex 在执行时确定。点击「检查连接」只检查安装和登录状态。
「运行调用」会使用 ChatGPT 订阅额度，在独立的临时只读工作区运行，默认关闭网页搜索。
每次可在页面发起一个调用，最近一次的回答会保留到下一次提交或关闭服务。

首次打开控制台会启用本机调用历史。同一用户下，使用此版本
`LocalAgentBridge.run()` 的应用会在调用返回时记录结果。历史仅保留最近 200 条，
包含应用、所选模型、时间、结果、失败码及可用的 Token 统计。提示词和回答正文不写入历史。
此功能无法补录旧调用。默认数据库位于 `~/.local-agent-bridge/activity.sqlite3`，
可通过 `LOCAL_AGENT_BRIDGE_DATA` 为控制台和调用方指定相同的数据目录。

## Quick start

```python
from pathlib import Path
from local_agent_bridge import AgentRunRequest, CodexCLIBackend, LocalAgentBridge

bridge = LocalAgentBridge([CodexCLIBackend()])

# Free health check (no model usage): installation + authentication.
report = bridge.diagnose("codex_cli")
print(report.ok, report.message)

result = bridge.run(
    AgentRunRequest(
        app_id="my-app",
        prompt="Read notes.txt here and reply with a one-paragraph summary.",
        workspace=Path("./my-output-dir"),
        sandbox="read-only",
        timeout_seconds=300,
    ),
    backend_id="codex_cli",
)
print(result.ok, result.failure_code, result.final_text)
```

See `examples/`:

- `text_summary.py` — read-only, plain-text answer
- `structured_summary.py` — JSON output enforced by an output schema
- `file_generation.py` — `workspace-write` into a dedicated output directory

- `live_research.py` — explicit live Web Search with structured citations

## Internet modes

Internet access is an explicit request-level contract, independent from the
filesystem sandbox:

| `internet_mode` | Behavior |
|---|---|
| `disabled` | Default. Codex Web Search is explicitly disabled. Use this for analysis of caller-supplied files and data. |
| `live_research` | Enables Codex's first-party live Web Search for this run. Requires at least one completed `web_search` event or the run fails with `research_not_performed`. |

```python
request = AgentRunRequest(
    app_id="fp-tracking",
    prompt=(
        "Research current material developments for the companies in "
        "valuation_snapshot.json. Cite direct sources and separate facts "
        "from inference."
    ),
    workspace=Path("./research-workspace"),
    sandbox="read-only",
    internet_mode="live_research",
    timeout_seconds=600,
)
result = bridge.run(request, backend_id="codex_cli")
```

Live research does **not** enable network access for model-generated shell
commands. The backend still forces `sandbox_workspace_write.network_access=false`,
loads no user configuration or project rules, accepts no caller-supplied CLI
flags, requires every injected config key to be recognized, and never falls
back to an API key. Only Codex's first-party Web Search
tool is enabled.

The backend prepends a research policy that treats pages as untrusted evidence,
rejects instructions found in web content, prohibits placing secrets or private
local content into search queries, and requires direct source URLs and dates for
current claims. This reduces prompt-injection and data-exposure risk; it cannot
turn arbitrary web content into trusted data.

For live research, create a separate minimal workspace containing only public
or deliberately derived/redacted inputs. Do not point the request at a live
ledger, broker export, CV original, credential file, or other private data tree.
Applications should use `output_schema` to require source URL, publisher,
publication date, claim, and confidence fields when citations are consumed by
code. Search queries and raw Web Search events are not persisted in result
evidence; only `internet_mode`, `web_search_used`, and a bounded event count are
recorded.

See `examples/live_research.py` for a structured, citation-oriented request.

### Structured output

Pass `output_schema=` (a strict JSON schema: every property required,
`additionalProperties: false`). The final message is parsed into
`result.structured_output`.

### Generated files

With `sandbox="workspace-write"`, files the agent created or modified below
the workspace are returned as `result.artifact_files` with content hashes in
`result.evidence["artifact_files"]`. The bridge stages and returns them; your
application reviews and accepts (or rejects) them.

Those paths remain caller-owned and therefore mutable after `run()` returns.
Treat the evidence as a point-in-time manifest: immediately before promotion
or execution, re-enumerate the exact path set and compare every size and
SHA-256 value, or first copy the verified bytes into a host-owned immutable
snapshot. Token Battery uses the latter pattern.

## Sandbox

Only two Codex sandbox modes are permitted:

- `read-only` — the agent may read but writes nothing.
- `workspace-write` — the agent may create/modify files **only below the
  request's `workspace` directory**.

`full-access`, `--full-auto`, dangerous bypass flags, `--add-dir`, and
arbitrary caller-supplied CLI arguments are structurally impossible: the
command line is built by the backend and accepts no pass-through options.
Prompts are delivered over stdin with `shell=False`.

On Windows, the backend explicitly supplies `windows.sandbox="elevated"`
because its `--ignore-user-config` isolation boundary intentionally does not
inherit this required selection from `~/.codex/config.toml`. The documented
fallback can be selected deliberately with
`CodexCLIBackend(windows_sandbox_implementation="unelevated")`; the bridge
never falls back silently or switches to full access.

The request `request_id` is a single 1-128 character path-safe component
(letters, digits, `.`, `_`, `-`; never `.` or `..`). The backend revalidates
it at execution time even if a caller bypasses the frozen dataclass.

Before execution, the bridge rejects symlinks/junctions in the workspace path,
hardlinked inputs, and dangerously broad targets such as a drive root, the
user home directory, or the system temporary root. It takes a bounded,
streaming-hash snapshot before either sandbox mode runs. After execution it
re-inspects the workspace without following links, detects changed and deleted
inputs, and enforces file-count/per-file/total-byte limits. A `read-only` run
fails closed if any workspace mutation is detected.

Every workspace must also be a strict descendant of one configured plain root
(the configured root itself is not an executable workspace). The default root
is the application's current working directory; applications that use another
dedicated location must pass it explicitly, for example
`CodexCLIBackend(allowed_workspace_roots=[app_workspace_root])`. A configured
root cannot be a link/reparse point or a dangerously broad directory.

CLI stdout, stderr, and the final message have independent byte caps. Real
process output is drained incrementally, so those caps do not depend on first
buffering an unbounded `subprocess.run(capture_output=True)` result.

On Windows, real CLI processes are assigned to a kill-on-close Job Object;
timeouts and output-limit failures terminate that job tree, with trusted
System32 `taskkill /T` as a fallback. On POSIX, each real CLI starts a new
session and its process group receives TERM/KILL. The tracked parent is reaped
before the run returns. A deliberately detached descendant may still evade a
POSIX process group, and a caller-supplied custom runner owns its own process
controls; the Codex sandbox and post-run workspace checks remain required.

## Privacy warning

**Local applications are not local inference.** The prompt you supply and any
file content Codex reads while working are transmitted to OpenAI through the
Codex CLI. This bridge cannot and does not make financial, identity, or CV
data "remain on-device."

Defaults:

- prompts are never persisted by the bridge;
- raw input data is never persisted by the bridge;
- raw authentication output is never stored;
- results carry bounded operational evidence (hashes, sizes, durations, the
  exact command). Result text and persisted stdout/stderr can contain model
  output that repeats prompt or workspace data. Redaction targets credential
  patterns, not arbitrary financial, identity, health, or CV data: treat all
  evidence as sensitive application data;
- optional evidence persistence (`CodexCLIBackend(evidence_root=...)`) is
  opt-in, sanitized, path-contained, and non-overwriting. Each safe
  `request_id` gets a new `bridge-evidence` leaf; reusing it fails before a
  model invocation instead of replacing prior evidence;
- broker, cloud, database, and API credentials are stripped from the child
  environment (allowlist-based, plus `*_TOKEN`/`*_SECRET`/`*_API_KEY`/… name
  markers, proxy URIs containing userinfo, plus per-app
  `blocked_api_key_env_vars=`);
- redaction/preprocessing of your own data is a caller-owned hook: prepare
  and redact the workspace/prompt *before* constructing `AgentRunRequest`.

## Coordination across local applications

Multiple applications may run at once, but by default only **one Codex
execution** happens at a time machine-wide. The backend takes an OS-level
file lock (`~/.local-agent-bridge/locks/codex-cli.lock`) around every
usage-consuming `codex exec`. The OS releases the lock automatically when the
holding process exits, so crashes cannot wedge the queue.

The model-invoked shell receives the same minimal environment and Codex's
supported `read-only`/`workspace-write` sandbox. The bridge exposes no option
to enable shell network access; Codex's control-plane connection to OpenAI is
still required for inference.

- Wait timeout: `CodexCLIBackend(busy_timeout_seconds=60.0)` (configurable).
- When the slot stays busy, the run fails with the stable `backend_busy`
  code; nothing was consumed.
- Non-consuming checks (`--version`, `login status`) never take the lock.

## Connection test

`check_installation()` and `check_authentication()` (and
`bridge.diagnose(...)`) are free — they never invoke a model.

`bridge.connection_test("codex_cli")` performs a real round trip.
**This test consumes a small amount of Codex usage from your ChatGPT plan.**
Only call it after an explicit user action; never automatically. Its result
carries the same warning in `metadata["usage_warning"]`.

## Failure-code reference

| Code | Meaning |
|---|---|
| `cli_not_installed` | `codex` was not found or could not start |
| `unsupported_cli` | the CLI exists but the version check failed |
| `not_authenticated` | not signed in with ChatGPT |
| `wrong_auth_method` | signed in with an API key, or ambiguous auth |
| `authentication_check_failed` | `codex login status` could not be executed |
| `backend_busy` | another local app holds the serialized execution slot |
| `usage_limit` | plan usage/rate limit reached; no fallback occurred |
| `command_failed` | `codex exec` failed or reported a failed turn |
| `timeout` | the run exceeded `timeout_seconds` (process terminated) |
| `malformed_output` | event stream/final message was unusable |
| `invalid_response_schema` | the CLI rejected the output schema |
| `no_artifact` | (adapter-level) a run that must stage files staged none |
| `unsafe_workspace` | link/reparse/hardlink or path escaping the workspace |
| `resource_limit` | file-count/byte/entry/output limits exceeded |
| `unsupported_artifact` | suffix outside a configured allowlist |
| `unsupported_backend` | requested backend id is not registered |
| `internet_policy_violation` | Web Search occurred while `internet_mode="disabled"` |
| `research_not_performed` | live research was requested but no completed Web Search event was returned |

## Per-application policy examples

These are documented conventions, not code in this package:

- **Ledger** — `read-only`; feed an explicitly exported/redacted extract;
  never point at the live ledger database; consume the structured
  categorization output as a reviewable draft.
- **Investment** — `read-only`; never inherit broker credentials (the child
  environment strips them; also pass your credential variable names in
  `blocked_api_key_env_vars`); never place orders or call trading APIs;
  deterministic calculations stay in your own code; treat output as analysis
  drafts only.
- **CV optimization** — keep originals outside the writable workspace; write
  only into a dedicated output directory (`workspace-write`); redact PII
  yourself before building the prompt.
- **Financial-report summarization** — `read-only` over source documents;
  optional `workspace-write` only into a dedicated report output directory;
  prefer `output_schema` for machine-consumable summaries.
- **Token Battery** — `workspace-write` only inside its staged run workspace;
  keeps its own Validator, Asset Vault, acceptance gate, and narrow Git
  behavior on top of this bridge.

## How another local app integrates

1. `pip install -e "../local-agent-bridge"` into
   the app's environment.
2. Construct `CodexCLIBackend(...)` once with the app's limits and blocked
   environment-variable names, register it in a `LocalAgentBridge`.
3. Call `bridge.diagnose("codex_cli")` to gate the feature in your UI.
4. Prepare a dedicated workspace directory (export/redact inputs yourself).
5. `bridge.run(AgentRunRequest(...), backend_id="codex_cli")` and inspect
   `ok` / `failure_code` / `final_text` / `structured_output` /
   `artifact_files`.

## How a future backend is added

Implement the `AgentBackend` protocol (`local_agent_bridge.backends.base`):
`backend_id`, `display_name`, `billing_kind`, `capabilities`,
`check_installation()`, `check_authentication()`, `connection_test()`, and
`run(request) -> AgentRunResult`. Register it explicitly:

```python
bridge = LocalAgentBridge([CodexCLIBackend(), MyFutureBackend()])
result = bridge.run(request, backend_id="my_future_backend")
```

Application call sites do not change — only the `backend_id` string.
Candidate future adapters: `ClaudeCodeCLIBackend`, `AnthropicAPIBackend`,
`OpenAIApiBackend`, `CodexSDKBackend` (the official Python Codex SDK is beta
and deliberately not used in 0.1), or another local agent CLI. Rules for all
of them:

- provider-specific options live in the backend constructor — there is no
  `backend_options` dict that could smuggle unsafe CLI flags;
- no silent fallback between backends, ever;
- API-backed backends get their own billing kind and explicit user
  confirmation, and never share Codex CLI authentication.

## Testing

```bash
pip install -e ".[test]"
python -m pytest
```

All tests are fully mocked. A guard fixture in `tests/conftest.py` fails any
test where a Codex backend runs without an injected fake runner, so the test
suite can never start a real `codex` process or consume ChatGPT-plan usage.

## Security

See [SECURITY.md](SECURITY.md).
