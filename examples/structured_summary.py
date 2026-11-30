"""Structured-output example: reviewable JSON instead of prose.

Usage note: running this script for real consumes Codex usage from your
ChatGPT plan.  Prompt and workspace file content are sent to OpenAI through
the Codex CLI.
"""

from __future__ import annotations

import json
from pathlib import Path

from local_agent_bridge import AgentRunRequest, CodexCLIBackend, LocalAgentBridge

# Strict schema: every property required, no additional properties.  The Codex
# CLI enforces this shape on the final message.
CATEGORIZATION_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "categories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "description": {"type": "string"},
                    "category": {"type": "string"},
                    "confidence": {"type": "number"},
                },
                "required": ["description", "category", "confidence"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["summary", "categories"],
    "additionalProperties": False,
}


def main() -> None:
    bridge = LocalAgentBridge([CodexCLIBackend()])
    if not bridge.diagnose("codex_cli").ok:
        print("Codex CLI is not ready; run `codex login` first.")
        return

    workspace = Path("./bridge-example-workspace").resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    # Ledger-style policy: hand the agent an explicitly exported, redacted
    # extract -- never a live database.
    (workspace / "transactions.csv").write_text(
        "date,description,amount\n"
        "2026-08-01,COFFEE HOUSE 42,-4.50\n"
        "2026-08-02,MONTHLY RENT,-1500.00\n"
        "2026-08-03,PAYCHECK,3200.00\n",
        encoding="utf-8",
    )

    request = AgentRunRequest(
        app_id="example-structured-summary",
        prompt=(
            "Read transactions.csv in the current directory and categorize each row "
            "(e.g. dining, housing, income). Reply only with JSON matching the "
            "supplied output schema. Do not create or modify any files."
        ),
        workspace=workspace,
        sandbox="read-only",
        output_schema=CATEGORIZATION_SCHEMA,
        timeout_seconds=300,
    )

    result = bridge.run(request, backend_id="codex_cli")
    if result.ok:
        # structured_output is parsed JSON, ready for the caller to review and
        # apply. The bridge never writes to the caller's own data stores.
        print(json.dumps(result.structured_output, indent=2))
    else:
        print(f"Failed [{result.failure_code}]: {result.error_message}")


if __name__ == "__main__":
    main()
