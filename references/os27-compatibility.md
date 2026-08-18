# OS 27 Compatibility and Evidence

This Skill ships a pinned, offline compatibility snapshot from Shortcuts
Playground v1.2.1. The snapshot is authoring evidence, not a claim that an
action has been imported and run on this machine.

## Declare the target

OS 27-only actions, parameters, and automation triggers require both fields in
the JSON spec:

```json
{
  "target_platform": "ios",
  "target_os_major": 27
}
```

Supported platforms are `ios` and `macos`; supported major versions are `26`
and `27`. Existing specs without either field keep legacy structural behavior
and receive `TARGET_UNSPECIFIED`. Declaring only one field is an error.

The target fields guide generation and validation. They are not written as
custom keys into the Shortcut plist.

## Look up actions and parameters

Use the bundled lookup before authoring an unfamiliar action:

```bash
python3 scripts/lookup_shortcut_catalog.py \
  --identifier is.workflow.actions.additemtolist \
  --target-platform ios --target-os-major 27 --json

python3 scripts/lookup_shortcut_catalog.py \
  --query "low power" \
  --target-platform ios --target-os-major 27
```

An identifier allowlist proves that the action exists for the selected target.
It does not prove the full plist shape, required picker state, or runtime
behavior. Prefer a documented export sample when parameters are complex.

## Automation triggers

Compact specs may generate only the 19 trigger variants marked
`copyable-with-fresh-uuid` in the pinned exported-sample catalog:

```json
{
  "target_platform": "ios",
  "target_os_major": 27,
  "triggers": [
    {
      "id": "com.apple.shortcuts.WFLowPowerModeTrigger.changes",
      "params": {"WFLowPowerModeType": "both"}
    }
  ],
  "actions": [
    {"id": "is.workflow.actions.nothing", "params": {}}
  ]
}
```

The builder copies the exported generic carrier and generates a new uppercase
`WFTriggerUUID`. Unknown parameter keys and catalog placeholders are rejected.

The other 23 trigger variants need user-local picker values such as apps,
contacts, alarms, Focus modes, locations, networks, files, folders, or drives.
The compact builder refuses them. The validator can inspect a complete
user-exported `WFWorkflowTriggers` payload, but missing or redacted picker values
remain errors. Current External Drive, File Modified, and Folder Changed
exports are lossy carriers and cannot be made import-ready from the root trigger
dictionary alone.

## Diagnostic evidence

- `catalog-only`: static ToolKit action, parameter, or enum metadata.
- `export-sample`: a sanitized exported Shortcut plist shape was observed.
- `runtime-verified`: the rule is backed by an observed runtime failure or
  successful runtime behavior.
- `unverified`: no bundled first-party or exported evidence matched.

Structural corruption, known target mismatches, catalog-backed AppIntent schema
errors, and known runtime failures are errors. Unknown third-party actions and
advisory issues are warnings. `--strict` turns warnings into a non-zero exit for
CI without changing their evidence classification.

## Pinned source and acceptance boundary

- Upstream: `viticci/shortcuts-playground-plugin`, tag `1.2.1`, commit
  `2de03bffe4ce8802e06d184931d9e4ec366a2ef2`.
- Integrity: `data/shortcuts-playground-v1.2.1/manifest.json` and
  `scripts/verify_vendor_data.py`.
- License: `third_party/shortcuts-playground-v1.2.1/LICENSE`.
- Runtime policy: no network fetches, live Shortcuts database reads, or private
  Apple framework calls.
- Local acceptance: catalogs, plist generation, validation, signing, and AEA1
  round trips can be tested locally. OS 27 import/runtime behavior is not locally
  verified until an OS 27 device or Simulator is available.
