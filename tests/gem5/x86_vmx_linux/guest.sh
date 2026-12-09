#!/bin/sh
# Copyright (c) 2026 Seaver Olson, Loyola University Chicago
# SPDX-License-Identifier: BSD-3-Clause
set -eu

test -r /proc/cpuinfo || mount -t proc proc /proc
awk '$2 == "/" && $3 == "ext4" { mounted = 1 } END { exit !mounted }' \
    /proc/mounts
uname -sr
test "$(uname -r)" = 5.4.49
digest=ed46d9be2771ad779b35b358d708140cc8942e36ed07806648123155b41fa665
echo "$digest  /etc/os-release" | sha256sum -c -

# Both boots receive these same bytes. Linux obtains the model name from
# CPUID. Only the monitor supplies this brand on a non-root CPUID exit.
if grep -Eq '^model name[[:space:]]*: gem5 VMX guest[[:space:]]*$' \
    /proc/cpuinfo; then
    echo VMX_GUEST_USERSPACE_OK
else
    echo NATIVE_USERSPACE_OK
fi
/sbin/m5 exit
