"""Read-only text summary example.

Usage note: running this script for real invokes the locally installed Codex
CLI and consumes Codex usage from your ChatGPT plan.  Nothing here uses an
API key.

Privacy note: the prompt below (and any file content Codex reads from the
workspace) is sent to OpenAI through the Codex CLI.  Do not point it at data
you are not willing to transmit.
"""

from __future__ import annotations

from pathlib import Path

from local_agent_bridge import AgentRunRequest, CodexCLIBackend, LocalAgentBridge


def main() -> None:
    bridge = LocalAgentBridge([CodexCLIBackend()])

    # Non-consuming health check first: installation + authentication only.
    report = bridge.diagnose("codex_cli")
    print(f"[{report.backend_label}] ok={report.ok}: {report.message}")
    if not report.ok:
        return

    workspace = Path("./bridge-example-workspace").resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "notes.txt").write_text(
        "Q3 revenue rose 4%. Costs were flat. Churn improved to 2.1%.\n",
        encoding="utf-8",
    )

    request = AgentRunRequest(
        app_id="example-text-summary",
        prompt=(
            "Read notes.txt in the current directory and reply with a one-paragraph "
            "plain-text summary. Do not create or modify any files."
        ),
        workspace=workspace,
        sandbox="read-only",
        timeout_seconds=300,
    )

    result = bridge.run(request, backend_id="codex_cli")
    if result.ok:
        print(f"Summary ({result.billing_kind}):\n{result.final_text}")
    else:
        print(f"Failed [{result.failure_code}]: {result.error_message}")


if __name__ == "__main__":
    main()
