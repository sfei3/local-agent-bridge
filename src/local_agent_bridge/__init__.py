"""local_agent_bridge: durable local agent execution bridge.

A provider-neutral, stdlib-only bridge that lets trusted local desktop
applications invoke a locally installed agent CLI.  Version 0.1 activates
exactly one backend: the Codex CLI authenticated with Sign in with ChatGPT
(``codex_cli``).  No API-billed provider is active, and Cursor is not a
runtime backend.

Prompts and referenced file content are sent to the provider (OpenAI) through
the Codex CLI; this package does not make data remain on-device.
"""

from .backends.base import AgentBackend
from .backends.codex_cli import (
    CONNECTION_TEST_USAGE_WARNING,
    CodexArtifactError,
    CodexCLIBackend,
    CodexOutputError,
)
from .bridge import LocalAgentBridge
from .contracts import (
    BILLING_CHATGPT_SUBSCRIPTION,
    BILLING_EXTERNAL_SUBSCRIPTION,
    BILLING_KINDS,
    BILLING_OFFLINE,
    BILLING_SEPARATELY_BILLED_API,
    BILLING_UNKNOWN,
    FAILURE_CODES,
    INTERNET_MODES,
    SANDBOX_MODES,
    AgentRunRequest,
    AgentRunResult,
    BackendCapabilities,
    BackendDiagnostic,
    DiagnosticsReport,
    InternetMode,
    SandboxMode,
)
from .coordination import CrossProcessLock, default_codex_lock_path
from .errors import (
    BackendBusyError,
    LocalAgentBridgeError,
    PathSafetyError,
    RequestValidationError,
    ResourceLimitError,
    UnsupportedBackendError,
)
from .registry import BackendRegistry

__version__ = "0.2.0"

__all__ = [
    "AgentBackend",
    "AgentRunRequest",
    "AgentRunResult",
    "BILLING_CHATGPT_SUBSCRIPTION",
    "BILLING_EXTERNAL_SUBSCRIPTION",
    "BILLING_KINDS",
    "BILLING_OFFLINE",
    "BILLING_SEPARATELY_BILLED_API",
    "BILLING_UNKNOWN",
    "BackendBusyError",
    "BackendCapabilities",
    "BackendDiagnostic",
    "BackendRegistry",
    "CONNECTION_TEST_USAGE_WARNING",
    "CodexArtifactError",
    "CodexCLIBackend",
    "CodexOutputError",
    "CrossProcessLock",
    "DiagnosticsReport",
    "FAILURE_CODES",
    "INTERNET_MODES",
    "InternetMode",
    "LocalAgentBridge",
    "LocalAgentBridgeError",
    "PathSafetyError",
    "RequestValidationError",
    "ResourceLimitError",
    "SANDBOX_MODES",
    "SandboxMode",
    "UnsupportedBackendError",
    "default_codex_lock_path",
    "__version__",
]
