"""File-generation example: workspace-write into a dedicated output directory.

Usage note: running this script for real consumes Codex usage from your
ChatGPT plan.  The prompt and any files Codex reads are sent to OpenAI.

CV-optimization-style policy demonstrated here:
- originals stay outside the writable workspace (read them yourself, or let
  Codex read them via the prompt), so the only original can never be
  overwritten;
- Codex may write only below the dedicated output directory;
- generated files are returned to the caller for review -- the bridge never
  decides whether a business artifact is accepted.
"""

from __future__ import annotations

from pathlib import Path

from local_agent_bridge import AgentRunRequest, CodexCLIBackend, LocalAgentBridge


def main() -> None:
    bridge = LocalAgentBridge([CodexCLIBackend()])
    if not bridge.diagnose("codex_cli").ok:
        print("Codex CLI is not ready; run `codex login` first.")
        return

    output_dir = Path("./bridge-example-output").resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    request = AgentRunRequest(
        app_id="example-file-generation",
        prompt=(
            "Create a file named checklist.md in the current directory containing a "
            "10-point reviewer checklist for a data-analyst CV. Use plain Markdown."
        ),
        workspace=output_dir,
        sandbox="workspace-write",
        timeout_seconds=300,
    )

    result = bridge.run(request, backend_id="codex_cli")
    if result.ok:
        print("Generated files (staged for your review):")
        for path in result.artifact_files:
            print(f"  {path}")
        for item in result.evidence["artifact_files"]:
            print(f"  sha256={item['sha256'][:12]}... bytes={item['bytes']} {item['path']}")
    else:
        print(f"Failed [{result.failure_code}]: {result.error_message}")


if __name__ == "__main__":
    main()
