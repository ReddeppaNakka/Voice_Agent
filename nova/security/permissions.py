"""Permission policy: decides whether a tool call may run and whether it needs confirmation."""
from __future__ import annotations

from dataclasses import dataclass

from nova.app.config import SecurityConfig
from nova.security.risk_levels import RiskLevel


@dataclass(frozen=True)
class PermissionDecision:
    allowed: bool
    needs_confirmation: bool
    reason: str = ""

    @property
    def denied(self) -> bool:
        return not self.allowed


class PermissionManager:
    def __init__(self, config: SecurityConfig, online_enabled: bool = False) -> None:
        self._cfg = config
        self._online_enabled = online_enabled
        self._confirm_from = RiskLevel.parse(config.confirm_from_risk)
        self._session_grants: set[str] = set()

    @property
    def online_enabled(self) -> bool:
        return self._online_enabled

    def set_online(self, enabled: bool) -> None:
        self._online_enabled = enabled

    def grant_for_session(self, tool_name: str) -> None:
        """Remember a user's 'always allow this session' answer."""
        self._session_grants.add(tool_name)

    def check(self, tool_name: str, risk: RiskLevel, requires_online: bool = False, effective_risk: RiskLevel | None = None) -> PermissionDecision:
        if tool_name in self._cfg.disabled_tools:
            return PermissionDecision(False, False, f"Tool '{tool_name}' is disabled in configuration.")
        if requires_online and not self._online_enabled:
            return PermissionDecision(False, False, "Online tools are disabled. Enable them in settings to use this.")
        level = effective_risk if effective_risk is not None else risk
        if level == RiskLevel.CRITICAL:
            # CRITICAL always requires confirmation, regardless of session grants.
            return PermissionDecision(True, True, "Critical operation — explicit confirmation required.")
        if tool_name in self._session_grants:
            return PermissionDecision(True, False, "Granted for this session.")
        if level >= self._confirm_from:
            return PermissionDecision(True, True, f"{level.name} risk — confirmation required.")
        return PermissionDecision(True, False, "")
