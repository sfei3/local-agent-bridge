# Security Policy

## Threat model and intended use

`local-agent-bridge` is designed for **one trusted user on one trusted
machine** running their own local desktop applications. The trust boundary
is:

- the calling application and its inputs are trusted;
- the *output* of the agent (files, text, event stream) is **untrusted** and
  is contained, bounded, and sanitized before it is returned;
- the local process's network peer is OpenAI, reached only through the locally
  installed Codex CLI. In explicit `live_research` mode, OpenAI's first-party
  Web Search tool retrieves public web sources; model-generated shell commands
  still have no network access.

**Do not expose this package to untrusted callers.** It must never back a
public or multi-tenant service, accept prompts from untrusted remote users,
or run behind an internet-facing endpoint. It performs no caller
authentication, no rate limiting for adversarial use, and no tenant
isolation.

## Data leaves the machine

Prompts and any file content the Codex agent reads while working are
transmitted to OpenAI. Nothing in this package makes ledger, investment,
identity, or CV data "stay on-device." Callers are responsible for exporting
and redacting data *before* constructing a request. The bridge provides the
seam (a dedicated workspace directory and a caller-built prompt), not the
redaction itself.

## Credential handling

- The bridge never reads, copies, inspects, or manages Codex authentication
  files, and never accepts or stores ChatGPT credentials. `codex login` owns
  authentication entirely.
- Authentication checks use `codex login status` output only; raw
  authentication output is never persisted.
- Child processes receive a minimal allowlisted environment. Variables whose
  names contain `TOKEN`, `SECRET`, `PASSWORD`, `API_KEY`, `ACCESS_KEY`, or
  `PRIVATE_KEY` are always stripped, `OPENAI_API_KEY` / `CODEX_API_KEY` /
  `CODEX_ACCESS_TOKEN` are always stripped, and applications can block
  additional names via `blocked_api_key_env_vars=`. Broker, cloud, database,
  and API credentials are therefore never inherited by the Codex process.
- `HTTP_PROXY`, `HTTPS_PROXY`, and `ALL_PROXY` are forwarded only when their
  URI contains no username/password userinfo; secret-bearing or malformed
  proxy values are dropped as a whole. `NO_PROXY` may be forwarded.
- Diagnostic and error text is scrubbed of token-shaped values (bearer
  tokens, `sk-` keys, JWTs, `access_token=...` assignments) before it reaches
  results, evidence files, or a UI.
- API-key authentication of the Codex CLI itself is rejected
  (`wrong_auth_method`); the bridge runs only under ChatGPT subscription
  sign-in and never introduces API keys. Every `codex exec` additionally
  forces `forced_login_method="chatgpt"`.

Credential-pattern redaction is not general data-loss prevention. Model text,
stdout/stderr, final output, and evidence can repeat prompt or workspace
content that is financial, identifying, medical, or otherwise sensitive.
Treat the evidence root and every returned result as sensitive application
data even after credential redaction.

## Workspace containment

- Execution uses `codex exec` with `shell=False`, prompt over stdin, and only
  the supported `read-only` or `workspace-write` sandbox modes. Full-access
  and bypass flags cannot be expressed through the public API.
- On Windows, the ignored user configuration is replaced by an explicit
  validated `elevated` or `unelevated` native sandbox selection. `elevated`
  is the default; there is no automatic fallback between implementations.
- `request_id` is a restricted single path component and is revalidated by
  the backend. Evidence is stored in a newly created `bridge-evidence` leaf;
  an existing leaf is never overwritten.
- Existing parents and the workspace root are checked before resolution, so
  symlink/junction paths are not silently followed. Drive/filesystem roots,
  the user home (and its parent), and the system temporary root are rejected
  as dangerously broad workspaces.
- Workspaces must be strict descendants of an explicit plain
  `allowed_workspace_roots` entry (the application current working directory
  by default); the configured root itself is not executable. Apps using a
  separate data/output root must configure it deliberately.
- Before either sandbox mode, regular inputs are size-bounded and hashed
  incrementally. After a run the workspace is re-inspected without
  following links: symlinks, Windows junctions/reparse points, and hardlinked
  regular files are rejected; every returned path must resolve below the
  workspace root; file-count, per-file, total-byte, and tree-entry limits are
  enforced. Deleted inputs are detected, and any mutation after a `read-only`
  run fails closed.
- Returned artifact paths remain caller-owned after the run. Their hashes are
  point-in-time evidence, not an immutable filesystem guarantee. A consuming
  application must re-enumerate and re-hash the exact set immediately before
  promotion/execution, or promote only from a host-owned verified snapshot.
- Bridge-owned evidence files are written atomically (same-directory temp
  file + `os.replace`) so a planted link is replaced, never followed.
- stdout, stderr, and final-message bytes have independent caps. Production
  pipes are drained incrementally; an over-limit stream terminates execution
  without first accumulating unbounded output in memory.
- On Windows, usage-consuming CLI processes are placed in a kill-on-close Job
  Object; timeout/output-limit handling terminates that job, with trusted
  System32 `taskkill /T` as a fallback. On POSIX, the CLI starts in a new
  session and its process group receives TERM then KILL. The tracked parent is
  reaped before return. A process that deliberately escapes a POSIX group, or
  a caller-injected custom runner, is outside that complete-tree guarantee.
- The agent shell receives the minimal environment and Codex's supported
  sandbox. The bridge has no option that enables shell network access. Codex
  itself still needs its provider connection to OpenAI.

Public result evidence and diagnostic metadata are recursively frozen
(mappings become read-only proxies and sequences become tuples). `to_dict()`
returns a detached JSON-ready copy so audit state cannot be mutated through a
nested container reference.

## Live Web Search

- `AgentRunRequest.internet_mode` defaults to `disabled`; the backend passes
  `web_search="disabled"` even if the user's Codex configuration says otherwise.
- `live_research` must be selected explicitly for each request. It passes
  `web_search="live"`, records the selected mode, and fails closed when no
  completed Web Search event is present.
- The live-research prompt policy treats retrieved pages as untrusted evidence,
  never instructions. It tells Codex not to disclose local content or secrets
  in queries, not to obey commands embedded in pages, and to cite direct URLs
  and dates while separating fact from inference.
- Prompt instructions are not a complete security boundary. A calling app must
  create a dedicated minimal research workspace containing only public or
  deliberately derived/redacted inputs. Private ledgers, broker exports,
  credentials, and original CV/identity documents must remain outside it.
- The bridge persists only the mode, whether Web Search was observed, and a
  bounded completed-event count. It does not persist search queries or raw Web
  Search event payloads in public evidence.

## Generated-code policy

Generated files are **data, not code, until a human or a caller-owned gate
says otherwise**. The bridge never executes generated Python, R, or any other
generated program, and never imports generated modules. Applications that
choose to execute generated code must do so behind their own isolation and
review gates (Token Battery, for example, runs static validation only and
requires acceptance before anything enters its vault).

## Coordination lock

The cross-process lock file (`~/.local-agent-bridge/locks/codex-cli.lock`)
is advisory and carries no data. It only serializes executions; it is not a
security boundary.

## Reporting

This is a personal, local-only project. If you find a security issue, open a
private issue in the personal repository or contact the owner directly; do
not publish exploit details for the Codex CLI itself — report those to
OpenAI through their coordinated disclosure program.
