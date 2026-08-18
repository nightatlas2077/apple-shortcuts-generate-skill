---
name: shortcuts-generator
description: Generate, validate, sign, inspect, and unpack macOS/iOS Apple Shortcuts. Use when asked to create shortcuts, automate workflows, build .shortcut files, generate Shortcuts plists, build localized dynamic menus or HTML review interfaces, sign shortcuts with the macOS shortcuts CLI, extract plaintext XML from signed AEA1 .shortcut files, or reverse-engineer Shortcuts workflows. Covers WF*Actions, AppIntents, variable references, control flow, filters, plist structure, signing, extraction, dictionary-driven localization, and show-web-page clipboard interaction.
allowed-tools: Write, Bash
---

# macOS Shortcuts Generator

Create importable Apple Shortcuts by generating plist-backed `.shortcut` files, validating them, and signing them with the macOS `shortcuts` CLI. Inspect existing signed shortcuts by extracting their plaintext workflow plist.

## Start by Classifying the Task

- **Create or edit a shortcut**: Build a JSON spec, generate a `.shortcut` plist with `scripts/build_shortcut.py`, validate it with `scripts/validate_shortcut.py`, then run `shortcuts sign` as a separate command if the user wants an importable file.
- **Inspect or unpack a shortcut**: Use `scripts/extract_shortcut.py` for signed `AEA1` files. Use `plutil -convert xml1` directly only when the input is already a raw plist.
- **Look up action details**: Read only the reference file needed for the feature being built.
- **Debug a failed import**: Validate the plist first, then check signing, variable references, and control-flow grouping.

## Create Workflow

1. Translate the user's request into a short action list.
2. Read the smallest relevant reference files:
   - `references/actions.md` for legacy `is.workflow.actions.*` identifiers and common parameters.
   - `references/appintents.md` for AppIntents, including wrapper-based and direct AppIntent identifiers.
   - `references/parameter-types.md` for complex dictionaries, attachments, quantities, and token strings.
   - `references/variables.md` for `OutputUUID`, `OutputName`, `attachmentsByRange`, and U+FFFC placeholders.
   - `references/control-flow.md` for repeat, if/otherwise, and menu grouping.
   - `references/filters.md` for `WFContentItemFilter` payloads.
   - `references/plist-format.md` for root workflow keys and icon/input/output metadata.
   - `references/os27-compatibility.md` for target-gated OS 27 actions,
     parameters, automation triggers, and evidence levels.
   - `references/examples.md` for complete working patterns.
   - `references/patterns/README.md` for complex shortcut architecture patterns learned from production shortcuts.
   - `references/patterns/localization.md` for dictionary-driven UI strings and dynamic localized menus.
   - `references/patterns/html-interaction.md` for `showwebpage` review UI and clipboard return values.
   - `references/patterns/ai-inbox.md` for capture-first AI classification, repair, review, and multi-app writes.
   - `references/design/linear-review-ui.md` for the reusable Linear-inspired review design.
3. Write a compact JSON spec and generate the shortcut:

```bash
python3 scripts/build_shortcut.py spec.json --output MyShortcut.shortcut
```

For OS 27-only capabilities, declare `target_platform` and
`target_os_major` in the spec. Look up unfamiliar actions before authoring:

```bash
python3 scripts/lookup_shortcut_catalog.py \
  --identifier is.workflow.actions.additemtolist \
  --target-platform ios --target-os-major 27 --json
```

4. Validate the generated plist:

```bash
python3 scripts/validate_shortcut.py MyShortcut.shortcut
plutil -lint MyShortcut.shortcut
```

Pass the same explicit target when the spec declares one:

```bash
python3 scripts/validate_shortcut.py MyShortcut.shortcut \
  --target-platform ios --target-os-major 27
```

5. Sign the shortcut when it needs to be imported:

```bash
shortcuts sign --mode anyone --input MyShortcut.shortcut --output MyShortcut_signed.shortcut
```

When running from Codex, call `shortcuts sign` as a separate command after validation so sandbox failures can be retried unsandboxed. If a validated plist gets `The file couldn't be opened because it isn't in the correct format` only inside the sandbox, retry the same `shortcuts sign` command with elevated/unsandboxed execution before changing the plist.

`scripts/build_shortcut.py --sign` remains useful from a normal terminal, but the separate signing command is preferred in agent workflows.

## JSON Spec Format

Use `id` for the action identifier and `params` for `WFWorkflowActionParameters`.

```json
{
  "name": "Hello World",
  "actions": [
    {
      "id": "is.workflow.actions.gettext",
      "params": {
        "UUID": "11111111-1111-1111-1111-111111111111",
        "WFTextActionText": "Hello World"
      }
    }
  ]
}
```

Supported optional root fields:

- `client_version`, `client_release`, `minimum_client_version`
- `icon.glyph`, `icon.start_color`, or full `WFWorkflowIcon*` keys
- `input_content_item_classes`, `output_content_item_classes`, `types`
- `import_questions`, `has_output_fallback`
- `quick_action_surfaces`, `has_shortcut_input_variables`, `no_input_behavior`
- `target_platform` (`ios` or `macos`) together with `target_os_major`
  (`26` or `27`); these guide validation and are not emitted into the plist
