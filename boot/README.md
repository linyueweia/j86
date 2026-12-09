# G68plus 引导层核对（上电/PCIe 两大高危项）

> 对应 `inextos-adapter` pitfalls 10.1（DDR 固件）与评估报告中「PCIe 拆分 + U-Boot」硬骨头。
> 这两项**静态 DTS 门禁管不到**，必须在拿到真机后按此清单做一次 A/B，结果回填本文件。

## 1. DDR 初始化固件（上电串口/HDMI 全无输出的头号嫌疑）

- 现象：DDR 训练失败发生在串口初始化之前 ⇒ 上电后串口与 HDMI **完全无输出**，
  TF 卡与 eMMC 表现一致，极易误判成"板子死了"。
- 框架 `rockchip64_common.inc` 里 RK3568 的 DDR blob 是**默认值**
  （如 `rk3568_ddr_1560MHz_v1.21.bin`），不一定匹配 G68plus 的实际 DDR 颗粒/频率档位。
- 定位动作（有真机后做，一次性）：
  1. 从 G68plus 真机 eMMC **前 16MiB** 提取实际在跑的 DDR 固件：
     `dd if=/dev/mmcblk0 of=g68-ddr-16MB.bin bs=1M count=16`
  2. 与 `armbian/rkbin` 里 RK3568 的 DDR blob 候选**逐字节比对**（频率档位也要一致）。
  3. 命中的候选在编译前替换框架默认 DDR_BLOB；构建后回读镜像 @0x8800 断言 sha256 命中。
- **禁止**用"构建后把厂商引导件 dd 进镜像"的旧做法（已废弃）。
- 结果回填：把命中的 blob 文件名与 sha256 写进本文件，并在 CI 里固化断言。

## 2. U-Boot PCIe 拆分（开错版本 → 开启即挂死）

原厂 G68plus DTS 逐字注释：

> 注意两条 pcie reset gpio 均与 NSY 不同。这里需要更换 uboot 版本，
> 因为只有支持 PCIe 拆分的才能启动这个，不然开启就挂死。
> 更换版本：https://github.com/Kwiboo/u-boot-rockchip
> 这个 pcie 可能需要打补丁，使用 radxa 版本。

- 风险：`pcie3x1`/`pcie3x2` 是 1+1 两个独立 x1（已在本仓 DTS 加 `rockchip,bifurcation`），
  但 U-Boot 侧若不支持拆分，开机阶段就会挂死，进不了内核。
- 当前 csc 选 `radxa-e25-rk3568_defconfig`（iNextOS 官方 RK3568 路由板同源件）。
- 实机门禁（拿到板子后按顺序验）：
  1. 串口看 u-boot 打点：脚本执行 → 读 p1 → 内核 → DTB → booti，确认不卡在 PCIe 初始化。
  2. 进系统后 `lspci -nn`：应能看到 MT7916（PCIe WiFi）以及所接 NVMe/网卡。
  3. 若开机挂死在 PCIe：换 Kwiboo u-boot-rockchip 的分叉支持版本，或在
     radxa 版 U-Boot 上打 PCIe 拆分补丁，再重跑本门禁。
- 结果回填：最终采用的 U-Boot 源/分支/defconfig 与补丁写进本文件，CI 固化。

## 3. 待实机确认的开放项（不阻塞建仓，但阻塞"完美"）

| 项 | 为什么静态判断不了 | 验收命令 |
|---|---|---|
| MT7916 走哪个 PCIe slot | 三口全开，内核枚举才知实际通道 | `lspci -nn \| grep -i mediatek` |
| RTL8367S 双上行是否满速 | A 现状为私有驱动 `realtek,rtl8367s` + 双 fixed-link，透明交换，Linux 只见 eth0/eth1（非 5 独立口、非 DSA）；待实机确认两条上行各 1Gbps | `ethtool eth0` / `ethtool eth1` / `dmesg \| grep -i rtl8367` |
| MAC 地址是否稳定 | 真件常无 mac-address，换 U-Boot 可能漂移 | `ip link` 重启后比对两次 |
| eth0/eth1 物理口归属（WAN/LAN） | vendor 6.1 `gmac0=fe2a0000`（RGMII→RTL8367S）、`gmac1=fe010000`（SGMII）；本仓按 alias `ethernet0=&gmac0` 把 fe2a0000 钉为 eth0，但哪个 RJ45 口是 WAN 需实机看 | `ip link` + 逐个插网线看 `ethtool eth0/eth1` 的 link detected |
| USB 口速率（USB2/USB3） | 原厂件 `usb_host0_xhci` + `combphy0 okay` 暗示 USB 口可能走 USB3；本仓暂按 `usbdrd_dwc3`(host) + u2phy0_otg(USB2 only) 配，combphy0_us okay 但未挂 USB3 phy | 插 USB3 设备看 `lsusb -t` 的 5000M/480M |
| EEE/LPI | 已在 DTS 双保险关闭（gmac0/gmac1 各加 `snps,eee-disabled` + `eee-broken-1000t`，skill 10.7）；本板是 fixed-link 接 RTL8367S 无独立 PHY 节点，MAC 侧禁用是主手段。用户态不得有 EEE 关闭件（扩展脚本反断言） | `ethtool --show-eee eth0`（确认 EEE off）；`dmesg \| grep -i lpi` 无 LPI 唤醒错误 |
