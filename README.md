# J86 —— 农商云 NSY G68 Plus（RK3568）的 iNextOS 板级适配仓库

本仓把 `jjm2473/armbian-easepi`（`easepi-v26.02`）整机构建框架适配到 **农商云 G68 Plus**
（`NSY-G68 AX3000 Router`，RK3568，5 口千兆 + WiFi6 MT7916 + M.2 NVMe + eMMC），
产物是完整的 iNextOS 镜像。

> **_status：建仓 + DTS 层 + 门禁已就绪；整机镜像与实机验收待跑。_
> "完美适配"是逐项验收的结果，不是建仓即达成——见下方「待实机确认」。

## 与 GG/GF 仓的边界（两套系统 / 不同板，禁止互抄内核属性）

| | **J86（本仓）** | GG | GF |
|---|---|---|---|
| 板 | 农商云 G68 Plus | 定昌 DC-A588 | 定昌 DC-A588 |
| SoC | **RK3568** | RK3588 | RK3588 |
| 系统 | **iNextOS**（整机构建） | iNextOS（整机构建） | 飞牛 fnOS（基镜像替换） |
| 内核 | `rk35xx-vendor` **6.1** | `rk35xx-vendor` 6.1 | `unifreq/linux-6.18.y` |
| 网口 | 双 GMAC → **RTL8367S 5 口交换** | 双千兆 + PCIe RTL8111 | 同 GG |
| WiFi | **MT7916（PCIe, mt76）** | AP6275P（PCIe, bcmdhd） | 关闭 |
| 根存储 | eMMC（+ M.2 NVMe 数据盘） | eMMC + SATA | eMMC |

三仓只共享"方法论与板级事实的记录方式"，**内核相关字符串（compatible/status/of_match）
一律按各自内核树裁定**。典型：GPU 在 iNextOS vendor 6.1 是 kbase 体系、NPU 单节点三核；
绝不把 GF 的 6.18 CSF 串或主线 6.6 的写法抄进来。

## 硬件事实（来自 G68plus 原厂 DTS，入库 factory/）

| 子系统 | 事实 | 本仓落地 |
|---|---|---|
| SoC | RK3568（`rockchip,rk3568`） | DTS 根节点 compatible `nsy,g68-plus` |
| 网口 | gmac0 RGMII + gmac1 SGMII → RTL8367S（`realtek,id=<29>`, cpu_port=7），fixed-link | ✅ 双口 + 交换芯片节点 |
| 千兆 EEE | 灯亮拿不到 IP 的 LPI 坑 | ✅ gmac0/gmac1 各加 `snps,eee-disabled` + `eee-broken-1000t` |
| WiFi | MT7916（AX3000, PCIe），WL_REG_ON=gpio3 PD5 | ✅ `wireless_wlan.keep_wifi_power_on`；固件 mt76/mt7915e |
| PCIe | 3.0 双 x1（拆分）+ 2.0 x1，reset 与 NSY 原板不同 | ✅ `rockchip,bifurcation` + 三口全开（NVMe/WiFi 候选 slot） |
| NVMe | M.2 固态走 PCIe | ✅ 三路 PCIe 全开；根仍在 eMMC，NVMe 作数据盘 |
| 存储 | eMMC 8bit HS200 + SPI NOR | ✅ sdhci + sfc |
| USB | 一路 USB2 host（带 quirk 列表），OTG 供电 gpio0 PA5 | ✅ usb_host0 + usb2phy0 |
| 加速器 | GPU/VPU/RGA/VEPU/NPU | ✅ 全开 + `mpp_srv`；NPU 单节点三核 + IOMMU |
| LED | 电源灯 gpio0 PC4 高有效 | ✅ `default-state="on"`（iNextOS 无用户态点灯） |
| 调试串口 | uart2@1500000 | ✅ fiq-debugger disabled + stdout-path 指向 fe660000，走 ttyS2 |
| 不做项 | SD 卡、SATA2、BT、i2c1/5 等 | ✅ 显式 disabled，写进判据负向断言 |

## 目录结构

