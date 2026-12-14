---
name: antigravity-pet
description: >-
  Manage, launch, switch skins (草芽 / 小布丁), or demo the Antigravity Pet
  desktop pet plugin on Windows. Use when the user asks to open/restart the
  desktop pet, switch skins, change its idle pose, or check live model quotas.
---

# Antigravity Pet (`/antigravity-pet`)

Use the bundled `antigravity-pet_companion` MCP tools (`pet_status`, `pet_control`) —
or run `scripts/pet_app.py` via `pythonw` — to manage the desktop pet:

1. **Check status / launch**: Call `pet_status`.
2. **Switch pet skin**: Call `pet_control` with `action: "set_skin"` and
   `skin: "sprout"` (草芽) or `skin: "golden_cat"` (小布丁).
3. **Preview multi-session bubbles & completion chime**: Call `pet_control` with
   `action: "demo"`.
4. **Show live 4-ring model quota gauges**: Call `pet_control` with
   `action: "show_quota"`.
