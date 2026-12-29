#!/bin/bash
# All tests that run without the kext. (AddressSanitizer is left out: its runtime crashes on this Mac even for an empty program.)
set -euo pipefail
cd "$(dirname "$0")"
TMP=$(mktemp -d)
trap 'rm -f "$TMP/test"; rmdir "$TMP"' EXIT
for t in test_*.cpp; do
  xcrun -sdk macosx clang++ -std=c++17 -O1 -Wall -Wextra -Werror -fsanitize=undefined -fno-sanitize-recover -I ../NUCFanBridge -I . "$t" -o "$TMP/test"
  echo "$t"; "$TMP/test"
done
for t in test_*.py; do echo "$t"; python3 -B "$t"; done
