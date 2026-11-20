#!/bin/bash
# Double-click to install Wiki AI on a Mac: Python and its packages (inside this folder), Ollama, and a
# "Wiki AI" app in your Applications folder. Then it starts Wiki AI, whose Setup screen downloads the
# AI model and Wikipedia. Nothing here asks for an administrator password.
cd "$(dirname "$0")" || exit 1
exec /bin/bash "./Start Wiki AI.command" --install "$@"
