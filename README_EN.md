# Shortcuts Generator — Programmatic Apple Shortcuts Builder

[![macOS](https://img.shields.io/badge/macOS-≥14.0-blue?logo=apple)](https://support.apple.com/shortcuts)
[![Python](https://img.shields.io/badge/Python-≥3.10-blue?logo=python)](https://python.org)

**A code-driven toolkit to create, validate, sign, inspect, and unpack macOS/iOS Apple Shortcuts.**

The toolkit now supports explicit iOS/macOS 26 or 27 targets with layered
diagnostics and a pinned, offline Shortcuts Playground v1.2.1 ToolKit snapshot.
OS 27 support means static authoring and validation; it does not claim local OS
27 import or runtime acceptance.

Stop dragging blocks around. Describe your automation as JSON, generate a `.shortcut` file, sign it with the macOS `shortcuts` CLI, and import it directly to your device.

---

## Table of Contents

- [Why This Tool?](#why-this-tool)
- [Quick Start](#quick-start)
- [Workflow Overview](#workflow-overview)
- [Script Reference](#script-reference)
- [Reference Docs](#reference-docs)
- [JSON Spec Format](#json-spec-format-1)
- [Install as an AI Agent Skill](#install-as-an-ai-agent-skill)
- [Advanced Patterns](#advanced-patterns)
- [FAQ](#faq)

---

## Why This Tool?

| Scenario | Manual Shortcuts.app | Shortcuts Generator |
|----------|---------------------|---------------------|
| Complex workflows | Drag & configure, error-prone | JSON description, version-controlled |
| Batch / repetitive creation | One at a time | Scripted bulk generation |
| Team collaboration | Can't diff | `.shortcut` is diffable |
| Validation | Must run to find out | Static validation catches issues early |
| AI generation | ❌ Can't generate directly | JSON spec → signed file in one step |

### OS 27 evidence boundary

- Action availability, parameters, and enum values come from pinned v63/v78 catalogs.
- All 42 automation trigger variants can be recognized and validated. Nineteen
  generic templates can be generated; 23 require complete user-local picker values.
- Diagnostics distinguish `catalog-only`, `export-sample`, `runtime-verified`,
  and `unverified` evidence.
- Runtime code performs no network fetch, live Shortcuts database read, or
  private Apple framework call.

---

## Install as an AI Agent Skill

This project is designed as an **AI Agent Skill** — it lets Claude Code, Codex, and similar AI agents automatically generate, validate, and sign Apple Shortcuts.

### Installation

Run this command from any project directory:

```bash
npx skills add https://github.com/ikenozhuo/apple-shortcuts-generate-skill.git
```

This fetches the skill definition from GitHub and registers it in your agent environment. Once installed, the agent gains full capability to generate Apple Shortcuts.

### How to Use

After installation, simply describe the Shortcut you want in natural language:

> **Examples**:
> *"Create a shortcut that reminds me to take medicine at 8 AM every day"*
> *"Build an HTML review UI shortcut for web content"*
> *"Unpack this signed.shortcut and show me its structure"*

The agent will automatically:
1. Look up the relevant reference docs
2. Write a JSON spec
3. Generate the `.shortcut` file with `build_shortcut.py`
4. Validate it with `validate_shortcut.py`
5. Sign it with `shortcuts sign` for import


---

## Quick Start

### Prerequisites

- macOS 14.0+ (requires the `shortcuts` CLI)
- Python 3.10+

### Setup

```bash
git clone https://github.com/drewocarr/generate-shortcuts-skill.git
cd generate-shortcuts-skill
```

All dependencies are Python stdlib — no `pip install` or virtual environment needed.

### Minimal Example

Create a shortcut that says "Hello World":

**spec.json**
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

```bash
# 1. Generate the .shortcut file
python3 scripts/build_shortcut.py spec.json --output Hello.shortcut

# 2. Validate
python3 scripts/validate_shortcut.py Hello.shortcut
plutil -lint Hello.shortcut

# 3. Sign (produces an importable file)
shortcuts sign --mode anyone --input Hello.shortcut --output Hello_signed.shortcut
```

Double-click `Hello_signed.shortcut` to import.

---

## Workflow Overview

```
User request → JSON Spec → build_shortcut.py → .shortcut plist
                              ↓
                         validate_shortcut.py ←─── Issues? Back to JSON
                              ↓
                         plutil -lint
                              ↓
                         shortcuts sign → xxx_signed.shortcut → Import into Shortcuts.app
```

Reverse direction for existing signed files:

```
Signed .shortcut → extract_shortcut.py → Plaintext XML plist → Edit → Re-sign
```

---

## Script Reference

| Script | Purpose | Key Features |
|--------|---------|-------------|
| `scripts/build_shortcut.py` | JSON spec → `.shortcut` plist | XML / binary plist, optional inline signing |
| `scripts/validate_shortcut.py` | Static plist validation | 20+ rules: UUID format, variable refs, control flow closure, param structure |
| `scripts/extract_shortcut.py` | Unpack signed `.shortcut` | Handles AEA1 format, extracts plaintext XML |
| `scripts/render_token_template.py` | Render text token templates | Auto-calculates U+FFFC placeholder offsets |
| `scripts/build_localized_menu.py` | Generate multi-language menu specs | Locale key parity validation, stable UUIDs |
| `scripts/lookup_shortcut_catalog.py` | Query actions and triggers | Target-aware parameters, enum cases, and evidence |
| `scripts/verify_vendor_data.py` | Verify pinned data | Checks upstream tag, license, size, and SHA-256 |
| `scripts/link_skill.sh` | Shell helper | Quick-link tool |

### build_shortcut.py

Compiles a JSON spec into the standard Apple Shortcuts plist format (.shortcut).

```bash
# Basic usage
python3 scripts/build_shortcut.py spec.json --output MyShortcut.shortcut

# Generate and sign in one pass
python3 scripts/build_shortcut.py spec.json --output MyShortcut.shortcut --sign

# Specify minimum client version
python3 scripts/build_shortcut.py spec.json --output MyShortcut.shortcut \
  --client-version 3000.0.0
```

### validate_shortcut.py

Checks for common structural errors including:

- ✅ Every action has `WFWorkflowActionIdentifier` and `WFWorkflowActionParameters`
- ✅ UUIDs are uppercase format
- ✅ Variable references (`attachmentsByRange`) point to existing action UUIDs
- ✅ Control flow (Repeat / If / Menu) pairs are closed, `WFControlFlowMode` is integer
- ✅ U+FFFC token string offsets match
- ✅ `choosefromlist` multi-language menu inputs are correct
- ✅ Common parameter typos

```bash
python3 scripts/validate_shortcut.py MyShortcut.shortcut

# Validate an explicit iOS 27 target and emit structured JSON
python3 scripts/validate_shortcut.py MyShortcut.shortcut \
  --target-platform ios --target-os-major 27 --format json

# Make warnings fail in CI
python3 scripts/validate_shortcut.py MyShortcut.shortcut --strict
```

Errors block signing. Unknown third-party actions and insufficient evidence are
warnings by default. Every diagnostic includes `severity`, `code`,
`path`/`action_index`, `message`, and `evidence`.

### extract_shortcut.py

Modern Apple Shortcuts use AEA1 (Apple Encryption Archive 1) signing, which `plutil` can't read directly. This script unpacks and restores plaintext XML.

```bash
python3 scripts/extract_shortcut.py Input.shortcut --output Input_plaintext.plist

# Debug mode: keep intermediate files
python3 scripts/extract_shortcut.py Input.shortcut --output Input_plaintext.plist \
  --keep-workdir debug-dir
```

### render_token_template.py

Processes text templates containing variable placeholders. Converts `{{variable_name}}` to U+FFFC placeholder characters and auto-calculates `attachmentsByRange` offset arrays.

```bash
python3 scripts/render_token_template.py template.json
```

### build_localized_menu.py

Generates stable JSON specs for multi-language menus. Ensures the same logical option maps to the same internal UUID across languages.

```bash
python3 scripts/build_localized_menu.py spec.json --locales zh,en,ja --output menu_spec.json
```

---

## Reference Docs

The `references/` directory contains detailed reverse-engineered documentation of Apple Shortcuts internals:

| File | Content |
|------|---------|
| `actions.md` | `is.workflow.actions.*` identifiers and common parameters |
| `appintents.md` | AppIntents (wrapper and direct identifiers) |
| `parameter-types.md` | Complex dictionaries, attachments, Quantity, Token strings |
| `variables.md` | `OutputUUID`, `OutputName`, `attachmentsByRange`, U+FFFC |
| `control-flow.md` | Repeat, If/Otherwise, Menu grouping |
| `filters.md` | `WFContentItemFilter` payloads |
| `plist-format.md` | Root workflow keys, icon/input/output metadata |
| `examples.md` | Complete working patterns |
| `extraction.md` | Manual extraction and troubleshooting |
| `os27-compatibility.md` | OS 27 targets, catalog lookup, triggers, and evidence |
| `design/linear-review-ui.md` | Linear-style HTML review UI design |
| `patterns/` | Advanced architecture patterns (see below) |

### Advanced Patterns

`references/patterns/` covers production-grade Shortcut architecture:

- **config-shortcut.md** — Separate settings / control panel shortcut
- **main-runtime.md** — Runtime shortcut that reads config, handles inputs, routes work
- **file-storage.md** — File-per-setting and JSON/dictionary persistence
- **update-check.md** — Version check and update prompt flow
- **import-export-reset.md** — Backup, import, export, reset
- **action-extension-input.md** — Share Sheet and no-input fallback design
- **localization.md** — Locale dictionaries, first-run language choice, dynamic menus
- **html-interaction.md** — HTML review pages returning decisions through the clipboard
- **ai-inbox.md** — Durable AI capture, repair, review, write, and reporting flow

Each pattern doc includes complete JSON spec structure and design rationale.

---

## JSON Spec Format

### Basic Structure

```json
{
  "name": "Shortcut Name",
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

### Optional Root Fields

```json
{
  "client_version": "2700.0.4",
  "client_release": "2700.0.4",
  "minimum_client_version": "2700",
  "icon": {
    "glyph": "ShortcutGlyphTypeApple",
    "start_color": "3679C8FF"
  },
  "input_content_item_classes": ["WFContentItem"],
  "output_content_item_classes": ["WFContentItem"],
  "import_questions": [],
  "quick_action_surfaces": [],
  "has_output_fallback": false,
  "has_shortcut_input_variables": false,
  "no_input_behavior": false
}
```

### Target platform and OS 27 automation triggers

Legacy specs without a target remain compatible and emit
`TARGET_UNSPECIFIED`. OS 27-only actions, parameters, and triggers require both
fields. They guide generation and validation and are not emitted into the plist:

```json
{
  "name": "Low Power Mode Changes",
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

See `examples/os27/low-power-trigger.spec.json`. Query an unfamiliar action:

```bash
python3 scripts/lookup_shortcut_catalog.py \
  --identifier is.workflow.actions.additemtolist \
  --target-platform ios --target-os-major 27 --json
```

### Core Rules

1. **Every action needs `id` (→ `WFWorkflowActionIdentifier`) and `params` (→ `WFWorkflowActionParameters`)**
2. **Referenced action UUIDs must be uppercase**, e.g. `11111111-1111-1111-1111-111111111111`
3. **Variable references** use `OutputUUID`, `OutputName`, `Type` inside `attachmentsByRange`
4. **Token strings** use the U+FFFC object replacement character paired with `{offset, length}` range keys
5. **Control flow mode** `WFControlFlowMode` is integer: `0`=start, `1`=middle, `2`=end
6. **Grouping** (Repeat / If / Menu) requires matching `GroupingIdentifier`

---

## Advanced Patterns

### Multi-language Dynamic Menus

Combine `build_localized_menu.py` + `references/patterns/localization.md` to generate:

- Same logical option → same UUID across languages
- Runtime displays the user's preferred language
- `choosefromlist` results match through consistent route values

See `examples/advanced/localized-review/` for a complete walkthrough.

### HTML Review UI

Embed an HTML page via the `showwebpage` action; user actions return decisions through the clipboard. Design doc at `references/design/linear-review-ui.md`, template at `assets/templates/linear-review.html`.

### AI Inbox Workflow

`references/patterns/ai-inbox.md` describes a production-grade "capture-first, classify-later" Shortcut architecture:

1. **Capture** — Share Sheet / shortcut trigger / alarm
2. **AI Classification** — Identify type, extract key info
3. **Repair** — Graceful degradation on parse failures
4. **Review** — HTML review interface
5. **Write** — Multi-app writes (Notes, Reminders, Files…)
6. **Report** — Summarize results

### Config + Runtime Separation

A two-shortcut architecture (Config + Runtime) for a settings system:

- `examples/advanced/config-and-runtime/` provides a minimal buildable skeleton
- Config shortcut manages all user settings
- Runtime shortcut reads config, handles input, routes execution

---

## FAQ

### My generated .shortcut won't import?

```bash
# 1. Check plist structure
plutil -lint MyShortcut.shortcut

# 2. Run full validation
python3 scripts/validate_shortcut.py MyShortcut.shortcut

# 3. Confirm it's signed
head -c 4 MyShortcut.shortcut   # should output AEA1

# 4. Extract and inspect
python3 scripts/extract_shortcut.py MyShortcut.shortcut --output debug.plist
```

### `plutil -lint` passes but import still fails with a format error?

Some sandbox / runtime environments restrict the `shortcuts` CLI. Use separate signing:

```bash
shortcuts sign --mode anyone --input MyShortcut.shortcut --output MyShortcut_signed.shortcut
```

If it fails inside the sandbox, re-run the same sign command outside — no plist changes needed.

### Where do I find action IDs and parameters?

Check `references/actions.md` (legacy `is.workflow.actions.*`) and `references/appintents.md` (AppIntents). For complex parameter types, see `references/parameter-types.md`.

### How do I inspect or annotate an existing shortcut?

Use `extract_shortcut.py` to unpack the signed file to plaintext XML. Edit with any text editor, then re-sign.

---

## Project Structure

```
├── SKILL.md                    # Skill entry point (for Reasonix / Codex Agent)
├── scripts/
│   ├── build_shortcut.py       # JSON → .shortcut compiler
│   ├── build_localized_menu.py # Multi-language menu generator
│   ├── render_token_template.py# Token template renderer
│   ├── validate_shortcut.py    # Structure validator
│   ├── shortcut_catalog.py     # Pinned catalog and target/evidence layer
│   ├── lookup_shortcut_catalog.py # Read-only lookup
│   ├── verify_vendor_data.py   # Vendored-data integrity check
│   ├── extract_shortcut.py     # Signed file extractor
│   └── link_skill.sh           # Shell helper
├── references/
│   ├── actions.md, appintents.md, parameter-types.md ...
│   ├── os27-compatibility.md   # OS 27 compatibility and evidence
│   ├── golden-shortcuts/       # Pinned upstream authoring references
│   ├── patterns/               # Advanced architecture patterns
│   └── design/                 # UI design docs
├── assets/templates/           # HTML / UI templates
├── examples/advanced/          # Buildable complete examples
│   ├── config-and-runtime/
│   └── localized-review/
├── examples/os27/              # Explicit target and automation-trigger example
├── data/shortcuts-playground-v1.2.1/ # Offline catalogs and SHA-256 manifest
├── tests/                      # Standard-library unittest regressions
├── third_party/               # Upstream MIT license and notice
└── agents/
    └── openai.yaml             # AI Agent configuration
```

---

## License

MIT

Pinned Shortcuts Playground v1.2.1 material remains under its MIT License. See
`third_party/SHORTCUTS_PLAYGROUND_NOTICE.md` for copyright, provenance, and the
preserved license location.
