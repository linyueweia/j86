# Rockchip RK3568 quad core, NSY G68 Plus (AX3000 Router)
# 2xGMAC -> RTL8367S 5-port switch, WiFi6 MT7916 (PCIe), eMMC + SPI-NOR
# iNextOS / rk35xx-vendor-6.1 board config.
BOARD_NAME="NSY G68 Plus"
BOARD_VENDOR="nsy"
BOARDFAMILY="rk35xx"
BOARD_MAINTAINER=""
# KERNEL_TARGET 必须是 vendor：框架的 rk35xx.conf 里只有 BRANCH=vendor 才走
# rk-6.1-rkr5.1 + KERNELPATCHDIR=rk35xx-vendor-6.1（我们的板级 DTS 就在这个 patch 目录）。
# current=mainline 6.18（KERNELPATCHDIR=linux-rockchip64-current），编出的 dtb 包里
# 没有 g68-plus.dtb —— 镜像刷机必挂（2026-12-08 CI 踩过：DTB 快验绿但整机镜像缺 DTB）。
KERNEL_TARGET="vendor"
KERNEL_TEST_TARGET="vendor"
FULL_DESKTOP="yes"
BOOT_LOGO="desktop"
BOOT_FDT_FILE="rockchip/rk3568-g68-plus.dtb"
BOOT_SCENARIO="spl-blobs"
BOOT_SOC="rk3568"
IMAGE_PARTITION_TABLE="gpt"
BOOTFS_TYPE="fat"

# 官方 iNextOS 不装 NetworkManager：NM 会给 LAN 桥端口跑 DHCP 导致 SSH 失联（skill 10.8）
declare -g NETWORKING_STACK="none"

# 网口身份：vendor 6.1 事实 gmac0=fe2a0000, gmac1=fe010000（rk3568.dtsi label）
# 与 DTS eth_order / alias ethernet0=&gmac0 自洽：fe2a0000 → eth0（单一真源）
G68_ETH_ORDER="fe2a0000.ethernet,fe010000.ethernet"

# U-Boot：H68K/RK3568 同源板用 radxa-e25-rk3568_defconfig（iNextOS 官方件，
# 见 config/boards/hinlink-h68k.csc.reference）。PCIe 拆分支持见 boot/README.md 门禁项。
function post_family_config__g68_plus_uboot() {
	display_alert "$BOARD" "G68 Plus: radxa-e25 RK3568 U-Boot / SPL blobs" "info"
	declare -g BOOTCONFIG="radxa-e25-rk3568_defconfig"
}

# 按设备路径钉死 eth0/eth1，期望口序只从 G68_ETH_ORDER 单一变量读（skill 10.8）
function post_family_tweaks__g68_plus_udev_network_interfaces() {
	display_alert "$BOARD" "G68 Plus: renaming interfaces" "info"
	local i=0 iface dev
	mkdir -p "$SDCARD/etc/udev/rules.d/"
	: > "${SDCARD}/etc/udev/rules.d/70-persistent-net.rules"
	IFS=',' read -ra devs <<< "$G68_ETH_ORDER"
	for dev in "${devs[@]}"; do
		iface="eth${i}"
		printf 'SUBSYSTEM=="net", ACTION=="add", KERNELS=="%s", NAME:="%s"\n' \
			"$dev" "$iface" >> "${SDCARD}/etc/udev/rules.d/70-persistent-net.rules"
		i=$((i + 1))
	done
	echo "DEFAULT_INTERFACE=eth0" > "${SDCARD}/root/.default-network"
}
