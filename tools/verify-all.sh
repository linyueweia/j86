#!/usr/bin/env bash
# 一键跑所有「不需要真实产物 DTB / 镜像」的门禁（建仓后立即可跑）。
# 真实 DTB/镜像门禁在 CI 里跑（需内核树 + 整机产物）。
set -uo pipefail
cd "$(dirname "$0")/.."
FAIL=0
run() {
  echo
  echo "===== $* ====="
  "$@" || FAIL=1
}
run python3 tools/dts-lint.py --selftest
run python3 tools/dts-lint.py \
  patch/kernel/rk35xx-vendor-6.1/dt/rk3568-g68-plus.dts \
  patch/kernel/rk35xx-vendor-6.1/dt/rk3568-g68-plus.dtsi
run python3 tools/board-parity-check.py --selftest
run python3 tools/console-rootfs-gate.py --selftest
run bash -n tools/verify-image-gate.sh
run bash -n extensions/g68-plus-roceos.sh
run sh -c 'sha256sum -c factory/SHA256SUMS'
echo
if [[ "$FAIL" == 0 ]]; then
  echo "==== ✅ 所有本地门禁通过 ===="
  exit 0
else
  echo "==== ❌ 有门禁未通过 ===="
  exit 1
fi
