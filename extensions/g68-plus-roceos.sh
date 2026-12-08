#!/usr/bin/env bash
# ══════════════════════════════════════════════════════════════════════════
# NSY G68 Plus 板级扩展（iNextOS / rk35xx-vendor-6.1）
#
# 移植自 GG 仓 extensions/a588-roceos.sh 的工程手法（服务启用用直接建链接、
# apt 固件互斥防护、ttyFIQ0 屏蔽、阶段内自证），按 G68plus 硬件改三处：
#   ① WiFi = MT7916（PCIe，mt76/mt7915e 驱动），不是 AP6275P/bcmdhd：
#      固件走 /lib/firmware/mediatek/mt7915*，由 armbian-firmware 提供，
#      不建 bcmdhd 软链；WL_REG_ON 上电在 DTS 的 wireless_wlan 节点完成。
#   ② 网卡全部走 DTS（gmac0/gmac1→RTL8367S + PCIe），无运行时补丁件。
#   ③ roceos 网页后台载荷：CI 的 roceos job 会下官方载荷到
#      ${USERPATCHES_PATH}/overlay/roceos-payload.tar.gz，本扩展按硬编码 pin 校验后安装。
#      保留 optional 兜底（本地构建无载荷时出最小可行镜像并如实告警），绝不伪造载荷/假 sha。
#
# 启用白名单：ENABLE_EXTENSIONS 必须含 g68-plus-roceos（skill 10.5）。
# ══════════════════════════════════════════════════════════════════════════

# 载荷 sha256（必须与 official-roceos.txt 的 payload_sha256 同值，CI 有断言）。
# 由 tools/roceos-sync.py 跟版时自动改写这唯一一行——勿手改。
ROCEOS_PAYLOAD_SHA256="446ccc2565070bc35f027bcee7eb85649cf4eb7f44386a9c4d0465c57473f25c"

