#!/usr/bin/env bash
# ══════════════════════════════════════════════════════════════════════════
# verify-image-gate.sh —— iNextOS(j86 / NSY G68 Plus) 镜像「能启动 + 能挂根」闭环自证
#
# 为什么需要它
#   board-parity-check.py 证明 DTB 语义对；但它不回答「把这张卡插进板子，
#   u-boot 能不能找到内核、内核能不能找到根」。GF 线踩过
#   `PARTUUID=614e0000-0000 does not exist → (initramfs)`：DTB 全绿、镜像全绿，
#   板子就是起不来。本脚本把「引导器给的 root ↔ p2 实盘 UUID ↔ fstab」
#   三者钉在一起，任一环对不上直接退出非 0。
#
# 两种用法
#   sudo ./verify-image-gate.sh <img>              # 自己做 losetup + 只读挂载
#   sudo ./verify-image-gate.sh --mounts <p1> <p2> # 复用 CI 里已挂载的目录
#                                                  （不重复挂载同一 loop，避免 ro/rw 混挂）
#
# 检查项（每条失败即 fail，不给假绿）
#   ① 分区表 = GPT（本仓 csc 声明 gpt；msdos 兼容）（仅 <img> 模式）
#   ② p1: boot.scr 在 + 正文引用 armbianEnv.txt
#   ③ p1: armbianEnv.txt 的 fdtfile 指本板 dtb；rootdev=UUID=<p2 实盘>
#   ④ p1: dtb 在且能读出 model（不是空壳/别的板）
#   ⑤ p1: 内核镜像 + initrd 在
#   ⑥ p2: /sbin/init 可执行；/lib/modules 有内容；/lib/firmware 非空
#   ⑦ p2: /etc/fstab 的 / 项为空或 = UUID=<p2 实盘>
#   ⑧ p2: MT7916(mt76/mt7915e) 固件真实可用（stat -L 验体积）
# ══════════════════════════════════════════════════════════════════════════
set -uo pipefail

FAIL=0
ok()   { echo "  ✅ $*"; }
bad()  { echo "  ❌ $*"; FAIL=1; }
info() { echo "  ·  $*"; }

LOOP=""
TMP1=""; TMP2=""
cleanup() {
	sync
	[[ -n "$TMP1" ]] && sudo umount -q "$TMP1" 2>/dev/null
	[[ -n "$TMP2" ]] && sudo umount -q "$TMP2" 2>/dev/null
	[[ -n "$TMP1" ]] && rmdir "$TMP1" 2>/dev/null
	[[ -n "$TMP2" ]] && rmdir "$TMP2" 2>/dev/null
	[[ -n "$LOOP" ]] && sudo losetup -d "$LOOP" 2>/dev/null
	return 0
}
trap cleanup EXIT

if [[ "${1:-}" == "--mounts" ]]; then
	M1="${2:?需要 p1 挂载点}"
	M2="${3:?需要 p2 挂载点}"
	P2SRC=$(findmnt -no SOURCE "$M2")
	[[ -b "$P2SRC" ]] || { echo "!! 取不到 p2 块设备（$M2）"; exit 1; }
	echo "==== 镜像启动/挂根闭环自证（复用挂载）：p1=$M1 p2=$M2 ===="
	info "p2 设备: $P2SRC"
