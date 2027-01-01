#!/bin/bash
#
# Build NUCFanBridge.kext with Xcode's clang (no Xcode project needed).
#   ./build.sh                 -> build/NUCFanBridge.kext
#   DEPS_DIR=... ./build.sh    use another folder for the dependencies
#
# Needs git. Fetched once into ./deps, headers only (plus libkmod), from github.com/acidanthera:
#   MacKernelSDK, Lilu and VirtualSMC. The two tags should match the Lilu.kext and VirtualSMC.kext in the EFI.
#
set -euo pipefail
cd "$(dirname "$0")"

PRODUCT=NUCFanBridge
BUNDLE_ID=org.nfb.NUCFanBridge
VERSION=1.0.0
LILU_TAG=${LILU_TAG:-1.7.2}
VSMC_TAG=${VSMC_TAG:-1.3.8}

ROOT=$(pwd)
DEPS=${DEPS_DIR:-$ROOT/deps}
SDK=$DEPS/MacKernelSDK
LILU=$DEPS/Lilu/Lilu
VSMC=$DEPS/VirtualSMC
OUT=$ROOT/build
OBJ=$OUT/obj
SRC=$ROOT/$PRODUCT

mkdir -p "$DEPS"
fetch() { [ -d "$DEPS/$1" ] || git clone --quiet --depth 1 ${2:+--branch "$2"} "https://github.com/acidanthera/$1.git" "$DEPS/$1"; }
fetch MacKernelSDK
fetch Lilu "$LILU_TAG"
fetch VirtualSMC "$VSMC_TAG"
[ -f "$LILU/Headers/kern_util.hpp" ] || { echo "Lilu headers not found in $LILU"; exit 1; }
[ -f "$VSMC/VirtualSMCSDK/kern_vsmcapi.hpp" ] || { echo "VirtualSMC headers not found in $VSMC"; exit 1; }
[ -d "$SDK/Headers" ] || { echo "MacKernelSDK not found in $SDK"; exit 1; }
rm -rf "$OUT"; mkdir -p "$OBJ"

COMMON=(
  -arch x86_64 -mmacosx-version-min=10.15
  -mkernel -fapple-kext -nostdinc -fno-builtin -fno-common -fno-stack-protector
  -O2 -g -Wall -Wextra -Werror -Wno-unused-parameter
  -DKERNEL -DKERNEL_PRIVATE -DDRIVER_PRIVATE -DAPPLE -DNeXT -DMODULE_VERSION=$VERSION
  -isystem "$SDK/Headers" -I "$SRC"
)
echo "== compile"
CXX=(xcrun -sdk macosx clang++ -x c++ -std=c++17 -fno-exceptions -fno-rtti "${COMMON[@]}")
"${CXX[@]}" -c "$SRC/$PRODUCT.cpp" -o "$OBJ/$PRODUCT.o"
"${CXX[@]}" -DPRODUCT_NAME=$PRODUCT -isystem "$LILU" -isystem "$VSMC" -c "$SRC/nfb_keys.cpp" -o "$OBJ/nfb_keys.o"
cat > "$OBJ/info.c" <<EOF
#include <mach/mach_types.h>
extern kern_return_t _start(kmod_info_t *, void *);
extern kern_return_t _stop(kmod_info_t *, void *);
__attribute__((visibility("default"))) KMOD_EXPLICIT_DECL(${BUNDLE_ID}, "${VERSION}", _start, _stop)
__private_extern__ kmod_start_func_t *_realmain = 0;
__private_extern__ kmod_stop_func_t *_antimain = 0;
__private_extern__ int _kext_apple_cc = __APPLE_CC__;
EOF
xcrun -sdk macosx clang -x c -std=gnu11 "${COMMON[@]}" -c "$OBJ/info.c" -o "$OBJ/info.o"

echo "== link"
CC_KEXT=$(xcrun -sdk macosx clang -print-resource-dir)/lib/darwin/libclang_rt.cc_kext.a
LINK_EXTRA=(); [ -f "$CC_KEXT" ] && LINK_EXTRA+=("$CC_KEXT")
xcrun -sdk macosx clang++ -arch x86_64 -mmacosx-version-min=10.15 -nostdlib -Xlinker -kext \
  -L "$SDK/Library/x86_64" -lkmodc++ -lkmod ${LINK_EXTRA[@]+"${LINK_EXTRA[@]}"} "$OBJ"/*.o -o "$OBJ/$PRODUCT"

echo "== package"
KEXT=$OUT/$PRODUCT.kext
mkdir -p "$KEXT/Contents/MacOS"
cp "$OBJ/$PRODUCT" "$KEXT/Contents/MacOS/$PRODUCT"
sed "s/__VERSION__/$VERSION/g" "$SRC/Info.plist" > "$KEXT/Contents/Info.plist"
plutil -lint "$KEXT/Contents/Info.plist"
! grep -q __VERSION__ "$KEXT/Contents/Info.plist"
nm -m "$KEXT/Contents/MacOS/$PRODUCT" | grep -q _kmod_info || { echo "kmod entry missing"; exit 1; }
dwarfdump --uuid "$KEXT/Contents/MacOS/$PRODUCT"
echo "OK -> $KEXT"
