#!/bin/bash
# Builds the FFmpeg libraries the runtime ships: FFmpeg 9.1, shared, LGPL v2.1 or later, decoders
# and demuxers only, no external codec libraries.
#
#   bash FFMPEG-build-recipe.sh <source dir> <build dir> <install dir>
#
# Source: https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz
#   sha256 1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433
# Tools: MSYS2 CLANG64 (clang, lld, llvm binutils), make, nasm.
#
# What decides the licence: --enable-gpl, --enable-version3 and --enable-nonfree are NOT given, and
# --disable-autodetect keeps every external library out except zlib, which is asked for by name.
# The runtime only decodes (MP3, AAC, H.264, HEVC, plus scaling and resampling), so encoders,
# muxers, filters, devices, programs and network protocols are left out.
set -euo pipefail
src=$(cd "$1" && pwd)
build=$2
prefix=$3
export MSYSTEM=CLANG64
export PATH=/c/msys64/clang64/bin:/c/msys64/usr/bin:$PATH
mkdir -p "$build" "$prefix"
build=$(cd "$build" && pwd)
prefix=$(cd "$prefix" && pwd)
cd "$build"
"$src/configure" \
    --prefix="$prefix" \
    --arch=x86_64 --target-os=mingw32 \
    --cc=clang --cxx=clang++ --ar=llvm-ar --nm=llvm-nm --ranlib=llvm-ranlib --strip=llvm-strip \
    --windres=llvm-windres \
    --enable-shared --disable-static \
    --disable-programs --disable-doc \
    --disable-autodetect --enable-zlib \
    --enable-w32threads --disable-pthreads \
    --disable-avdevice --disable-avfilter \
    --disable-network \
    --disable-encoders --disable-muxers --disable-devices --disable-filters \
    --disable-debug
grep -E '^License:|^#define FFMPEG_LICENSE|^#define FFMPEG_CONFIGURATION' ffbuild/config.log config.h 2>/dev/null || true
make -j"$(nproc)"
make install
echo "installed to $prefix"
ls -la "$prefix/bin"