- `triggers`: OS 27 compact automation trigger specs with `id` and optional
  `params`

For advanced parameters, put the exact plist-shaped dictionaries in `params`; the builder preserves nested dictionaries, arrays, booleans, numbers, and U+FFFC token strings.

## Core Shortcut Rules

- Every action dictionary needs `WFWorkflowActionIdentifier` and `WFWorkflowActionParameters`; the JSON builder creates these from `id` and `params`.
- Actions that will be referenced later need an uppercase UUID.
- Variable references use `OutputUUID`, `OutputName`, and `Type` inside `attachmentsByRange`.
- Text token strings use the object replacement character U+FFFC at the same positions named by range keys such as `{0, 1}`.
- Generate long HTML/text token strings with `scripts/render_token_template.py`; do not hand-maintain offsets after editing the source.
- `WFControlFlowMode` must be an integer: `0` start, `1` middle, `2` end.
- Every repeat, conditional, or menu group needs matching actions with the same `GroupingIdentifier`.
- `is.workflow.actions.deletephotos` uses the `photos` parameter, not `WFInput`.
- For localized menus, keep stable language codes and internal route values. Build visible menu items from one current-language dictionary and route `choosefromlist` results against the same localized variables.
- Save raw user input before AI or network work. Stop downstream writes after unrecoverable parsing errors.
- Treat `catalog-only`, `export-sample`, and `runtime-verified` as distinct
  evidence levels. An allowlisted identifier does not prove its complete plist
  serialization or runtime behavior.
- OS 27-only actions, parameters, and triggers require an explicit target.
  Existing specs without a target remain compatible but produce
  `TARGET_UNSPECIFIED`.
- Generate only trigger variants marked `copyable-with-fresh-uuid`. For
  triggers requiring user-local picker values, validate a complete user export
  or stop before signing; never ship catalog placeholders.

## Failure Routes

Do not continue to signing or downstream writes while an earlier gate is
failing.

| Trigger | First repair | If it still fails |
| --- | --- | --- |
| Input starts with `AEA1` | Run `scripts/extract_shortcut.py`; never pass the signed container directly to `plutil` | Retry with `--keep-workdir`, inspect the failed certificate, AEA, or Apple Archive stage, and stop without editing the original |
| Input is not `AEA1` and `plutil -lint` fails | Check whether it is HTML, ZIP, an iCloud placeholder, a truncated download, or an unknown container | Report the detected format and request a valid export; do not guess the workflow structure |
| `validate_shortcut.py` reports an action, UUID, token range, or control-flow error | Repair the named action and rerun both validator and `plutil -lint` | Isolate a minimal failing action or compare its plist shape with a verified sample; do not sign an invalid workflow |
| An OS 27 identifier, parameter, or trigger reports `TARGET_REQUIRED` | Add both target fields and pass the same target to the validator | If unavailable on that target, use a supported fallback or request an exported sample; do not relabel the target |
| A trigger reports `TRIGGER_USER_VALUES_REQUIRED` | Obtain a complete user-exported trigger payload or configure the picker manually in Shortcuts | Stop before signing; redacted placeholders and lossy file/folder/drive carriers are not import-ready |
| A Notes lookup returns zero items | Ask for the exact title/account/folder or use an import question bound to the target `WFNote` parameter | Stop before `appendnote`; preserve the captured text and report that no target was resolved |
| A Notes lookup returns multiple items | Add account/folder constraints or let the user select the target note | Stop before writing; never choose the first ambiguous result silently |
| Notes, Reminders, Calendar, Files, or clipboard access is denied | Preserve raw input, explain which permission is missing, and ask the user to grant access | Exit without marking the item processed; do not redirect the write to another app |
| HTML review returns the sentinel, an unknown value, or stale clipboard data | Show a native accept/skip/cancel fallback and validate against the known protocol values | Treat the item as unresolved or skipped; never interpret an unknown value as acceptance |
| `shortcuts sign` says the format is incorrect after both validators pass | Confirm the input is a raw XML/binary plist, convert it with `plutil -convert binary1`, then retry the identical command | If failure occurs only inside a sandbox, retry outside it; otherwise preserve the raw plist and report the CLI error |
| Signing exits successfully but the output is not `AEA1` or cannot be extracted | Reject the signed artifact and keep the validated raw plist | Preserve diagnostics and do not report the file as importable |
| AI JSON parsing and the single repair request both fail | Append the raw response and parser error to the saved source record | Stop all Notes/Reminders/Calendar writes and leave the source pending |

## 🔴 CHECKPOINTS

Pause and obtain explicit user approval only at these boundaries:

- **Before overwriting or deleting an existing user file** outside the task's
  declared output path. Show the exact path and operation.
- **Before a runtime test that writes real data** to Notes, Reminders,
  Calendar, Files, or another external app. State the target entity and test
  value. Structural generation, validation, signing, and extraction do not
  require this checkpoint.
- **Before embedding a secret or account-specific identifier** in a generated
  shortcut. Prefer import questions or user-managed configuration instead.
