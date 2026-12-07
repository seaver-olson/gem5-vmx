#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Seaver Olson
set -euo pipefail

demo_dir=$(cd -- "$(dirname -- "$0")" && pwd)
gem5=${GEM5:-"$demo_dir/../build/X86/gem5.opt"}
trace=()
cpus=()
for arg in "$@"; do
    case "$arg" in
        --trace) trace=(--debug-flags=VMX --debug-file=trace.log) ;;
        atomic|timing|o3) cpus+=("$arg") ;;
        -h|--help)
            echo "Usage: $0 [--trace] [atomic|timing|o3 ...]"
            exit 0 ;;
        *) echo "Unknown argument: $arg" >&2; exit 2 ;;
    esac
done
if ((${#cpus[@]} == 0)); then
    cpus=(atomic timing o3)
fi
if [[ ! -x "$gem5" ]]; then
    echo "Build gem5 first: scons build/X86/gem5.opt -j6" >&2
    exit 2
fi
if [[ ! -f "$demo_dir/images/vmlinux" ]]; then
    echo "Build the demo first: $demo_dir/build.sh" >&2
    exit 2
fi
mkdir -p "$demo_dir/logs"
for cpu in "${cpus[@]}"; do
    echo "Running $cpu; raw output: $demo_dir/logs/$cpu.log"
    "$gem5" --outdir="$demo_dir/logs/$cpu" "${trace[@]}" \
        "$demo_dir/config.py" --cpu "$cpu" 2>&1 |
        tee "$demo_dir/logs/$cpu.log"
done
