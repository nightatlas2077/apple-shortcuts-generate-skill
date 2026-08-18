from __future__ import annotations

import hashlib
import importlib.util
import json
import plistlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from build_shortcut import build_workflow
from shortcut_catalog import CatalogError, ShortcutCatalog, Target
from validate_shortcut import validate_workflow


def action(identifier: str, params: dict | None = None) -> dict:
    return {
        "WFWorkflowActionIdentifier": identifier,
        "WFWorkflowActionParameters": params or {},
    }


def workflow(*actions: dict) -> dict:
    return {"WFWorkflowActions": list(actions)}


def codes(diagnostics) -> set[str]:
    return {item.code for item in diagnostics}


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = ShortcutCatalog()

    def test_pinned_catalog_counts(self) -> None:
        self.assertEqual(1794 + 4, len(self.catalog.baseline_ids))
        self.assertEqual(2731 + 4, len(self.catalog.macos27_ids))
        self.assertEqual(1206 + 4, len(self.catalog.ios27_ids))
        parameters = self.catalog.parameter_payload["tools"]
        self.assertEqual(2585, len(parameters))
        self.assertEqual(
            8087,
            sum(len(entry.get("parameters", [])) for entry in parameters.values()),
        )
        self.assertEqual(2180, len(self.catalog.enum_payload["types"]))
        self.assertEqual(42, len(self.catalog.trigger_samples))

    def test_manifest_hashes_match(self) -> None:
        manifest = json.loads(
            (self.catalog.directory / "manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual("1.2.1", manifest["upstream"]["tag"])
        self.assertEqual(
            "2de03bffe4ce8802e06d184931d9e4ec366a2ef2",
            manifest["upstream"]["commit"],
        )
        for entry in manifest["files"]:
            path = ROOT / entry["path"]
            self.assertEqual(entry["bytes"], path.stat().st_size, entry["path"])
            self.assertEqual(
                entry["sha256"], hashlib.sha256(path.read_bytes()).hexdigest(), entry["path"]
            )

    def test_target_parser_requires_pair(self) -> None:
        with self.assertRaises(CatalogError):
            Target.parse("ios", None)
        with self.assertRaises(CatalogError):
            Target.parse(None, 27)

    def test_platform_specific_action_gating(self) -> None:
        ios_only = next(iter(self.catalog.ios27_ids - self.catalog.macos27_ids))
        mac_only = next(iter(self.catalog.macos27_ids - self.catalog.ios27_ids))
        self.assertEqual(
            "available",
            self.catalog.action_availability(ios_only, Target("ios", 27))[0],
        )
        self.assertEqual(
            "incompatible",
            self.catalog.action_availability(ios_only, Target("macos", 27))[0],
        )
        self.assertEqual(
            "available",
            self.catalog.action_availability(mac_only, Target("macos", 27))[0],
        )

    def test_trigger_catalog_has_19_copyable_and_23_user_value_entries(self) -> None:
        statuses = [entry.get("templateStatus") for entry in self.catalog.trigger_samples.values()]
        self.assertEqual(19, statuses.count("copyable-with-fresh-uuid"))
        self.assertEqual(23, statuses.count("requires-user-values"))

    def test_all_copyable_triggers_build_with_fresh_uuids(self) -> None:
        uuids = set()
        for identifier, entry in self.catalog.trigger_samples.items():
            if entry.get("templateStatus") != "copyable-with-fresh-uuid":
                continue
            platforms = entry.get("platforms", [])
            platform = "ios" if any(value.startswith("iOS") for value in platforms) else "macos"
            built = self.catalog.build_trigger(identifier, None, Target(platform, 27))
            trigger_uuid = built["WFTriggerUUID"]
            self.assertRegex(
                trigger_uuid,
                r"^[0-9A-F]{8}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{12}$",
            )
            self.assertNotIn(trigger_uuid, uuids)
            uuids.add(trigger_uuid)
            self.assertNotIn("$placeholder", json.dumps(built))

    def test_all_user_value_triggers_are_blocked_by_compact_builder(self) -> None:
        for identifier, entry in self.catalog.trigger_samples.items():
            if entry.get("templateStatus") != "requires-user-values":
                continue
            platforms = entry.get("platforms", [])
            platform = "ios" if any(value.startswith("iOS") for value in platforms) else "macos"
            with self.assertRaises(CatalogError, msg=identifier):
                self.catalog.build_trigger(identifier, None, Target(platform, 27))


class BuilderTests(unittest.TestCase):
    def test_legacy_spec_still_builds_without_target_metadata_in_plist(self) -> None:
        built = build_workflow(
            {"name": "Legacy", "actions": [{"id": "is.workflow.actions.gettext", "params": {"WFTextActionText": "Hi"}}]}
        )
        self.assertNotIn("target_platform", built)
        self.assertNotIn("target_os_major", built)
        self.assertNotIn("WFWorkflowTriggers", built)

    def test_trigger_spec_builds_root_workflow_trigger(self) -> None:
        built = build_workflow(
            {
                "name": "Low Power",
                "target_platform": "ios",
                "target_os_major": 27,
                "triggers": [
                    {
                        "id": "com.apple.shortcuts.WFLowPowerModeTrigger.changes",
                        "params": {"WFLowPowerModeType": "both"},
                    }
                ],
                "actions": [{"id": "is.workflow.actions.nothing", "params": {}}],
            }
        )
        self.assertEqual(1, len(built["WFWorkflowTriggers"]))
        self.assertEqual(
            "WFLowPowerModeTrigger",
            built["WFWorkflowTriggers"][0]["WFTriggerIdentifier"],
        )
        plistlib.dumps(built)

    def test_trigger_spec_requires_os27_target(self) -> None:
        with self.assertRaises(CatalogError):
            build_workflow(
                {
                    "actions": [],
                    "triggers": [
                        {"id": "com.apple.shortcuts.WFLowPowerModeTrigger.changes"}
                    ],
                }
            )


class ValidatorTests(unittest.TestCase):
    def test_legacy_target_is_warning_not_error(self) -> None:
        diagnostics = validate_workflow(workflow(action("is.workflow.actions.gettext")))
        self.assertIn("TARGET_UNSPECIFIED", codes(diagnostics))
        self.assertFalse(any(item.severity == "error" for item in diagnostics))

    def test_os27_action_requires_explicit_target(self) -> None:
        diagnostics = validate_workflow(workflow(action("is.workflow.actions.additemtolist")))
        self.assertIn("ACTION_TARGET_INCOMPATIBLE", codes(diagnostics))

    def test_os26_rejects_os27_action_and_parameter(self) -> None:
        target = Target("ios", 26)
        diagnostics = validate_workflow(
            workflow(
                action("is.workflow.actions.additemtolist"),
                action("is.workflow.actions.askllm", {"WFAllowWebSearch": True}),
            ),
            target,
        )
        self.assertIn("ACTION_TARGET_INCOMPATIBLE", codes(diagnostics))
        self.assertIn("PARAMETER_OS_INCOMPATIBLE", codes(diagnostics))

    def test_unknown_third_party_action_is_warning(self) -> None:
        diagnostics = validate_workflow(
            workflow(action("com.example.Widget.DoThingIntent")), Target("ios", 27)
        )
        self.assertIn("THIRD_PARTY_ACTION_UNVERIFIED", codes(diagnostics))
        self.assertFalse(any(item.severity == "error" for item in diagnostics))

    def test_enum_and_boolean_values_are_validated(self) -> None:
        enum_diagnostics = validate_workflow(
            workflow(
                action(
                    "is.workflow.actions.additemtolist",
                    {"WFInsertPosition": "Somewhere"},
                )
            ),
            Target("ios", 27),
        )
        self.assertIn("PARAMETER_ENUM_INVALID", codes(enum_diagnostics))
        boolean_diagnostics = validate_workflow(
            workflow(
                action(
                    "com.apple.mobilenotes.SharingExtension",
                    {"interpretAsMarkdown": "yes"},
                )
            ),
            Target("macos", 27),
        )
        self.assertIn("PARAMETER_BOOLEAN_INVALID", codes(boolean_diagnostics))

    def test_parameter_schema_is_filtered_by_platform(self) -> None:
        diagnostics = validate_workflow(
            workflow(
                action(
                    "com.apple.TVRemoteUIService.LaunchApplicationIntent",
                    {"device": "living-room"},
                )
            ),
            Target("macos", 27),
        )
        self.assertIn("APPINTENT_PARAMETER_UNKNOWN", codes(diagnostics))

    def test_utf16_token_offsets_accept_emoji_before_placeholder(self) -> None:
        token = {
            "WFSerializationType": "WFTextTokenString",
            "Value": {
                "string": "😀\ufffc",
                "attachmentsByRange": {
                    "{2, 1}": {"Type": "Variable", "VariableName": "Value"}
                },
            },
        }
        diagnostics = validate_workflow(
            workflow(action("is.workflow.actions.gettext", {"WFTextActionText": token})),
            Target("ios", 26),
        )
        self.assertFalse(any(item.code.startswith("TOKEN_") for item in diagnostics))

    def test_optional_root_fields_and_implicit_choose_input_are_valid(self) -> None:
        diagnostics = validate_workflow(
            workflow(action("is.workflow.actions.choosefromlist")), Target("ios", 26)
        )
        self.assertNotIn("CHOOSE_LIST_INPUT_INVALID", codes(diagnostics))
        self.assertNotIn("ACTIONS_ROOT_INVALID", codes(diagnostics))

    def test_show_result_attachment_and_custom_date_regressions(self) -> None:
        attachment = {
            "WFSerializationType": "WFTextTokenAttachment",
            "Value": {"Type": "Variable", "VariableName": "Result"},
        }
        diagnostics = validate_workflow(
            workflow(
                action("is.workflow.actions.showresult", {"Text": attachment}),
                action(
                    "is.workflow.actions.format.date",
                    {"WFDateFormat": "Custom", "WFDateFormatString": "yyyyMMdd"},
                ),
            ),
            Target("ios", 26),
        )
        self.assertIn("SHOW_RESULT_TOKEN_ATTACHMENT", codes(diagnostics))
        self.assertIn("DATE_FORMAT_KEY_INVALID", codes(diagnostics))
        self.assertIn("DATE_FORMAT_PATTERN_MISSING", codes(diagnostics))

    def test_otherwise_if_is_os27_only(self) -> None:
        group = "11111111-2222-4333-8444-555555555555"
        conditional = workflow(
            action(
                "is.workflow.actions.conditional",
                {"GroupingIdentifier": group, "WFControlFlowMode": 0},
            ),
            action(
                "is.workflow.actions.conditional",
                {
                    "GroupingIdentifier": group,
                    "WFControlFlowMode": 1,
                    "WFCondition": 4,
                    "WFConditionalActionString": "value",
                },
            ),
            action(
                "is.workflow.actions.conditional",
                {"GroupingIdentifier": group, "WFControlFlowMode": 2},
            ),
        )
        self.assertIn(
            "OTHERWISE_IF_TARGET",
            codes(validate_workflow(conditional, Target("macos", 26))),
        )
        self.assertNotIn(
            "OTHERWISE_IF_TARGET",
            codes(validate_workflow(conditional, Target("macos", 27))),
        )

    def test_bare_user_value_trigger_is_rejected(self) -> None:
        raw = {
            "WFWorkflowActions": [],
            "WFWorkflowTriggers": [
                {
                    "WFTriggerIdentifier": "WFDiskMountTrigger",
                    "WFTriggerSerializedParameters": {},
                    "WFTriggerUUID": "11111111-2222-4333-8444-555555555555",
                }
            ],
        }
        diagnostics = validate_workflow(raw, Target("macos", 27))
        self.assertIn("TRIGGER_USER_VALUES_REQUIRED", codes(diagnostics))

    def test_all_generated_trigger_templates_validate(self) -> None:
        catalog = ShortcutCatalog()
        for identifier, entry in catalog.trigger_samples.items():
            if entry.get("templateStatus") != "copyable-with-fresh-uuid":
                continue
            platforms = entry.get("platforms", [])
            platform = "ios" if any(value.startswith("iOS") for value in platforms) else "macos"
            raw = {
                "WFWorkflowActions": [],
                "WFWorkflowTriggers": [
                    catalog.build_trigger(identifier, None, Target(platform, 27))
                ],
            }
            diagnostics = validate_workflow(raw, Target(platform, 27))
            self.assertFalse(
                any(item.severity == "error" for item in diagnostics),
                f"{identifier}: {diagnostics}",
            )

    def test_os27_action_specific_runtime_rules(self) -> None:
        diagnostics = validate_workflow(
            workflow(
                action(
                    "is.workflow.actions.getonscreencontext",
                    {
                        "WFOnScreenContextScope": "Everywhere",
                        "WFOnScreenContextLimitEnabled": True,
                        "WFOnScreenContextLimit": 0,
                    },
                ),
                action(
                    "is.workflow.actions.filter.vpns",
                    {
                        "WFContentItemSortProperty": "Latency",
                        "WFContentItemLimitEnabled": True,
                        "WFContentItemLimitNumber": 0,
                    },
                ),
                action(
                    "is.workflow.actions.vpn.set",
                    {"WFVPNOperation": "Start"},
                ),
                action(
                    "com.apple.Safari.CreateNewTabGroup",
                    {"contents": ""},
                ),
                action(
                    "is.workflow.actions.getdistance",
                    {
                        "WFGetDirectionsActionMode": "Flying",
                        "WFAvoidTolls": "yes",
                    },
                ),
            ),
            Target("macos", 27),
        )
        expected = {
            "ON_SCREEN_SCOPE_INVALID",
            "ON_SCREEN_LIMIT_INVALID",
            "VPN_SORT_INVALID",
            "VPN_LIMIT_INVALID",
            "VPN_OPERATION_INVALID",
            "VPN_TARGET_MISSING",
            "TAB_GROUP_CONTENTS_EMPTY",
            "ROUTE_MODE_INVALID",
            "ROUTE_OPTION_BOOLEAN",
        }
        self.assertTrue(expected.issubset(codes(diagnostics)), diagnostics)

    def test_store_content_requires_exported_token_shape(self) -> None:
        source_uuid = "11111111-2222-4333-8444-555555555555"
        valid_input = {
            "WFSerializationType": "WFTextTokenString",
            "Value": {
                "string": "\ufffc",
                "attachmentsByRange": {
                    "{0, 1}": {
                        "Type": "ActionOutput",
                        "OutputUUID": source_uuid,
                        "OutputName": "Text",
                    }
                },
            },
        }
        valid = validate_workflow(
            workflow(
                action("is.workflow.actions.gettext", {"UUID": source_uuid}),
                action(
                    "is.workflow.actions.setstoredcontent",
                    {"WFStoredContentKey": "inbox", "WFInput": valid_input},
                ),
            ),
            Target("ios", 27),
        )
        self.assertNotIn("STORED_CONTENT_INPUT_SERIALIZATION", codes(valid))
        broken = validate_workflow(
            workflow(
                action(
                    "is.workflow.actions.setstoredcontent",
                    {"WFStoredContentKey": "", "WFInput": {"WFSerializationType": "WFTextTokenAttachment"}},
                )
            ),
            Target("ios", 27),
        )
        self.assertIn("STORED_CONTENT_KEY_MISSING", codes(broken))
        self.assertIn("STORED_CONTENT_INPUT_SERIALIZATION", codes(broken))

    def test_reassigned_list_contains_is_rejected_on_os27(self) -> None:
        list_uuid = "11111111-2222-4333-8444-555555555555"
        add_uuid = "22222222-3333-4444-8555-666666666666"

        def output(output_uuid: str) -> dict:
            return {
                "WFSerializationType": "WFTextTokenAttachment",
                "Value": {"Type": "ActionOutput", "OutputUUID": output_uuid},
            }

        def variable(name: str) -> dict:
            return {
                "WFSerializationType": "WFTextTokenAttachment",
                "Value": {"Type": "Variable", "VariableName": name},
            }

        diagnostics = validate_workflow(
            workflow(
                action("is.workflow.actions.list", {"UUID": list_uuid}),
                action(
                    "is.workflow.actions.setvariable",
                    {"WFVariableName": "Fruit List", "WFInput": output(list_uuid)},
                ),
                action(
                    "is.workflow.actions.additemtolist",
                    {"UUID": add_uuid, "WFListVariable": variable("Fruit List")},
                ),
                action(
                    "is.workflow.actions.setvariable",
                    {"WFVariableName": "Fruit List", "WFInput": output(add_uuid)},
                ),
                action(
                    "is.workflow.actions.conditional",
                    {
                        "GroupingIdentifier": "33333333-4444-4555-8666-777777777777",
                        "WFControlFlowMode": 0,
                        "WFCondition": 99,
                        "WFInput": {"Type": "Variable", "Variable": variable("Fruit List")},
                        "WFConditionalActionString": "Orange",
                    },
                ),
                action(
                    "is.workflow.actions.conditional",
                    {
                        "GroupingIdentifier": "33333333-4444-4555-8666-777777777777",
                        "WFControlFlowMode": 2,
                    },
                ),
            ),
            Target("macos", 27),
        )
        self.assertIn("LIST_CONTAINS_REASSIGNED_VARIABLE", codes(diagnostics))

    def test_json_cli_and_strict_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.shortcut"
            path.write_bytes(plistlib.dumps(workflow(action("is.workflow.actions.gettext"))))
            normal = subprocess.run(
                [sys.executable, str(SCRIPTS / "validate_shortcut.py"), str(path), "--format", "json"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(0, normal.returncode, normal.stderr)
            payload = json.loads(normal.stdout)
            self.assertTrue(payload["valid"])
            self.assertEqual(
                {"severity", "code", "message", "evidence", "path", "action_index"},
                set(payload["diagnostics"][0]),
            )
            strict = subprocess.run(
                [sys.executable, str(SCRIPTS / "validate_shortcut.py"), str(path), "--strict"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(1, strict.returncode)

            invalid_target = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS / "validate_shortcut.py"),
                    str(path),
                    "--target-platform",
                    "ios",
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(1, invalid_target.returncode)
            invalid_payload = json.loads(invalid_target.stdout)
            self.assertEqual(
                "TARGET_INVALID", invalid_payload["diagnostics"][0]["code"]
            )


class GoldenReferenceTests(unittest.TestCase):
    def test_all_pinned_golden_shortcuts_are_parseable_plists(self) -> None:
        index_path = ROOT / "references/golden-shortcuts/index.jsonl"
        rows = [json.loads(line) for line in index_path.read_text().splitlines() if line]
        self.assertEqual(19, len(rows))
        for row in rows:
            path = ROOT / "references/golden-shortcuts" / Path(row["xml"]).relative_to("golden-shortcuts")
            with path.open("rb") as handle:
                payload = plistlib.load(handle)
            self.assertIsInstance(payload.get("WFWorkflowActions"), list, path.name)


if __name__ == "__main__":
    unittest.main()
