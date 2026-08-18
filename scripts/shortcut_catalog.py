#!/usr/bin/env python3
"""Read the pinned Shortcuts compatibility catalogs without network access."""

from __future__ import annotations

import copy
import json
import re
import uuid
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
CATALOG_DIR = REPOSITORY_ROOT / "data/shortcuts-playground-v1.2.1"
MANIFEST_PATH = CATALOG_DIR / "manifest.json"

CATALOG_FILENAMES = {
    "baseline_ids": "toolkit-v63-tool-ids.json",
    "macos27_ids": "toolkit-v78-tool-ids.json",
    "ios27_ids": "toolkit-v78-ios27-tool-ids.json",
    "parameters": "toolkit-v78-first-party-parameter-keys.json",
    "enums": "toolkit-v78-first-party-enum-cases.json",
    "trigger_parameters": "toolkit-v78-trigger-parameter-keys.json",
    "trigger_samples": "macos27-workflow-trigger-samples.json",
    "grounding": "macos27-shortpy-grounding.json",
}

PLATFORM_LABEL_PREFIX = {
    "ios": "iOS",
    "macos": "macOS",
}
GENERIC_ACTION_PARAMETER_KEYS = {
    "AppIntentDescriptor",
    "CustomOutputName",
    "IntentAppDefinition",
    "OpenWhenRun",
    "ShowWhenRun",
    "UUID",
}


class CatalogError(ValueError):
    """Raised when target or catalog-backed authoring input is invalid."""


@dataclass(frozen=True)
class Target:
    platform: str | None = None
    os_major: int | None = None

    @property
    def is_declared(self) -> bool:
        return self.platform is not None and self.os_major is not None

    @classmethod
    def parse(cls, platform: Any = None, os_major: Any = None) -> "Target":
        if platform is None and os_major is None:
            return cls()
        if platform is None or os_major is None:
            raise CatalogError(
                "target_platform and target_os_major must be declared together"
            )
        if not isinstance(platform, str) or platform.lower() not in {"ios", "macos"}:
            raise CatalogError("target_platform must be 'ios' or 'macos'")
        if isinstance(os_major, bool):
            raise CatalogError("target_os_major must be 26 or 27")
        try:
            normalized_os = int(os_major)
        except (TypeError, ValueError) as error:
            raise CatalogError("target_os_major must be 26 or 27") from error
        if normalized_os not in {26, 27}:
            raise CatalogError("target_os_major must be 26 or 27")
        return cls(platform.lower(), normalized_os)


def _ids(payload: dict[str, Any]) -> set[str]:
    result = {
        value
        for value in payload.get("ids", [])
        if isinstance(value, str) and value
    }
    result.update(
        value
        for value in payload.get(
            "control_flow_exceptions_missing_from_tools_table", []
        )
        if isinstance(value, str) and value
    )
    return result


def _matches_platform(platforms: Any, target_platform: str | None) -> bool:
    if target_platform is None:
        return True
    if not isinstance(platforms, list) or not platforms:
        return True
    prefix = PLATFORM_LABEL_PREFIX[target_platform]
    return any(
        isinstance(platform, str) and platform.startswith(prefix)
        for platform in platforms
    )


def contains_placeholder(value: Any) -> bool:
    if isinstance(value, dict):
        if "$placeholder" in value:
            return True
        return any(contains_placeholder(child) for child in value.values())
    if isinstance(value, list):
        return any(contains_placeholder(child) for child in value)
    if isinstance(value, str):
        lowered = value.lower()
        return "<generate with uuidgen>" in lowered or "$placeholder" in lowered
    return False


def literal_values(value: Any) -> list[Any]:
    """Return safe literal values while ignoring dynamic Shortcuts attachments."""

    if isinstance(value, (str, int, float, bool)):
        return [value]
    if not isinstance(value, dict):
        return []
    if value.get("WFSerializationType") in {
        "WFTextTokenAttachment",
        "WFTextTokenString",
        "WFTokenAttachmentParameterState",
    }:
        return []
    inner = value.get("Value")
    if isinstance(inner, (str, int, float, bool)):
        return [inner]
    if isinstance(inner, dict):
        for key in ("identifier", "value", "Identifier", "Value"):
            candidate = inner.get(key)
            if isinstance(candidate, (str, int, float, bool)):
                return [candidate]
    return []


