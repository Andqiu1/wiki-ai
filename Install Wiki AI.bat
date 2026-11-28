@echo off
rem Double-click to install Wiki AI on Windows: Python and its packages (inside this folder), Ollama, and
rem Wiki AI shortcuts on the desktop and in the Start menu. Then it starts Wiki AI, whose Setup screen
rem downloads the AI model and Wikipedia. Nothing here needs administrator rights.
rem pushd (not cd) also works for a folder on a network share (\\server\...), which cd can't enter
pushd "%~dp0"
call "Start Wiki AI.bat" --install
