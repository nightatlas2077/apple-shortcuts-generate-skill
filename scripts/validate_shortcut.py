#!/usr/bin/env python3
"""Layered validator for Apple Shortcuts plist workflows."""

from __future__ import annotations

import argparse
import json
import plistlib
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

from shortcut_catalog import (
    CatalogError,
    ShortcutCatalog,
    Target,
    contains_placeholder,
    literal_values,
    looks_like_third_party_identifier,
)


UUID_RE = re.compile(
    r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$"
)
RANGE_RE = re.compile(r"^\{(\d+),\s*(\d+)\}$")
OBJECT_REPLACEMENT_CHARACTER = "\ufffc"
CONTROL_FLOW_IDENTIFIERS = {
    "is.workflow.actions.repeat.count",
    "is.workflow.actions.repeat.each",
    "is.workflow.actions.conditional",
    "is.workflow.actions.choosefrommenu",
}
OS27_PARAMETER_KEYS_BY_ACTION = {
    "com.apple.Safari.CreateNewTabGroup": {"contents"},
    "com.apple.mobilesafari.CreateNewTabGroup": {"contents"},
    "com.apple.mobilenotes.SharingExtension": {"interpretAsMarkdown"},
    "is.workflow.actions.appendnote": {"ignoreWhitespace", "interpretAsMarkdown", "section"},
    "is.workflow.actions.askllm": {"FollowUp", "WFAllowWebSearch"},
    "is.workflow.actions.extracttextfromimage": {"imageFile"},
    "is.workflow.actions.getdistance": {"WFAvoidHighways", "WFAvoidTolls"},
    "is.workflow.actions.gettraveltime": {"WFAvoidHighways", "WFAvoidTolls"},
    "is.workflow.actions.hide.app": {"WFAppsExcept"},
    "is.workflow.actions.quit.app": {"WFAppsExcept"},
    "is.workflow.actions.scanbarcode": {"imageFile"},
}
STORED_CONTENT_ACTIONS = {
    "is.workflow.actions.deletestoredcontent",
    "is.workflow.actions.getstoredcontent",
    "is.workflow.actions.setstoredcontent",
}
ON_SCREEN_CONTEXT_SCOPES = {"All Visible", "Focused App Only"}
VPN_OPERATIONS = {"Connect", "Disconnect", "Set On Demand", "Toggle", "Toggle On Demand"}
VPN_SORT_PROPERTIES = {"Name", "Random", "Server Address"}
VPN_COMPOUND_TYPES = {0, 1, "0", "1", "Any", "All"}
ROUTE_MODES = {
    "is.workflow.actions.getdistance": {"Driving", "Walking", "Biking", "Direct"},
    "is.workflow.actions.gettraveltime": {"Driving", "Walking", "Biking", "Transit"},
}
LIST_PRODUCING_ACTIONS = {
    "is.workflow.actions.list",
    "is.workflow.actions.additemtolist",
}


@dataclass(frozen=True)
class Diagnostic:
    severity: str
    code: str
    message: str
    evidence: str
    path: str | None = None
    action_index: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def error(code: str, message: str, *, evidence: str = "runtime-verified", path: str | None = None, action_index: int | None = None) -> Diagnostic:
    return Diagnostic("error", code, message, evidence, path, action_index)


def warning(code: str, message: str, *, evidence: str = "catalog-only", path: str | None = None, action_index: int | None = None) -> Diagnostic:
    return Diagnostic("warning", code, message, evidence, path, action_index)


def load_plist(path: Path) -> Any:
    with path.open("rb") as handle:
        prefix = handle.read(4)
        handle.seek(0)
        if prefix == b"AEA1":
            raise ValueError("file is an AEA1 signed shortcut; extract plaintext first")
        return plistlib.load(handle)


def walk_values(value: Any, path: str) -> Iterable[tuple[str, Any, str]]:
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            yield str(key), child, child_path
            yield from walk_values(child, child_path)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from walk_values(child, f"{path}[{index}]")