class ShortcutCatalog:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or CATALOG_DIR

    def _load(self, key: str) -> dict[str, Any]:
        filename = CATALOG_FILENAMES[key]
        path = self.directory / filename
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise CatalogError(f"missing bundled catalog: {path}") from error
        except json.JSONDecodeError as error:
            raise CatalogError(f"invalid bundled catalog JSON: {path}") from error
        if not isinstance(payload, dict):
            raise CatalogError(f"bundled catalog root must be an object: {path}")
        return payload

    @cached_property
    def baseline_payload(self) -> dict[str, Any]:
        return self._load("baseline_ids")

    @cached_property
    def macos27_payload(self) -> dict[str, Any]:
        return self._load("macos27_ids")

    @cached_property
    def ios27_payload(self) -> dict[str, Any]:
        return self._load("ios27_ids")

    @cached_property
    def parameter_payload(self) -> dict[str, Any]:
        return self._load("parameters")

    @cached_property
    def enum_payload(self) -> dict[str, Any]:
        return self._load("enums")

    @cached_property
    def trigger_parameter_payload(self) -> dict[str, Any]:
        return self._load("trigger_parameters")

    @cached_property
    def trigger_sample_payload(self) -> dict[str, Any]:
        return self._load("trigger_samples")

    @cached_property
    def grounding_payload(self) -> dict[str, Any]:
        return self._load("grounding")

    @cached_property
    def baseline_ids(self) -> set[str]:
        return _ids(self.baseline_payload)

    @cached_property
    def macos27_ids(self) -> set[str]:
        return _ids(self.macos27_payload)

    @cached_property
    def ios27_ids(self) -> set[str]:
        return _ids(self.ios27_payload)

    @cached_property
    def os27_ids(self) -> set[str]:
        return (self.macos27_ids | self.ios27_ids) - self.baseline_ids

    def platform_ids(self, platform: str) -> set[str]:
        return self.macos27_ids if platform == "macos" else self.ios27_ids

    def action_availability(
        self, identifier: str, target: Target
    ) -> tuple[str, str, str]:
        """Return status, evidence, and a human-readable reason."""

        if identifier in self.baseline_ids:
            return "available", "catalog-only", "present in ToolKit v63"
        in_macos27 = identifier in self.macos27_ids
        in_ios27 = identifier in self.ios27_ids
        if not in_macos27 and not in_ios27:
            return "unknown", "unverified", "not present in the bundled catalogs"
        if not target.is_declared:
            return (
                "target-required",
                "catalog-only",
                "OS 27-only action requires an explicit target",
            )
        if target.os_major != 27:
            return "incompatible", "catalog-only", "action requires OS 27"
        if target.platform == "macos" and not in_macos27:
            return "incompatible", "catalog-only", "action is only observed on iOS 27"
        if target.platform == "ios" and not in_ios27:
            return "incompatible", "catalog-only", "action is only observed on macOS 27"
        return "available", "catalog-only", f"present for {target.platform} 27"

    def parameter_entry(self, identifier: str) -> dict[str, Any] | None:
        entry = (self.parameter_payload.get("tools") or {}).get(identifier)
        return entry if isinstance(entry, dict) else None

    def parameter_schema(self, identifier: str, target: Target) -> set[str] | None:
        if not target.is_declared or target.os_major != 27:
            return None
        entry = self.parameter_entry(identifier)
        if entry is None or not _matches_platform(entry.get("platforms"), target.platform):
            return None
        keys = {
            parameter.get("key")
            for parameter in entry.get("parameters", [])
            if isinstance(parameter, dict)
            and isinstance(parameter.get("key"), str)
            and _matches_platform(parameter.get("platforms"), target.platform)
        }
        return {key for key in keys if isinstance(key, str)} | GENERIC_ACTION_PARAMETER_KEYS

    def parameter_enums(
        self, identifier: str, target: Target
    ) -> dict[str, set[str]]:
        if not target.is_declared or target.os_major != 27:
            return {}
        entry = self.parameter_entry(identifier)
        if entry is None:
            return {}
        enum_types = self.enum_payload.get("types") or {}
        result: dict[str, set[str]] = {}
        for parameter in entry.get("parameters", []):
            if not isinstance(parameter, dict) or not _matches_platform(
                parameter.get("platforms"), target.platform
            ):
                continue
            type_names = []
            single = parameter.get("typePythonName")
            if isinstance(single, str):
                type_names.append(single)
            multiple = parameter.get("typePythonNames")
            if isinstance(multiple, list):
                type_names.extend(value for value in multiple if isinstance(value, str))
            matching = [enum_types.get(name) for name in sorted(set(type_names))]
            matching = [value for value in matching if isinstance(value, dict)]
            if len(matching) != 1:
                continue
            cases = {
                case.get("id")
                for case in matching[0].get("cases", [])
                if isinstance(case, dict) and isinstance(case.get("id"), str)
            }
            key = parameter.get("key")
            if isinstance(key, str) and cases:
                result[key] = cases
        return result

    def boolean_parameters(self, identifier: str, target: Target) -> set[str]:
        if not target.is_declared or target.os_major != 27:
            return set()
        entry = self.parameter_entry(identifier)
        if entry is None:
            return set()
        return {
            parameter.get("key")
            for parameter in entry.get("parameters", [])
            if isinstance(parameter, dict)
            and parameter.get("typePythonName") == "bool"
            and isinstance(parameter.get("key"), str)
            and _matches_platform(parameter.get("platforms"), target.platform)
        }

    @cached_property
    def trigger_samples(self) -> dict[str, dict[str, Any]]:
        triggers = self.trigger_sample_payload.get("triggers") or {}
        return {
            identifier: entry
            for identifier, entry in triggers.items()
            if isinstance(identifier, str) and isinstance(entry, dict)
        }

    def trigger_entry(self, identifier: str) -> dict[str, Any] | None:
        return self.trigger_samples.get(identifier)

    def build_trigger(
        self,
        identifier: str,
        parameters: dict[str, Any] | None,
        target: Target,
    ) -> dict[str, Any]:
        if not target.is_declared or target.os_major != 27:
            raise CatalogError(
                "OS 27 triggers require target_platform and target_os_major=27"
            )
        entry = self.trigger_entry(identifier)
        if entry is None:
            raise CatalogError(f"unknown OS 27 trigger id: {identifier}")
        if not _matches_platform(entry.get("platforms"), target.platform):
            raise CatalogError(
                f"trigger {identifier} is not available for target {target.platform}"
            )
        if entry.get("templateStatus") != "copyable-with-fresh-uuid":
            raise CatalogError(
                f"trigger {identifier} requires user-specific picker values and "
                "cannot be generated from a compact spec"
            )
        if parameters is not None and not isinstance(parameters, dict):
            raise CatalogError(f"trigger {identifier} params must be an object")
        allowed_keys = set(entry.get("serializedParameterKeys") or [])
        provided_keys = set((parameters or {}).keys())
        unknown_keys = sorted(provided_keys - allowed_keys)
        if unknown_keys:
            raise CatalogError(
                f"trigger {identifier} has unknown parameter key(s): "
                + ", ".join(unknown_keys)
            )
        workflow_trigger = copy.deepcopy(entry.get("workflowTrigger"))
        if not isinstance(workflow_trigger, dict):
            raise CatalogError(f"trigger {identifier} has no exported workflow template")
        serialized = workflow_trigger.get("WFTriggerSerializedParameters")
        if not isinstance(serialized, dict):
            raise CatalogError(f"trigger {identifier} template parameters are invalid")
        serialized.update(parameters or {})
        if contains_placeholder(serialized):
            raise CatalogError(f"trigger {identifier} still contains catalog placeholders")
        workflow_trigger["WFTriggerUUID"] = str(uuid.uuid4()).upper()
        return workflow_trigger

    def trigger_candidates_for_raw(
        self, trigger_identifier: str, target: Target
    ) -> list[tuple[str, dict[str, Any]]]:
        candidates = []
        for toolkit_id, entry in self.trigger_samples.items():
            workflow_trigger = entry.get("workflowTrigger")
            if not isinstance(workflow_trigger, dict):
                continue
            if workflow_trigger.get("WFTriggerIdentifier") != trigger_identifier:
                continue
            if target.is_declared and not _matches_platform(
                entry.get("platforms"), target.platform
            ):
                continue
            candidates.append((toolkit_id, entry))
        return candidates

    def search(self, query: str, target: Target) -> list[dict[str, Any]]:
        needle = query.casefold()
        identifiers = self.baseline_ids | self.macos27_ids | self.ios27_ids
        parameter_tools = self.parameter_payload.get("tools") or {}
        results = []
        for identifier in sorted(identifiers):
            entry = parameter_tools.get(identifier)
            display_name = entry.get("displayName") if isinstance(entry, dict) else None
            python_name = entry.get("pythonName") if isinstance(entry, dict) else None
            haystack = " ".join(
                value for value in (identifier, display_name, python_name) if isinstance(value, str)
            ).casefold()
            if needle not in haystack:
                continue
            status, evidence, reason = self.action_availability(identifier, target)
            results.append(
                {
                    "kind": "action",
                    "identifier": identifier,
                    "display_name": display_name,
                    "python_name": python_name,
                    "status": status,
                    "evidence": evidence,
                    "reason": reason,
                    "parameters": entry.get("parameters", []) if isinstance(entry, dict) else [],
                    "enum_cases": {
                        key: sorted(values)
                        for key, values in self.parameter_enums(identifier, target).items()
                    },
                }
            )
        for identifier, entry in sorted(self.trigger_samples.items()):
            haystack = " ".join(
                value
                for value in (
                    identifier,
                    entry.get("displayName"),
                    entry.get("pythonName"),
                )
                if isinstance(value, str)
            ).casefold()
            if needle not in haystack:
                continue
            available = (
                target.is_declared
                and target.os_major == 27
                and _matches_platform(entry.get("platforms"), target.platform)
            )
            results.append(
                {
                    "kind": "trigger",
                    "identifier": identifier,
                    "display_name": entry.get("displayName"),
                    "python_name": entry.get("pythonName"),
                    "status": "available" if available else "target-required",
                    "evidence": "export-sample",
                    "template_status": entry.get("templateStatus"),
                    "workflow_trigger": entry.get("workflowTrigger"),
                }
            )
        return results


def looks_like_third_party_identifier(identifier: str) -> bool:
    if identifier.startswith(("is.workflow.actions.", "com.apple.")):
        return False
    return bool(re.match(r"^[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+$", identifier))