```
j86/
├── .github/workflows/build.yml        # 唯一工作流：DTB 快验 → 整机构建 → 镜像自证 → Release
├── config/boards/g68-plus.csc         # 板型：family/分区/网络栈 none/udev 口序/扩展钩子
├── patch/kernel/rk35xx-vendor-6.1/dt/
│   ├── rk3568-g68-plus.dts(.dtsi)     # 板级 DTS = 官方完整基线骨架 + G68plus 硬件事实
├── factory/                            # 基线件（只读 + SHA256SUMS）
│   ├── rk3568-nsy-g68-plus.dts.vendor-mainline-6.6   # 原厂事实件（硬件引脚/供电/接口）
│   ├── rk3568-roc-k40pro.dtsi.inextos-vendor-6.1     # 同树官方完整基线（IP 块骨架）
│   └── SOURCE.md                       # 坐标与证据边界
├── boot/README.md                     # 引导层核对（DDR 固件 / U-Boot PCIe 拆分 / EEE）
├── extensions/g68-plus-roceos.sh      # 板级扩展（可选 roceos / WiFi 固件 / 更新防护 / EEE 反断言）
├── official-roceos.txt                # roceos 载荷指纹唯一真源（可选）
└── tools/                              # 门禁（板级判据 92 条 + 控制台 + 镜像闭环 + lint）
```

## 六道门禁状态

| 门 | 脚本 | 状态 |
|---|---|---|
| ⓪ 基线件指纹 | `factory/SHA256SUMS` | ✅ 已入库 |
| ① 板级判据 | `board-parity-check.py`（92 条，逐属性篡改负例 92/92） | ✅ 自测全绿 + **真实 DTB 92/92** |
| ② DTS 语法 | `dts-lint.py` + 内核树 `cpp` + `dtc -@` 真实编译 | ✅ 本地真实编译通过（173KB DTB） |
| ③ 控制台/挂根 | `console-rootfs-gate.py`（负例自测通过） | ✅ 自测全绿 + 真实 DTB 通过 |
| ④ 镜像闭环 | `verify-image-gate.sh`（8 项，MT7916 固件 + NVMe 提示） | ⏳ 待整机镜像 |
| ⑤ 整机构建 | CI `compile.sh build`（ENABLE_EXTENSIONS 白名单） | ⏳ 待跑 |
| ⑥ 实机验收 | 下方命令清单 | ⏳ 待有板 |

## 待实机确认（阻塞"完美"，不阻塞建仓）

1. **DDR 固件**：上电串口/HDMI 全无输出 → 从真机 eMMC 前 16MB 提取 DDR 固件与 rkbin 候选逐字节比对（见 `boot/README.md`）。
2. **U-Boot PCIe 拆分**：原厂注释明确开错版本会挂死；当前用 `radxa-e25-rk3568_defconfig`，需串口打点验证。
3. **MT7916 slot**：三路 PCIe 全开，实际接哪个 slot 由 `lspci` 确认；WL_REG_ON 上电已配。
4. **RTL8367S 交换**：当前方案为私有驱动 `realtek,rtl8367s` + gmac0(RGMII)/gmac1(SGMII) 双 fixed-link，5 个 RJ45 在芯片内部透明交换，Linux **只见 eth0/eth1 两个 netdev，不产生 5 个独立网口**（要 5 独立口需改 DSA 方案，属另一路线，本仓不采用）。待实机确认：两条上行均 link up 且各跑满 1Gbps、哪个 RJ45 是 WAN。
5. **NVMe**：确认 M.2 固态被枚举（`nvme list`），作为数据盘挂载。
6. **MAC 稳定性**：真件常无 mac-address，重启后比对 `ip link` 是否漂移。

## 实机验收命令（交给有板子的人）

```bash
cat /proc/device-tree/model                 # NSY-G68 AX3000 Router（不是同 SoC 别的机器）
cat /proc/cmdline                            # root=UUID=<p2>，无 PARTUUID 占位
ip link                                      # 只见 eth0/eth1 两个 netdev；5 口透明交换不独立成口；MAC 重启后稳定
ethtool eth0 && ethtool eth1                 # 两条上行均 1000Mb/s full duplex（双 G 满速）
ethtool --show-eee eth0                      # EEE 应为 off（确认 LPI 坑已关）
dmesg | grep -i rtl8367                      # RTL8367S 私有驱动 probe（非 DSA）
lspci -nn | grep -iE 'mediatek|nvme'        # MT7916 WiFi + M.2 NVMe 枚举
ip link show wlan0                           # WiFi 出接口
dmesg | grep -i mt7915                       # 无 firmware failed
nvme list && lsblk                           # M.2 固态 + eMMC 根
ls /dev/dri                                  # GPU(kbase) 绑定
dmesg | grep -iE 'rknpu|rocket'             # NPU 三核
cat /sys/class/leds/led-power/brightness    # LED 在（iNextOS 默认点亮）
```

引导失败定位：串口看 u-boot 打点（脚本 → 读 p1 → 内核 → DTB → booti），卡在哪段查哪段。
