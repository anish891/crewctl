import os
import yaml
import fnmatch
from typing import Any
from utils.logger import get_logger

logger = get_logger("security.rbac")

def normalize_role(role: Any) -> str:
    return str(role or "unknown").strip().lower().replace(" ", "_")

def check_permission(agent_name: str, tool_name: str, config_dir: str = ".") -> bool:
    """
    Checks rbac.yaml in config_dir. Returns True if the role may call the tool.
    Everything else raises PermissionError: a missing, broken or empty policy
    denies access. Role names are compared ignoring case, with spaces as underscores.
    Supports wildcards like 'jira.*', 'outlook.send_email', or '*'.
    """
    role = normalize_role(agent_name)
    path = os.path.join(config_dir, "rbac.yaml")

    def deny(reason: str) -> None:
        logger.warning(reason)
        _log_to_audit_log(role, tool_name, permitted=False, reason=reason)
        raise PermissionError(f"RBAC Denied: {reason}")

    if not os.path.exists(path):
        deny(f"Policy file not found: {path}")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        roles = {normalize_role(k): v for k, v in ((data or {}).get("roles") or {}).items()}
        rules = roles.get(role)
        patterns = (rules or {}).get("allowed_tools") or []
        if not isinstance(patterns, list):
            raise ValueError("allowed_tools must be a list")
    except Exception as e:
        deny(f"Invalid policy file {path}: {e}")

    if role not in roles:
        deny(f"Agent '{role}' has no role configuration defined in rbac.yaml")

    for pattern in patterns:
        if fnmatch.fnmatchcase(tool_name, str(pattern)):
            _log_to_audit_log(role, tool_name, permitted=True, reason=f"Allowed by pattern '{pattern}'")
            return True

    deny(f"Agent '{role}' is not authorized to call tool '{tool_name}' under current RBAC policy")

def _log_to_audit_log(agent_name: str, tool_name: str, permitted: bool, reason: str) -> None:
    """
    Helper to append RBAC events to the centralized audit log file if available.
    """
    try:
        from monitoring.audit import log_audit_record
        log_audit_record({
            "event_type": "rbac_check",
            "agent_name": agent_name,
            "tool_name": tool_name,
            "permitted": permitted,
            "reason": reason
        })
    except Exception as e:
        logger.debug(f"Audit log write skipped or failed during RBAC check: {str(e)}")