- **Before opening or running the final shortcut** when that action can trigger
  network requests, messages, purchases, deletions, or downstream writes.

**🛑 STOP:** If approval is declined or unavailable, complete all safe
generation and structural validation, report the unsigned/signed artifact
paths as applicable, and mark runtime verification as not performed. Never
claim behavioral verification from plist inspection alone.

## Do Not Do This

- Do not pass an `AEA1` file directly to `plutil` or assume `aea decrypt`
  returns a plist; use `extract_shortcut.py`.
- Do not sign while either validator fails, or deliver a signed file that
  cannot pass extraction and round-trip validation.
- Do not hand-edit U+FFFC offsets in long HTML or prompts; regenerate them with
  `render_token_template.py`.
- Do not localize a dynamic menu by cloning the workflow or by using static
  `choosefrommenu` branch titles.
- Do not silently choose the first ambiguous Notes, Reminders, Calendar, or
  Files result.
- Do not hardcode real API keys or device-specific entity identifiers in
  examples, logs, or portable shortcuts.
- Do not treat unknown clipboard values, cancelled review pages, or AI parser
  failures as acceptance.
- Do not treat pinned ToolKit metadata or upstream tests as local OS 27 runtime
  acceptance.
- Do not fetch compatibility catalogs at runtime, read the live Shortcuts
  database, or call private Apple frameworks for ordinary authoring discovery.

## Inspect or Extract Existing Shortcuts

Modern signed shortcuts often begin with `AEA1`; `plutil` cannot read them directly. Extract plaintext XML with:

```bash
python3 scripts/extract_shortcut.py Input.shortcut --output Input_plaintext.plist
```

Use `--keep-workdir debug-dir` when debugging certificate, AEA, or Apple Archive steps. If extraction fails, read `references/extraction.md` for the manual workflow and troubleshooting table.

After editing plaintext XML, convert it back to an accepted shortcut format and re-sign it for import:

```bash
shortcuts sign --mode anyone --input edited.shortcut --output edited_signed.shortcut
```

## Script Reference

- `scripts/build_shortcut.py`: Convert JSON spec to XML or binary plist `.shortcut`; optionally sign.
- `scripts/build_localized_menu.py`: Validate locale key parity and generate a dictionary-driven dynamic menu JSON spec.
- `scripts/render_token_template.py`: Replace named template placeholders with U+FFFC and calculate `attachmentsByRange`.
- `scripts/validate_shortcut.py`: Check root structure, action dictionaries, uppercase UUID fields, token ranges, dynamic menu inputs, control-flow closure, integer modes, and common parameter mistakes.
- `scripts/extract_shortcut.py`: Extract signed AEA1 `.shortcut` files to readable XML plist using macOS archive/signing tools.
- `scripts/lookup_shortcut_catalog.py`: Read-only action, parameter, enum, and
  OS 27 automation-trigger lookup by target.
- `scripts/verify_vendor_data.py`: Verify pinned v1.2.1 catalogs, golden XML,
  and the MIT license against the checked-in SHA-256 manifest.

## Complex Shortcut Patterns

When a shortcut is more than a short linear automation, use the pattern docs before writing actions:

- `references/patterns/config-shortcut.md`: Separate settings/control-panel shortcut.
- `references/patterns/main-runtime.md`: Runtime shortcut that reads config, handles inputs, and routes work.
- `references/patterns/file-storage.md`: File-per-setting and JSON/dictionary persistence.
- `references/patterns/update-check.md`: Version check and update prompt flow.
- `references/patterns/import-export-reset.md`: Backup, import, export, and reset flows.
- `references/patterns/action-extension-input.md`: Share Sheet and no-input fallback design.
- `references/patterns/localization.md`: Locale dictionaries, first-run language choice, and dynamic menus.
- `references/patterns/html-interaction.md`: HTML review pages that return a decision through the clipboard.
- `references/patterns/ai-inbox.md`: Durable AI capture, repair, review, write, and reporting flow.

For a minimal buildable suite skeleton, start with `examples/advanced/config-and-runtime/`.
For localized menu and HTML token inputs, start with `examples/advanced/localized-review/`.

## Validation Expectations

For generated shortcuts, run `scripts/validate_shortcut.py` and `plutil -lint` before signing. If the local machine has the `shortcuts` CLI and the user wants an importable file, sign the generated shortcut, confirm the output starts with `AEA1`, extract it again, and validate the extracted plaintext before reporting the signed output path.

```bash
python3 scripts/validate_shortcut.py MyShortcut.shortcut
plutil -lint MyShortcut.shortcut
shortcuts sign --mode anyone --input MyShortcut.shortcut --output MyShortcut_signed.shortcut
xxd -l 4 MyShortcut_signed.shortcut
python3 scripts/extract_shortcut.py MyShortcut_signed.shortcut --output MyShortcut_signed_plaintext.plist
python3 scripts/validate_shortcut.py MyShortcut_signed_plaintext.plist
```

Use `--format json` for structured diagnostics and `--strict` when CI should
fail on warnings. OS 27 validation in this Skill is static until an OS 27
device or Simulator completes import/runtime acceptance.