function post_post_debootstrap_tweaks__g68_plus_roceos() {
	display_alert "G68 Plus board extension" "$EXTENSION" "info"

	local payload="${USERPATCHES_PATH}/overlay/roceos-payload.tar.gz"
	local stage=""

	# ── roceos 网页后台（有载荷才装，指纹钉死）──────────────
	if [[ -f "$payload" ]]; then
		echo "${ROCEOS_PAYLOAD_SHA256}  ${payload}" | sha256sum -c - || \
			exit_with_error "roceos payload sha256 mismatch (official-roceos.txt 不一致)"
		stage="$(mktemp -d)"
		tar xzf "$payload" -C "$stage"
		for f in opt/roceos/roceos opt/roceos/www/index.html \
			etc/systemd/system/roceos.service etc/nginx/sites-available/roceos.conf \
			etc/nginx/ssl/roceos.key; do
			[[ -e "${stage}/${f}" ]] || exit_with_error "roceos payload missing ${f}"
		done
		mkdir -p "${SDCARD}/opt" "${SDCARD}/storage"
		rm -rf "${SDCARD}/opt/roceos" "${SDCARD}/opt/roceos-ai"
		cp -a "${stage}/opt/roceos" "${stage}/opt/roceos-ai" "${SDCARD}/opt/" 2>/dev/null || true
		mkdir -p "${SDCARD}/opt/roceos/data" "${SDCARD}/opt/roceos/logs"
		chmod +x "${SDCARD}/opt/roceos/roceos" 2>/dev/null || true
		chown -R root:root "${SDCARD}/opt/roceos" "${SDCARD}/storage"

		mkdir -p "${SDCARD}/etc/systemd/system" "${SDCARD}/etc/nginx/ssl" \
			"${SDCARD}/etc/nginx/sites-available" "${SDCARD}/etc/nginx/sites-enabled"
		for s in roceos.service roceos-ai.service roceos-vision.service; do
			[[ -e "${stage}/etc/systemd/system/${s}" ]] || continue
			cp -a "${stage}/etc/systemd/system/${s}" "${SDCARD}/etc/systemd/system/"
			if ! grep -q '^\[Install\]' "${SDCARD}/etc/systemd/system/${s}"; then
				printf '\n[Install]\nWantedBy=multi-user.target\n' >> "${SDCARD}/etc/systemd/system/${s}"
			fi
		done
		[[ -e "${stage}/etc/nginx/sites-available/roceos.conf" ]] && \
			cp -a "${stage}/etc/nginx/sites-available/roceos.conf" "${SDCARD}/etc/nginx/sites-available/"
		[[ -e "${stage}/etc/nginx/ssl/roceos.key" ]] && \
			cp -a "${stage}/etc/nginx/ssl/roceos.key" "${stage}/etc/nginx/ssl/roceos.crt" "${SDCARD}/etc/nginx/ssl/"
		[[ -e "${SDCARD}/etc/nginx/sites-available/roceos.conf" ]] && \
			ln -sf /etc/nginx/sites-available/roceos.conf "${SDCARD}/etc/nginx/sites-enabled/roceos.conf"
		rm -f "${SDCARD}/etc/nginx/sites-enabled/default"
		mkdir -p "${SDCARD}/etc/systemd/system/multi-user.target.wants"
		for s in roceos.service roceos-ai.service roceos-vision.service; do
			[[ -e "${SDCARD}/etc/systemd/system/${s}" ]] || continue
			ln -sf "/etc/systemd/system/${s}" "${SDCARD}/etc/systemd/system/multi-user.target.wants/${s}"
		done
		display_alert "roceos payload installed (payload present)" "$EXTENSION" "info"
	else
		display_alert "No roceos payload; building minimal viable image (no web UI)" "$EXTENSION" "warn"
	fi

	# ── MT7916 WiFi 固件：确认 armbian-firmware 提供 mt7915 固件 ────
	# mt76/mt7915e 加载 /lib/firmware/mediatek/mt7915_{wa.bin,wm.bin,rom.patch}
	# 若缺则由 armbian-firmware 补；不做文件名硬改（firmware-atheros 等oid无关）。
	mkdir -p "${SDCARD}/lib/firmware/mediatek"
	local mt_cnt=0
	for f in mt7915_wa.bin mt7915_wm.bin mt7915_rom_patch.bin; do
		[[ -e "${SDCARD}/lib/firmware/mediatek/$f" ]] && mt_cnt=$((mt_cnt+1))
	done
	if (( mt_cnt == 0 )); then
		display_alert "MT7916 firmware not found in rootfs — WiFi 需构建后补 mediatek 固件" "$EXTENSION" "warn"
	fi

	# ── 防"更新流程删固件"：apt 互斥包禁止 + 同名空壳包（skill 10.6）──
	mkdir -p "${SDCARD}/etc/apt/preferences.d" "${SDCARD}/tmp"
	cat >"${SDCARD}/etc/apt/preferences.d/10-inextos-firmware-conflict" <<-'EOF'
Package: linux-firmware firmware-brcm80211 firmware-ralink firmware-samsung firmware-realtek armbian-firmware-full
Pin: version *
Pin-Priority: -1
EOF
	local name ver sdir
	for name in firmware-atheros firmware-carl9170 firmware-iwlwifi firmware-libertas \
		firmware-mediatek firmware-misc-nonfree firmware-sof-signed firmware-ti-connectivity; do
		case "$name" in
			firmware-sof-signed) ver="2025.01-1" ;;
			*)                   ver="20250410-2" ;;
		esac
		sdir="$(mktemp -d)/${name}"
		mkdir -p "${sdir}/DEBIAN"
		cat >"${sdir}/DEBIAN/control" <<-EOF
		Package: ${name}
		Version: ${ver}+inextos1
		Architecture: all
		Section: kernel
		Priority: optional
		Maintainer: iNextOS G68 Plus <root@localhost>
		Description: Compatibility stub for ${name}
		 Firmware content is provided by armbian-firmware. This stub only
		 satisfies dependency checks from the vendor update flow.
		EOF
		dpkg-deb -b "${sdir}" "${SDCARD}/tmp/stub-${name}.deb" >/dev/null 2>&1 || true
		chroot_sdcard dpkg -i "/tmp/stub-${name}.deb" >/dev/null 2>&1 || true
		rm -rf "$(dirname "$sdir")"
	done
	rm -f "${SDCARD}"/tmp/stub-*.deb

	# ── ttyFIQ0 屏蔽（fiq-debugger okay 会独占 uart2，掩码防御）──────
	mkdir -p "${SDCARD}/etc/systemd/system"
	ln -sf /dev/null "${SDCARD}/etc/systemd/system/serial-getty@ttyFIQ0.service"

	# ── 阶段内自证（fail=0 才通过）────────────────────────────────
	local fail=0
	[[ -f "${SDCARD}/etc/apt/preferences.d/10-inextos-firmware-conflict" ]] || \
		{ display_alert "missing apt pin" "$EXTENSION" "err"; fail=1; }
	grep -q '^Pin-Priority: -1' "${SDCARD}/etc/apt/preferences.d/10-inextos-firmware-conflict" || \
		{ display_alert "apt pin priority wrong" "$EXTENSION" "err"; fail=1; }
	[[ -L "${SDCARD}/etc/systemd/system/serial-getty@ttyFIQ0.service" ]] || \
		{ display_alert "ttyFIQ0 getty not masked" "$EXTENSION" "err"; fail=1; }
	[[ -f "${SDCARD}/etc/udev/rules.d/70-persistent-net.rules" ]] || \
		{ display_alert "net udev rules missing" "$EXTENSION" "err"; fail=1; }
	grep -q 'fe010000.ethernet' "${SDCARD}/etc/udev/rules.d/70-persistent-net.rules" || \
		{ display_alert "net udev rules wrong" "$EXTENSION" "err"; fail=1; }
	# EEE 反断言：EEE/LPI 已在 DTS 侧关闭（snps,eee-disabled + eee-broken-1000t），
	# 不得靠用户态脚本关闭（skill 10.7：用户态脚本不可靠且与官方口径不符）。
	# 判据只查【构建注入源】userpatches/overlay 里我们自己塞进去的散文件，
	# 且用内容匹配（真执行 ethtool 关 EEE 才算）；不可全盘扫 ${SDCARD}/etc ——
	# Debian/Armbian 自带 ethtool 的 completion/man 等文件会被 -iname '*ethtool*'
	# 命中，把系统件误判成关闭件（2026-12-08 CI exit 43 的根因，GG 已验证扩展无此误判）。
	local eee_offenders=""
	if [[ -d "${USERPATCHES_PATH}/overlay" ]]; then
		while IFS= read -r -d '' f; do
			grep -qIE 'ethtool[[:space:]].*(--set-eee|-s[[:space:]].*eee|eee[[:space:]]+off)' "$f" 2>/dev/null \
				&& eee_offenders+="$(basename "$f") "
		done < <(find "${USERPATCHES_PATH}/overlay" -type f ! -name 'roceos-payload.tar.gz' -print0 2>/dev/null)
	fi
	if [[ -n "$eee_offenders" ]]; then
		display_alert "用户态 EEE 关闭件存在（应由 DTS 关闭）: ${eee_offenders}" "$EXTENSION" "err"; fail=1
	fi
	[[ $fail == 0 ]] || exit_with_error "g68-plus roceos customization self-check failed"
	rm -rf "$stage"

	display_alert "G68 Plus board extension done" "$EXTENSION" "info"
	return 0
}

function pre_umount_final_image__g68_plus_roceos() {
	# 框架收尾会重建 ttyFIQ0 getty，最终态再 mask 一次（GG 同款）
	mkdir -p "${SDCARD}/etc/systemd/system"
	ln -sf /dev/null "${SDCARD}/etc/systemd/system/serial-getty@ttyFIQ0.service"
	[[ -L "${SDCARD}/etc/systemd/system/serial-getty@ttyFIQ0.service" ]] || \
		exit_with_error "ttyFIQ0 mask missing after final pass"
	[[ "$(readlink "${SDCARD}/etc/systemd/system/serial-getty@ttyFIQ0.service")" == "/dev/null" ]] || \
		exit_with_error "ttyFIQ0 mask does not point to /dev/null"
	return 0
}