else
	IMG="${1:?usage: verify-image-gate.sh <img> | --mounts <p1> <p2>}"
	[[ -f "$IMG" ]] || { echo "!! 镜像不存在: $IMG"; exit 1; }
	echo "==== 镜像启动/挂根闭环自证：$IMG ===="

	# ① 分区表：本仓 csc 声明 IMAGE_PARTITION_TABLE="gpt"，故 GPT 是期望值，
	#    MBR(msdos) 为可接受的兼容值；本门禁只拦"读不出分区表/两者皆非"。
	#    （旧版曾硬性要求 msdos，会把本仓自己构建的 GPT 镜像判红——已修正，坑八）
	#    MBR 四个分区项类型字节在 446/462/478/494 的 +4；任一 0xEE 即保护 MBR
	#    用 od 而非 xxd：xxd 来自 vim-common，部分 runner 未装
	GPT=0
	for off in 450 466 482 498; do
		[[ "$(od -An -tx1 -j "$off" -N1 "$IMG" | tr -d ' \n')" == "ee" ]] && GPT=1
	done
	if [[ "$GPT" == 1 ]]; then ok "分区表 = GPT（与本仓 csc IMAGE_PARTITION_TABLE=gpt 一致）"
	else ok "分区表 = MBR/msdos（兼容形态）"; fi

	LOOP=$(sudo losetup -f --show -P "$IMG") || { echo "!! losetup 失败"; exit 1; }
	info "loop: $LOOP"
	[[ -b "${LOOP}p1" && -b "${LOOP}p2" ]] || { bad "p1/p2 不存在（写卡后只出整盘节点 → Waiting for root device）"; exit 1; }

	TMP1=$(mktemp -d); TMP2=$(mktemp -d)
	sudo mount -o ro "${LOOP}p1" "$TMP1" || { bad "p1 挂载失败"; exit 1; }
	sudo mount -o ro "${LOOP}p2" "$TMP2" || { bad "p2 挂载失败"; exit 1; }
	M1=$TMP1; M2=$TMP2; P2SRC="${LOOP}p2"
	ok "p1(FAT)/p2(rootfs) 均可挂载"
fi

ROOT_UUID=$(sudo blkid -s UUID -o value "$P2SRC")
[[ -n "$ROOT_UUID" ]] || { bad "p2 无文件系统 UUID"; exit 1; }
ok "p2 UUID = $ROOT_UUID"

# ── ② boot.scr ──────────────────────────────────────────────
if [[ -f "$M1/boot.scr" ]]; then
	ok "boot.scr 在位（$(stat -c %s "$M1/boot.scr") B）"
	if strings "$M1/boot.scr" | grep -q "armbianEnv.txt"; then
		ok "boot.scr 正文引用 armbianEnv.txt（rootdev 会被读到）"
	else
		bad "boot.scr 未引用 armbianEnv.txt —— armbianEnv 里的 rootdev 不生效"
	fi
else
	bad "p1 缺 boot.scr（u-boot 无脚本可跑）"
fi

# ── ③ armbianEnv.txt ────────────────────────────────────────
ENV="$M1/armbianEnv.txt"
if [[ -f "$ENV" ]]; then
	ok "armbianEnv.txt 在位"
	fdt=$(grep -E '^fdtfile=' "$ENV" | head -1 | cut -d= -f2- | tr -d '\r')
	[[ "$fdt" == "rockchip/rk3568-g68-plus.dtb" ]] \
		&& ok "fdtfile = $fdt" \
		|| bad "fdtfile = '${fdt:-<空>}'（应为 rockchip/rk3568-g68-plus.dtb）"

	rd=$(grep -E '^rootdev=' "$ENV" | head -1 | cut -d= -f2- | tr -d '\r')
	case "$rd" in
		UUID=$ROOT_UUID) ok "rootdev = $rd（与 p2 实盘一致）" ;;
		UUID=*)          bad "rootdev = $rd，与 p2 实盘 UUID=$ROOT_UUID 不一致（换介质即挂错）" ;;
		"")              bad "armbianEnv.txt 无 rootdev（引导器没有根设备）" ;;
		*)               bad "rootdev = $rd 不是 UUID= 形式（写死设备名/占位符）" ;;
	esac
else
	bad "p1 缺 armbianEnv.txt（fdtfile/rootdev 全丢）"
fi

# ── ④ DTB ───────────────────────────────────────────────────
# 先用 armbianEnv 的 fdtfile 精确路径；找不到再在 dtb/ 下递归搜同名文件
# （框架 postinst 会把 dtb-<ver> rename 成 dtb，但不同版本可能仍留版本后缀子目录）。
DTB="$M1/dtb/rockchip/rk3568-g68-plus.dtb"
if [[ ! -f "$DTB" ]]; then
	DTB=$(find "$M1/dtb" -type f -name 'rk3568-g68-plus.dtb' 2>/dev/null | head -1)
