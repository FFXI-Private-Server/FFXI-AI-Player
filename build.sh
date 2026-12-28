#!/bin/sh
# Builds the path-finding helper against the Detour source the game server already uses.
set -e
cd "$(dirname "$0")"
detour=$(ls -d "${SERVER_DIR:-$HOME/ffxi/baserepo}"/.cpm-cache/recastnavigation/*/Detour | head -1)
g++ -O2 -shared -fPIC -I"$detour/Include" -o aiplayer/libnav.so aiplayer/nav.cpp "$detour"/Source/*.cpp
echo "built aiplayer/libnav.so"
