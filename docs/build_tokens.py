"""
Turns docs/tokens.json (the design tokens, W3C Design Tokens format) into docs/assets/tokens.css.

    python docs/build_tokens.py          # write the CSS
    python docs/build_tokens.py --check  # exit 1 if the CSS is out of date (tests/test_docs.py runs this)

Every token becomes a CSS custom property: color.blue.500 -> --color-blue-500, space.4 -> --space-4. The theme
group holds the semantic colours the page uses (--bg, --text, --accent...): theme.light on :root, theme.dark when
the system is in dark mode (or the page sets data-theme="dark"). A value like {color.gray.0} refers to another
token and becomes var(--color-gray-0).
"""

import json
import re
import sys
from pathlib import Path

DOCS = Path(__file__).resolve().parent
TOKENS = DOCS / "tokens.json"
CSS = DOCS / "assets" / "tokens.css"


def flatten(group, prefix=()):
    for key, value in group.items():
        if key.startswith("$"):
            continue
        if isinstance(value, dict) and "$value" in value:
            yield prefix + (key,), value["$value"]
        elif isinstance(value, dict):
            yield from flatten(value, prefix + (key,))


def css_value(value):
    return re.sub(r"\{([^}]+)\}", lambda m: "var(--" + m.group(1).replace(".", "-") + ")", str(value))


def build():
    tokens = json.loads(TOKENS.read_text("utf-8"))
    themes = tokens.pop("theme")
    lines = ["/* Generated from docs/tokens.json by docs/build_tokens.py. Don't edit by hand. */", "", ":root {"]
    lines += [f"  --{'-'.join(path)}: {css_value(v)};" for path, v in flatten(tokens)]
    lines += [f"  --{'-'.join(path)}: {css_value(v)};" for path, v in flatten(themes["light"])]
    lines += ["  color-scheme: light;", "}", ""]
    dark = [f"  --{'-'.join(path)}: {css_value(v)};" for path, v in flatten(themes["dark"])]
    lines += ["@media (prefers-color-scheme: dark) {", '  :root:not([data-theme="light"]) {']
    lines += ["  " + d for d in dark] + ["    color-scheme: dark;", "  }", "}", ""]
    lines += [':root[data-theme="dark"] {'] + dark + ["  color-scheme: dark;", "}", ""]
    return "\n".join(lines)


def main():
    css = build()
    if "--check" in sys.argv:
        if not CSS.exists() or CSS.read_text("utf-8") != css:
            print("docs/assets/tokens.css is out of date: run python docs/build_tokens.py")
            return 1
        return 0
    CSS.parent.mkdir(exist_ok=True)
    CSS.write_text(css, "utf-8")
    print(f"wrote {CSS.relative_to(DOCS.parent)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