def walk_nodes(value: Any, path: str) -> Iterable[tuple[Any, str]]:
    yield value, path
    if isinstance(value, dict):
        for key, child in value.items():
            yield from walk_nodes(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from walk_nodes(child, f"{path}[{index}]")


def utf16_units(value: str) -> list[int]:
    encoded = value.encode("utf-16-le")
    return [encoded[index] + (encoded[index + 1] << 8) for index in range(0, len(encoded), 2)]


def validate_uuid_fields(params: dict[str, Any], action_index: int) -> list[Diagnostic]:
    diagnostics = []
    for key, value, path in walk_values(params, f"actions[{action_index}].params"):
        if key in {"UUID", "OutputUUID", "GroupingIdentifier"} and (
            not isinstance(value, str) or not UUID_RE.fullmatch(value)
        ):
            diagnostics.append(error("UUID_INVALID", f"{key} must be an uppercase UUID", path=path, action_index=action_index))
    return diagnostics


def validate_token_strings(params: dict[str, Any], action_index: int) -> list[Diagnostic]:
    diagnostics = []
    for value, path in walk_nodes(params, f"actions[{action_index}].params"):
        if not isinstance(value, dict) or value.get("WFSerializationType") != "WFTextTokenString":
            continue
        state = value.get("Value")
        if not isinstance(state, dict):
            diagnostics.append(error("TOKEN_VALUE_INVALID", "WFTextTokenString Value must be an object", path=path, action_index=action_index))
            continue
        string = state.get("string")
        attachments = state.get("attachmentsByRange")
        if not isinstance(string, str):
            diagnostics.append(error("TOKEN_STRING_MISSING", "WFTextTokenString Value.string must be a string", path=f"{path}.Value.string", action_index=action_index))
            continue
        units = utf16_units(string)
        expected_positions = {index for index, unit in enumerate(units) if unit == 0xFFFC}
        if attachments is None:
            if expected_positions:
                diagnostics.append(error("TOKEN_ATTACHMENTS_MISSING", "attachmentsByRange is required for U+FFFC placeholders", path=f"{path}.Value.attachmentsByRange", action_index=action_index))
            continue
        if not isinstance(attachments, dict):
            diagnostics.append(error("TOKEN_ATTACHMENTS_INVALID", "attachmentsByRange must be an object", path=f"{path}.Value.attachmentsByRange", action_index=action_index))
            continue
        covered: set[int] = set()
        for range_key, attachment in attachments.items():
            match = RANGE_RE.fullmatch(str(range_key))
            range_path = f"{path}.Value.attachmentsByRange[{range_key!r}]"
            if not match:
                diagnostics.append(error("TOKEN_RANGE_INVALID", "range must use '{start, length}'", path=range_path, action_index=action_index))
                continue
            start, length = (int(part) for part in match.groups())
            if length != 1:
                diagnostics.append(error("TOKEN_RANGE_LENGTH", "Shortcuts text placeholders must have UTF-16 length 1", path=range_path, action_index=action_index))
                continue
            if start >= len(units):
                diagnostics.append(error("TOKEN_RANGE_OUT_OF_BOUNDS", f"range starts outside UTF-16 length {len(units)}", path=range_path, action_index=action_index))
                continue
            if units[start] != 0xFFFC:
                diagnostics.append(error("TOKEN_RANGE_NOT_PLACEHOLDER", "range does not point to U+FFFC", path=range_path, action_index=action_index))
            if start in covered:
                diagnostics.append(error("TOKEN_RANGE_DUPLICATE", f"duplicate placeholder position {start}", path=range_path, action_index=action_index))
            covered.add(start)
            if not isinstance(attachment, dict):
                diagnostics.append(error("TOKEN_ATTACHMENT_INVALID", "placeholder attachment must be an object", path=range_path, action_index=action_index))
        for position in sorted(expected_positions - covered):
            diagnostics.append(error("TOKEN_PLACEHOLDER_UNBOUND", f"U+FFFC at UTF-16 position {position} has no attachment", path=path, action_index=action_index))
        for position in sorted(covered - expected_positions):
            diagnostics.append(error("TOKEN_ATTACHMENT_EXTRA", f"attachment at UTF-16 position {position} has no U+FFFC", path=path, action_index=action_index))
    return diagnostics


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _is_dynamic(value: Any) -> bool:
    return isinstance(value, dict) and value.get("WFSerializationType") in {
        "WFTextTokenAttachment",
        "WFTextTokenString",
        "WFTokenAttachmentParameterState",
    }


def _single_placeholder_token(value: Any) -> bool:
    if not isinstance(value, dict) or value.get("WFSerializationType") != "WFTextTokenString":
        return False
    state = value.get("Value")
    if not isinstance(state, dict) or state.get("string") != OBJECT_REPLACEMENT_CHARACTER:
        return False
    attachments = state.get("attachmentsByRange")
    return isinstance(attachments, dict) and set(attachments) == {"{0, 1}"}


def _action_output_uuids(value: Any) -> set[str]:
    result = set()
    for node, _ in walk_nodes(value, "value"):
        if isinstance(node, dict) and node.get("Type") == "ActionOutput":
            output_uuid = node.get("OutputUUID")
            if isinstance(output_uuid, str):
                result.add(output_uuid)
    return result


def _variable_names(value: Any) -> set[str]:
    result = set()
    for node, _ in walk_nodes(value, "value"):
        if isinstance(node, dict) and node.get("Type") == "Variable":
            name = node.get("VariableName")
            if isinstance(name, str) and name:
                result.add(name)
    return result


def _known_action_uuids(actions: list[Any]) -> tuple[dict[str, str], list[Diagnostic]]:
    mapping: dict[str, str] = {}
    diagnostics = []
    for index, action in enumerate(actions):
        if not isinstance(action, dict):
            continue
        identifier = action.get("WFWorkflowActionIdentifier")
        params = action.get("WFWorkflowActionParameters")
        if not isinstance(params, dict):
            continue
        action_uuid = params.get("UUID")
        if not isinstance(action_uuid, str):
            continue
        if action_uuid in mapping:
            diagnostics.append(error("UUID_DUPLICATE", f"UUID {action_uuid} is used by more than one action", path=f"actions[{index}].params.UUID", action_index=index))
        elif isinstance(identifier, str):
            mapping[action_uuid] = identifier
    return mapping, diagnostics


def _validate_runtime_rules(identifier: str, params: dict[str, Any], index: int, target: Target) -> list[Diagnostic]:
    diagnostics = []
    path = f"actions[{index}].params"
    if identifier == "is.workflow.actions.showresult":
        text = params.get("Text")
        if isinstance(text, dict) and text.get("WFSerializationType") == "WFTextTokenAttachment":
            diagnostics.append(error("SHOW_RESULT_TOKEN_ATTACHMENT", "Show Result Text must use WFTextTokenString; a direct attachment can render an empty result", path=f"{path}.Text", action_index=index))
    if identifier == "is.workflow.actions.format.date":
        if "WFDateFormatString" in params:
            diagnostics.append(error("DATE_FORMAT_KEY_INVALID", "WFDateFormatString is ignored at runtime; use WFDateFormatStyle='Custom' and put the pattern in WFDateFormat", path=f"{path}.WFDateFormatString", action_index=index))
        if params.get("WFDateFormat") == "Custom":
            diagnostics.append(error("DATE_FORMAT_PATTERN_MISSING", "WFDateFormat must contain the custom pattern, not the literal value 'Custom'", path=f"{path}.WFDateFormat", action_index=index))
    if identifier == "is.workflow.actions.base64encode" and "WFBase64LineBreakMode" not in params:
        diagnostics.append(warning("BASE64_LINE_BREAK_MODE_UNSPECIFIED", "Base64 Encode defaults may insert line breaks; set WFBase64LineBreakMode explicitly for API payloads", path=path, action_index=index, evidence="runtime-verified"))
    if identifier in STORED_CONTENT_ACTIONS:
        if _is_empty(params.get("WFStoredContentKey")):
            diagnostics.append(error("STORED_CONTENT_KEY_MISSING", "Stored Content action requires WFStoredContentKey", path=f"{path}.WFStoredContentKey", action_index=index, evidence="export-sample"))
        global_value = params.get("WFStoredContentGlobalValue")
        if global_value is not None and type(global_value) is not bool:
            diagnostics.append(error("STORED_CONTENT_GLOBAL_BOOLEAN", "WFStoredContentGlobalValue must be boolean", path=f"{path}.WFStoredContentGlobalValue", action_index=index, evidence="export-sample"))
        if identifier == "is.workflow.actions.setstoredcontent" and not _single_placeholder_token(params.get("WFInput")):
            diagnostics.append(error("STORED_CONTENT_INPUT_SERIALIZATION", "Store Content WFInput must be a WFTextTokenString with exactly one object placeholder", path=f"{path}.WFInput", action_index=index, evidence="export-sample"))
    if identifier == "is.workflow.actions.getonscreencontext":
        scope = params.get("WFOnScreenContextScope")
        if not _is_empty(scope) and not _is_dynamic(scope) and scope not in ON_SCREEN_CONTEXT_SCOPES:
            diagnostics.append(error("ON_SCREEN_SCOPE_INVALID", f"unknown Get What's On Screen scope: {scope!r}", path=f"{path}.WFOnScreenContextScope", action_index=index, evidence="export-sample"))
        limit_enabled = params.get("WFOnScreenContextLimitEnabled")
        if limit_enabled is not None and type(limit_enabled) is not bool:
            diagnostics.append(error("ON_SCREEN_LIMIT_BOOLEAN", "WFOnScreenContextLimitEnabled must be boolean", path=f"{path}.WFOnScreenContextLimitEnabled", action_index=index, evidence="export-sample"))
        if limit_enabled is True:
            try:
                numeric_limit = float(params.get("WFOnScreenContextLimit"))
            except (TypeError, ValueError):
                numeric_limit = 0
            if numeric_limit <= 0:
                diagnostics.append(error("ON_SCREEN_LIMIT_INVALID", "enabled on-screen limit must be a positive number", path=f"{path}.WFOnScreenContextLimit", action_index=index, evidence="export-sample"))
    if identifier in ROUTE_MODES:
        mode = params.get("WFGetDirectionsActionMode")
        if not _is_empty(mode) and not _is_dynamic(mode) and mode not in ROUTE_MODES[identifier]:
            diagnostics.append(error("ROUTE_MODE_INVALID", f"unknown route mode: {mode!r}", path=f"{path}.WFGetDirectionsActionMode", action_index=index, evidence="export-sample"))
        for key in ("WFAvoidHighways", "WFAvoidTolls"):
            value = params.get(key)
            if value is not None and type(value) is not bool:
                diagnostics.append(error("ROUTE_OPTION_BOOLEAN", f"{key} must be boolean", path=f"{path}.{key}", action_index=index, evidence="catalog-only"))
    if identifier in {"com.apple.Safari.CreateNewTabGroup", "com.apple.mobilesafari.CreateNewTabGroup"} and "contents" in params and _is_empty(params.get("contents")):
        diagnostics.append(error("TAB_GROUP_CONTENTS_EMPTY", "Create Tab Group contents must be omitted or non-empty", path=f"{path}.contents", action_index=index, evidence="export-sample"))
    if identifier == "is.workflow.actions.filter.vpns":
        sort_property = params.get("WFContentItemSortProperty")
        if not _is_empty(sort_property) and sort_property not in VPN_SORT_PROPERTIES:
            diagnostics.append(error("VPN_SORT_INVALID", f"unknown VPN sort property: {sort_property!r}", path=f"{path}.WFContentItemSortProperty", action_index=index, evidence="export-sample"))
        compound = params.get("WFCompoundType")
        if compound is not None and compound not in VPN_COMPOUND_TYPES:
            diagnostics.append(error("VPN_COMPOUND_INVALID", f"unknown VPN compound type: {compound!r}", path=f"{path}.WFCompoundType", action_index=index, evidence="export-sample"))
        enabled = params.get("WFContentItemLimitEnabled")
        if enabled is not None and type(enabled) is not bool:
            diagnostics.append(error("VPN_LIMIT_BOOLEAN", "WFContentItemLimitEnabled must be boolean", path=f"{path}.WFContentItemLimitEnabled", action_index=index, evidence="export-sample"))
        if enabled is True:
            try:
                limit = float(params.get("WFContentItemLimitNumber"))
            except (TypeError, ValueError):
                limit = 0
            if limit <= 0:
                diagnostics.append(error("VPN_LIMIT_INVALID", "enabled VPN result limit must be positive", path=f"{path}.WFContentItemLimitNumber", action_index=index, evidence="export-sample"))
    if identifier == "is.workflow.actions.vpn.set":
        operation = params.get("WFVPNOperation")
        if operation not in VPN_OPERATIONS:
            diagnostics.append(error("VPN_OPERATION_INVALID", f"Set VPN requires one of {sorted(VPN_OPERATIONS)}", path=f"{path}.WFVPNOperation", action_index=index, evidence="export-sample"))
        if _is_empty(params.get("WFVPN")):
            diagnostics.append(error("VPN_TARGET_MISSING", "Set VPN requires WFVPN", path=f"{path}.WFVPN", action_index=index, evidence="export-sample"))
    if identifier == "is.workflow.actions.conditional" and params.get("WFControlFlowMode") == 1:
        condition_keys = {"WFCondition", "WFInput", "WFConditionalActionString", "WFNumberValue", "WFAnotherNumber"}
        if condition_keys.intersection(params) and (not target.is_declared or target.os_major != 27):
            diagnostics.append(error("OTHERWISE_IF_TARGET", "a conditional middle branch with condition fields is Otherwise If and requires an explicit OS 27 target", path=path, action_index=index, evidence="export-sample"))
    return diagnostics


def _validate_reassigned_list_contains(actions: list[Any], uuid_to_identifier: dict[str, str], target: Target) -> list[Diagnostic]:
    if not target.is_declared or target.os_major != 27:
        return []
    set_counts: dict[str, int] = {}
    list_set_counts: dict[str, int] = {}
    for action in actions:
        if not isinstance(action, dict) or action.get("WFWorkflowActionIdentifier") != "is.workflow.actions.setvariable":
            continue
        params = action.get("WFWorkflowActionParameters")
        if not isinstance(params, dict):
            continue
        name = params.get("WFVariableName")
        if not isinstance(name, str) or not name:
            continue
        set_counts[name] = set_counts.get(name, 0) + 1
        outputs = _action_output_uuids(params.get("WFInput"))
        if any(uuid_to_identifier.get(value) in LIST_PRODUCING_ACTIONS for value in outputs):
            list_set_counts[name] = list_set_counts.get(name, 0) + 1
    diagnostics = []
    for index, action in enumerate(actions):
        if not isinstance(action, dict) or action.get("WFWorkflowActionIdentifier") != "is.workflow.actions.conditional":
            continue
        params = action.get("WFWorkflowActionParameters")
        if not isinstance(params, dict) or params.get("WFControlFlowMode") != 0:
            continue
        if params.get("WFCondition") not in {99, 999, "Contains", "Does Not Contain"}:
            continue
        for name in _variable_names(params.get("WFInput")):
            if set_counts.get(name, 0) > 1 and list_set_counts.get(name, 0) > 1:
                diagnostics.append(error("LIST_CONTAINS_REASSIGNED_VARIABLE", f"conditional checks list variable {name!r} after repeated assignment; OS 27 imports this shape with a blank comparison value", path=f"actions[{index}].params.WFInput", action_index=index, evidence="runtime-verified"))
    return diagnostics


def _validate_triggers(workflow: dict[str, Any], target: Target, catalog: ShortcutCatalog) -> list[Diagnostic]:
    if "WFWorkflowTriggers" not in workflow:
        return []
    triggers = workflow.get("WFWorkflowTriggers")
    diagnostics = []
    if not target.is_declared:
        diagnostics.append(error("TARGET_REQUIRED", "WFWorkflowTriggers requires explicit target_platform and target_os_major=27", path="WFWorkflowTriggers", evidence="export-sample"))
    elif target.os_major != 27:
        diagnostics.append(error("TRIGGER_OS_INCOMPATIBLE", "WFWorkflowTriggers requires OS 27", path="WFWorkflowTriggers", evidence="export-sample"))
    if not isinstance(triggers, list):
        return diagnostics + [error("TRIGGERS_ROOT_INVALID", "WFWorkflowTriggers must be an array", path="WFWorkflowTriggers", evidence="export-sample")]
    for index, trigger in enumerate(triggers):
        path = f"WFWorkflowTriggers[{index}]"
        if not isinstance(trigger, dict):
            diagnostics.append(error("TRIGGER_INVALID", "trigger must be an object", path=path, evidence="export-sample"))
            continue
        trigger_identifier = trigger.get("WFTriggerIdentifier")
        params = trigger.get("WFTriggerSerializedParameters")
        trigger_uuid = trigger.get("WFTriggerUUID")
        if not isinstance(trigger_identifier, str) or not trigger_identifier:
            diagnostics.append(error("TRIGGER_IDENTIFIER_MISSING", "WFTriggerIdentifier is required", path=f"{path}.WFTriggerIdentifier", evidence="export-sample"))
            continue
        if not isinstance(params, dict):
            diagnostics.append(error("TRIGGER_PARAMETERS_INVALID", "WFTriggerSerializedParameters must be an object", path=f"{path}.WFTriggerSerializedParameters", evidence="export-sample"))
            continue
        if not isinstance(trigger_uuid, str) or not UUID_RE.fullmatch(trigger_uuid):
            diagnostics.append(error("TRIGGER_UUID_INVALID", "WFTriggerUUID must be a fresh uppercase UUID", path=f"{path}.WFTriggerUUID", evidence="export-sample"))
        if contains_placeholder(params):
            diagnostics.append(error("TRIGGER_PLACEHOLDER", "trigger contains catalog placeholders instead of real picker values", path=f"{path}.WFTriggerSerializedParameters", evidence="export-sample"))
        candidates = catalog.trigger_candidates_for_raw(trigger_identifier, target)
        if not candidates:
            diagnostics.append(warning("TRIGGER_UNVERIFIED", f"trigger carrier {trigger_identifier!r} is not in the exported sample catalog", path=path, evidence="unverified"))
            continue
        provided_keys = set(params)
        matching = [(toolkit_id, entry) for toolkit_id, entry in candidates if provided_keys.issubset(set(entry.get("serializedParameterKeys") or []))]
        if not matching:
            allowed = sorted({key for _, entry in candidates for key in entry.get("serializedParameterKeys", [])})
            diagnostics.append(error("TRIGGER_PARAMETER_UNKNOWN", f"trigger has unknown serialized parameter keys; allowed keys: {allowed}", path=f"{path}.WFTriggerSerializedParameters", evidence="export-sample"))
            continue
        if all(entry.get("templateStatus") == "requires-user-values" for _, entry in matching):
            viable = False
            for _, entry in matching:
                required = set(entry.get("serializedParameterKeys") or [])
                if required and required.issubset(provided_keys) and all(not _is_empty(params.get(key)) for key in required):
                    viable = True
            if not viable:
                diagnostics.append(error("TRIGGER_USER_VALUES_REQUIRED", "this trigger requires complete user-exported picker values and cannot use a bare carrier", path=f"{path}.WFTriggerSerializedParameters", evidence="export-sample"))
    return diagnostics


def validate_workflow(workflow: Any, target: Target | None = None, catalog: ShortcutCatalog | None = None) -> list[Diagnostic]:
    target = target or Target()
    catalog = catalog or ShortcutCatalog()
    diagnostics: list[Diagnostic] = []
    if not isinstance(workflow, dict):
        return [error("ROOT_INVALID", "root plist must be an object", path="$")]
    if not target.is_declared:
        diagnostics.append(warning("TARGET_UNSPECIFIED", "target platform and OS are unspecified; legacy structural validation remains enabled", path="$", evidence="catalog-only"))
    actions = workflow.get("WFWorkflowActions")
    if not isinstance(actions, list):
        diagnostics.append(error("ACTIONS_ROOT_INVALID", "WFWorkflowActions must be an array", path="WFWorkflowActions"))
        actions = []
    icon = workflow.get("WFWorkflowIcon")
    if icon is not None and not isinstance(icon, dict):
        diagnostics.append(error("ICON_INVALID", "WFWorkflowIcon must be an object when present", path="WFWorkflowIcon"))

    uuid_to_identifier, uuid_diagnostics = _known_action_uuids(actions)
    diagnostics.extend(uuid_diagnostics)
    control_groups: dict[str, list[tuple[int, int]]] = {}
    for index, action in enumerate(actions):
        if not isinstance(action, dict):
            diagnostics.append(error("ACTION_INVALID", "action must be an object", path=f"actions[{index}]", action_index=index))
            continue
        identifier = action.get("WFWorkflowActionIdentifier")
        params = action.get("WFWorkflowActionParameters")
        if not isinstance(identifier, str) or not identifier:
            diagnostics.append(error("ACTION_IDENTIFIER_MISSING", "WFWorkflowActionIdentifier must be a non-empty string", path=f"actions[{index}].WFWorkflowActionIdentifier", action_index=index))
            continue
        if not isinstance(params, dict):
            diagnostics.append(error("ACTION_PARAMETERS_INVALID", "WFWorkflowActionParameters must be an object", path=f"actions[{index}].WFWorkflowActionParameters", action_index=index))
            continue
        diagnostics.extend(validate_uuid_fields(params, index))
        diagnostics.extend(validate_token_strings(params, index))
        status, evidence, reason = catalog.action_availability(identifier, target)
        if status in {"target-required", "incompatible"}:
            diagnostics.append(error("ACTION_TARGET_INCOMPATIBLE", f"{identifier}: {reason}", path=f"actions[{index}].WFWorkflowActionIdentifier", action_index=index, evidence=evidence))
        elif status == "unknown":
            code = "THIRD_PARTY_ACTION_UNVERIFIED" if looks_like_third_party_identifier(identifier) else "ACTION_UNVERIFIED"
            diagnostics.append(warning(code, f"{identifier} is not present in the pinned action catalogs", path=f"actions[{index}].WFWorkflowActionIdentifier", action_index=index, evidence="unverified"))
        if target.is_declared and target.os_major == 26:
            for key in sorted(OS27_PARAMETER_KEYS_BY_ACTION.get(identifier, set()).intersection(params)):
                diagnostics.append(error("PARAMETER_OS_INCOMPATIBLE", f"parameter {key!r} on {identifier} requires OS 27", path=f"actions[{index}].params.{key}", action_index=index, evidence="catalog-only"))
        elif not target.is_declared:
            for key in sorted(OS27_PARAMETER_KEYS_BY_ACTION.get(identifier, set()).intersection(params)):
                diagnostics.append(error("TARGET_REQUIRED", f"OS 27 parameter {key!r} requires an explicit target", path=f"actions[{index}].params.{key}", action_index=index, evidence="catalog-only"))
        schema = catalog.parameter_schema(identifier, target)
        if schema is not None and identifier.startswith("com.apple."):
            for key in sorted(set(params) - schema):
                diagnostics.append(error("APPINTENT_PARAMETER_UNKNOWN", f"unknown AppIntent parameter key {key!r} for {identifier}", path=f"actions[{index}].params.{key}", action_index=index, evidence="catalog-only"))
        for key, allowed in catalog.parameter_enums(identifier, target).items():
            for literal in literal_values(params.get(key)):
                if isinstance(literal, str) and literal not in allowed:
                    diagnostics.append(error("PARAMETER_ENUM_INVALID", f"invalid value {literal!r} for {identifier}.{key}; allowed: {sorted(allowed)}", path=f"actions[{index}].params.{key}", action_index=index, evidence="catalog-only"))
        for key in catalog.boolean_parameters(identifier, target):
            if key in params and type(params[key]) is not bool:
                diagnostics.append(error("PARAMETER_BOOLEAN_INVALID", f"{identifier}.{key} must be boolean", path=f"actions[{index}].params.{key}", action_index=index, evidence="catalog-only"))
        if identifier == "is.workflow.actions.list" and "WFItems" in params and not isinstance(params.get("WFItems"), list):
            diagnostics.append(error("LIST_ITEMS_INVALID", "WFItems must be an array", path=f"actions[{index}].params.WFItems", action_index=index))
        if identifier == "is.workflow.actions.choosefromlist" and "WFInput" in params and not isinstance(params.get("WFInput"), dict):
            diagnostics.append(error("CHOOSE_LIST_INPUT_INVALID", "WFInput must be an object when explicitly supplied; implicit previous-action input is also valid", path=f"actions[{index}].params.WFInput", action_index=index))
        if identifier == "is.workflow.actions.showwebpage" and not isinstance(params.get("WFURL"), dict):
            diagnostics.append(error("SHOW_WEB_PAGE_URL_MISSING", "Show Web Page requires a tokenized WFURL", path=f"actions[{index}].params.WFURL", action_index=index))
        if identifier == "is.workflow.actions.deletephotos" and "WFInput" in params:
            diagnostics.append(error("DELETE_PHOTOS_INPUT_KEY", "Delete Photos uses 'photos', not WFInput", path=f"actions[{index}].params.WFInput", action_index=index))
        mode = params.get("WFControlFlowMode")
        if "WFControlFlowMode" in params and type(mode) is not int:
            diagnostics.append(error("CONTROL_MODE_TYPE", "WFControlFlowMode must be an integer", path=f"actions[{index}].params.WFControlFlowMode", action_index=index))
        if identifier in CONTROL_FLOW_IDENTIFIERS:
            grouping = params.get("GroupingIdentifier")
            if not isinstance(grouping, str):
                diagnostics.append(error("CONTROL_GROUP_MISSING", "GroupingIdentifier is required for control flow", path=f"actions[{index}].params.GroupingIdentifier", action_index=index))
            elif isinstance(mode, int):
                control_groups.setdefault(grouping, []).append((index, mode))
            if mode not in {0, 1, 2}:
                diagnostics.append(error("CONTROL_MODE_INVALID", "WFControlFlowMode must be 0, 1, or 2", path=f"actions[{index}].params.WFControlFlowMode", action_index=index))
        for output_uuid in _action_output_uuids(params):
            if output_uuid not in uuid_to_identifier:
                diagnostics.append(error("ACTION_OUTPUT_UNKNOWN", f"OutputUUID {output_uuid} does not reference an action UUID", path=f"actions[{index}].params", action_index=index))
        diagnostics.extend(_validate_runtime_rules(identifier, params, index, target))
    for grouping, entries in control_groups.items():
        modes = [mode for _, mode in entries]
        if modes.count(0) != 1:
            diagnostics.append(error("CONTROL_START_COUNT", f"GroupingIdentifier {grouping} must have exactly one start mode", path="WFWorkflowActions"))
        if modes.count(2) != 1:
            diagnostics.append(error("CONTROL_END_COUNT", f"GroupingIdentifier {grouping} must have exactly one end mode", path="WFWorkflowActions"))
        if 0 in modes and 2 in modes:
            start = entries[modes.index(0)][0]
            end = entries[modes.index(2)][0]
            if start >= end:
                diagnostics.append(error("CONTROL_ORDER", f"GroupingIdentifier {grouping} end must follow its start", path="WFWorkflowActions"))
            for action_index, mode in entries:
                if mode == 1 and not start < action_index < end:
                    diagnostics.append(error("CONTROL_MIDDLE_ORDER", f"GroupingIdentifier {grouping} middle action is outside its block", path=f"actions[{action_index}]", action_index=action_index))
    diagnostics.extend(_validate_reassigned_list_contains(actions, uuid_to_identifier, target))
    diagnostics.extend(_validate_triggers(workflow, target, catalog))
    return diagnostics


def render_diagnostics(diagnostics: list[Diagnostic], target: Target, output_format: str, strict: bool) -> str:
    has_errors = any(item.severity == "error" for item in diagnostics)
    has_warnings = any(item.severity == "warning" for item in diagnostics)
    valid = not has_errors and not (strict and has_warnings)
    if output_format == "json":
        return json.dumps({"valid": valid, "strict": strict, "target": {"platform": target.platform, "os_major": target.os_major}, "diagnostics": [item.to_dict() for item in diagnostics]}, ensure_ascii=False, indent=2)
    if not diagnostics:
        return "Validation passed."
    lines = []
    for item in diagnostics:
        lines.append(f"{item.severity}: [{item.code}] {item.path or '$'}: {item.message} (evidence: {item.evidence})")
    if valid:
        lines.append("Validation passed with warnings.")
    return "\n".join(lines)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate an Apple Shortcuts plist")
    parser.add_argument("shortcut", type=Path)
    parser.add_argument("--target-platform", choices=("ios", "macos"))
    parser.add_argument("--target-os-major", type=int, choices=(26, 27))
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--strict", action="store_true", help="Fail when warnings are present")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        target = Target.parse(args.target_platform, args.target_os_major)
    except CatalogError as exc:
        target = Target()
        diagnostics = [error("TARGET_INVALID", str(exc), path="$")]
    else:
        try:
            diagnostics = validate_workflow(load_plist(args.shortcut), target)
        except (CatalogError, OSError, ValueError, plistlib.InvalidFileException) as exc:
            diagnostics = [error("PLIST_READ_ERROR", str(exc), path=str(args.shortcut))]
    output = render_diagnostics(diagnostics, target, args.format, args.strict)
    stream = (
        sys.stdout
        if args.format == "json"
        else sys.stderr
        if any(item.severity == "error" for item in diagnostics)
        else sys.stdout
    )
    print(output, file=stream)
    has_errors = any(item.severity == "error" for item in diagnostics)
    has_warnings = any(item.severity == "warning" for item in diagnostics)
    return 1 if has_errors or (args.strict and has_warnings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