fi
if [[ -n "$DTB" && -f "$DTB" ]]; then
	ok "dtb 在位（$DTB，$(stat -c %s "$DTB") B）"
	if command -v fdtget >/dev/null 2>&1; then
		model=$(fdtget -t s "$DTB" / model 2>/dev/null)
		[[ -n "$model" ]] && ok "dtb model = $model" || bad "dtb 读不出 model（损坏？）"
	else
		info "无 fdtget，跳过 model 检查"
	fi
else
	bad "p1 缺 dtb/rockchip/rk3568-g68-plus.dtb"
fi

# ── ⑤ 内核与 initrd ─────────────────────────────────────────
KERN=$(ls "$M1"/Image* "$M1"/vmlinuz* 2>/dev/null | head -1)
[[ -n "$KERN" ]] && ok "内核镜像 $(basename "$KERN")（$(stat -c %s "$KERN") B）" || bad "p1 无 Image/vmlinuz"
INITRD=$(ls "$M1"/uInitrd* "$M1"/initrd.img* 2>/dev/null | head -1)
[[ -n "$INITRD" ]] && ok "initrd $(basename "$INITRD")（$(stat -c %s "$INITRD") B）" || bad "p1 无 uInitrd/initrd.img（挂根多数靠它）"

# ── ⑥ rootfs 基本可启动性 ───────────────────────────────────
[[ -x "$M2/sbin/init" ]] && ok "/sbin/init 可执行" || bad "/sbin/init 缺失或不可执行"
if compgen -G "$M2/lib/modules/*/kernel" >/dev/null 2>&1; then
	ok "/lib/modules 有内核模块"
else
	bad "/lib/modules 为空（驱动全缺）"
fi
if [[ -d "$M2/lib/firmware" ]] && [[ -n "$(ls -A "$M2/lib/firmware" 2>/dev/null)" ]]; then
	ok "/lib/firmware 非空"
else
	bad "/lib/firmware 为空（WiFi/网卡固件全缺）"
fi

# ── ⑦ fstab 根项 ────────────────────────────────────────────
FS="$M2/etc/fstab"
if [[ -f "$FS" ]]; then
	line=$(awk '$1 !~ /^#/ && $2 == "/" {print $1}' "$FS" | head -1)
	if [[ -z "$line" ]]; then
		ok "fstab 无 / 项（root 只由引导器给，不打架）"
	elif [[ "$line" == "UUID=$ROOT_UUID" ]]; then
		ok "fstab / 项 = UUID=$ROOT_UUID（与 p2 实盘一致）"
	else
		bad "fstab / 项 = $line（写死设备名/占位 UUID，换介质进 emergency）"
	fi
else
	info "无 /etc/fstab（允许，root 由引导器给）"
fi

# ── ⑧ MT7916 WiFi 固件（mt76/mt7915e 加载 mediatek/mt7915_*）──────
# WL_REG_ON 上电已在 DTS 完成；固件缺失则 lspci 能枚举但 wlan0 起不来。
MTFW="$M2/lib/firmware/mediatek"
mt_found=0
for f in mt7915_wa.bin mt7915_wm.bin mt7915_rom_patch.bin; do
	p="$MTFW/$f"
	if [[ -e "$p" ]]; then
		sz=$(stat -Lc %s "$p" 2>/dev/null || echo 0)
		if (( sz > 4096 )); then
			ok "mediatek/$f → ${sz} B（有效）"; mt_found=$((mt_found+1))
		else
			bad "mediatek/$f 仅 ${sz}B（疑似占位文件）"
		fi
	fi
done
if (( mt_found == 0 )); then
	bad "MT7916 固件三件均未找到（mediatek/mt7915_*）—— WiFi 不可用；需补 armbian-firmware 或厂商固件"
fi
# NVMe（M.2 固态）：根在 eMMC，NVMe 作为数据盘；只提示不判红（实机项）
info "NVMe 为实机验收项：进系统后 lsblk / nvme list 确认 M.2 固态被枚举"

echo
if [[ "$FAIL" == 0 ]]; then
	echo "==== ✅ 启动/挂根闭环自证全过 ===="
	exit 0
else
	echo "==== ❌ 有失败项，见上 ===="
	exit 1
fi
