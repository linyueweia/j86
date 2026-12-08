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
# 指纹校验：标准口径 = SHA256SUMS 内路径无前缀 + 从 factory 子目录执行（对齐 GG/A588）
run sh -c 'cd factory && sha256sum -c SHA256SUMS'
# CI 静态自证：指纹校验必须是标准口径（SUMS 无前缀 + cd factory 执行），
# 不能退回"从仓库根读 factory/SHA256SUMS"的非标准写法。
run sh -c 'grep -q "cd j86/factory" .github/workflows/build.yml && grep -q "sha256sum -c SHA256SUMS" .github/workflows/build.yml && ! grep -q "sha256sum -c factory/SHA256SUMS" .github/workflows/build.yml'
# CI 静态自证：整机构建必须显式 KERNEL_CONFIGURE=no，否则 Armbian 框架
# interactive_config_ask_kernel_configure() 在无 TTY 的 CI 弹 dialog → exit 43
# （2026-12-08 CI 踩过）。同时确认 BOARD/BRANCH/RELEASE/BUILD_MINIMAL 都在。
run sh -c 'for k in KERNEL_CONFIGURE=no BOARD=g68-plus BRANCH=vendor RELEASE= BUILD_MINIMAL=yes; do grep -q "$k" .github/workflows/build.yml || exit 1; done'
# CI 静态自证：整机构建前必须 docker/setup-qemu-action 注册 binfmt_misc，
# 否则 GitHub-hosted runner 容器无权限挂载 binfmt_misc → exit 1；
# 且镜像门禁必须在补 armbianEnv 后用 --mounts 模式（技能 SOP §6）。
# 2026-12-08 CI 踩过（照抄兄弟仓 GG 的已验证装配）。
run sh -c 'grep -q "docker/setup-qemu-action" .github/workflows/build.yml && grep -q "verify-image-gate.sh --mounts" .github/workflows/build.yml && grep -q "rootdev=UUID" .github/workflows/build.yml'
# CI 静态自证：标准 job 链必须齐全。upstream（框架跟踪）+ roceos（官方在线跟版）
# 是"持续跟上官方"的标准能力，四兄弟仓全有；j86 初版漏掉这两个 job 被用户当场指出。
# 注意：GG/A588 等兄弟仓只有 4 个顶层 job（upstream/roceos/dtb/build），
# 整机 release 是在 build job 末尾内嵌 step（if: success()）发布的，不是独立 job。
# j86 旧版用独立 release job + if: schedule||dispatch，push 构建成功也不发 release（2026-12-08 踩过）。
# 判据对齐 GG：4 个顶层 job + build 内嵌 gh release 发布 step。
run sh -c 'for j in upstream roceos dtb build; do grep -q "^  $j:" .github/workflows/build.yml || exit 1; done'
run sh -c 'grep -q "Publish GitHub Release" .github/workflows/build.yml && grep -q "gh \$R release create" .github/workflows/build.yml && ! grep -q "^  release:" .github/workflows/build.yml'
run sh -c 'grep -q "check-roceos.py" .github/workflows/build.yml && grep -q "roceos-sync.py" .github/workflows/build.yml && grep -q "payload_url" .github/workflows/build.yml'
run sh -c 'grep -q "ROCEOS_PAYLOAD_SHA256" extensions/g68-plus-roceos.sh && grep -q "^version:" official-roceos.txt && grep -q "\"j86\"" tools/roceos-sync.py'
run sh -c 'python3 -c "import re,sys; s=open(\"last-upstream-sha\").read().strip(); sys.exit(0 if re.fullmatch(r\"[0-9a-f]{40}\", s) else 1)"'
echo
if [[ "$FAIL" == 0 ]]; then
  echo "==== ✅ 所有本地门禁通过 ===="
  exit 0
else
  echo "==== ❌ 有门禁未通过 ===="
  exit 1
fi
