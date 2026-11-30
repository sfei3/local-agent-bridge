"""Explicit live research with structured, reviewable source records."""

from pathlib import Path

from local_agent_bridge import AgentRunRequest, CodexCLIBackend, LocalAgentBridge


RESEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim": {"type": "string"},
                    "assessment": {"type": "string"},
                    "source_url": {"type": "string"},
                    "publisher": {"type": "string"},
                    "published_at": {"type": "string"},
                },
                "required": [
                    "claim",
                    "assessment",
                    "source_url",
                    "publisher",
                    "published_at",
                ],
                "additionalProperties": False,
            },
        },
        "limitations": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["summary", "findings", "limitations"],
    "additionalProperties": False,
}


workspace_root = Path("./agent-workspaces").resolve()
workspace = workspace_root / "public-company-research"
workspace.mkdir(parents=True, exist_ok=True)

# Put only public or deliberately derived/redacted inputs in this workspace.
backend = CodexCLIBackend(allowed_workspace_roots=(workspace_root,))
bridge = LocalAgentBridge([backend])

result = bridge.run(
    AgentRunRequest(
        app_id="fp-tracking",
        prompt=(
            "Read valuation_snapshot.json. Research current material news, "
            "regulatory developments, litigation, operational changes, and "
            "market sentiment for the listed companies. Prefer primary "
            "sources. Return only evidence relevant to the supplied valuation "
            "thesis, distinguish facts from inference, and state uncertainty."
        ),
        workspace=workspace,
        sandbox="read-only",
        internet_mode="live_research",
        output_schema=RESEARCH_SCHEMA,
        timeout_seconds=600,
    ),
    backend_id="codex_cli",
)

if not result.ok:
    raise SystemExit(f"research failed: {result.failure_code}: {result.error_message}")

print(result.structured_output)
print("web searches observed:", result.evidence["web_search_event_count"])
