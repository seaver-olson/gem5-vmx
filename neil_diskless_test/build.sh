#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Seaver Olson
set -euo pipefail

demo_dir=$(cd -- "$(dirname -- "$0")" && pwd)
repo_dir=$(cd -- "$demo_dir/.." && pwd)
export DEMO_BUILD="$demo_dir/build"
kernel_source=${KERNEL_SOURCE:-"$DEMO_BUILD/linux-5.4.49"}
kernel_build="$DEMO_BUILD/kernel"
cc=${CC:-gcc-13}
jobs=${JOBS:-4}

mkdir -p "$DEMO_BUILD" "$demo_dir/images" "$DEMO_BUILD/module"
if [[ ! -f "$kernel_source/Makefile" ]]; then
    if [[ -n ${KERNEL_SOURCE:-} ]]; then
        echo "KERNEL_SOURCE must name a clean Linux 5.4.49 source tree" >&2
        exit 2
    fi
    archive="$DEMO_BUILD/linux-5.4.49.tar.xz"
    curl -fL --retry 3 -o "$archive" \
        https://cdn.kernel.org/pub/linux/kernel/v5.x/linux-5.4.49.tar.xz
    checksum=55d89b636a07240ef57d04e840e9386f5aa18d957999bd077315042c9cd4573c
    echo "$checksum  $archive" | sha256sum -c -
    tar -xJf "$archive" -C "$DEMO_BUILD"
fi
kernel_source=$(cd -- "$kernel_source" && pwd)
export KBUILD_BUILD_TIMESTAMP="2020-06-24 00:00:00 UTC"
export KBUILD_BUILD_USER=neil KBUILD_BUILD_HOST=gem5
export KBUILD_BUILD_VERSION=1
kernel_make=(make -C "$kernel_source" O="$kernel_build" ARCH=x86_64
    CC="$cc" HOSTCC="$cc" WERROR=0 SKIP_STACK_VALIDATION=1)
if [[ ! -f "$kernel_build/.config" ||
      "$demo_dir/kernel.config" -nt "$kernel_build/.config" ]]; then
    "${kernel_make[@]}" KCONFIG_ALLCONFIG="$demo_dir/kernel.config" allnoconfig
fi
# Build the kernel and its symbol table before the matching module. No CRC
# patching: the module and the booted kernel use this very same build tree.
"${kernel_make[@]}" -j"$jobs" vmlinux

"$cc" -static -Os -Wall -Wextra -Werror -I"$repo_dir/include" \
    -o "$DEMO_BUILD/init" "$demo_dir/init.c" \
    "$repo_dir/util/m5/src/abi/x86/m5op.S"
for source in Kbuild vmx_demo.c payload.S; do
    ln -sfn "$demo_dir/$source" "$DEMO_BUILD/module/$source"
done
"${kernel_make[@]}" M="$DEMO_BUILD/module" -j"$jobs" modules
# gen_init_cpio's -t covers directories/devices, not regular file mtimes.
touch -d @0 "$DEMO_BUILD/init" "$DEMO_BUILD/module/neil_vmx.ko"
"$kernel_build/usr/gen_init_cpio" -t 0 "$demo_dir/initramfs.list" |
    gzip -n -9 > "$demo_dir/images/initramfs.cpio.gz"
"$kernel_source/scripts/config" --file "$kernel_build/.config" \
    --set-str INITRAMFS_SOURCE "$demo_dir/images/initramfs.cpio.gz"
"${kernel_make[@]}" olddefconfig
"${kernel_make[@]}" -j"$jobs" bzImage
cp "$kernel_build/arch/x86/boot/bzImage" "$demo_dir/images/bzImage"
cp "$kernel_build/vmlinux" "$demo_dir/images/vmlinux"
cp "$kernel_build/.config" "$demo_dir/images/kernel.config"
(
    cd "$demo_dir/images"
    sha256sum bzImage vmlinux initramfs.cpio.gz > SHA256SUMS
)
echo "Built images/bzImage, images/vmlinux and images/initramfs.cpio.gz"
