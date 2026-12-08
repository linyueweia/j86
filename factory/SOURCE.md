# factory/ 基线件来源与证据边界

> 对应 `inextos-adapter` 工作流第 1 步「锁定可信基线」与 pitfalls 第一节「基线溯源三轮翻车」。
> 判据：先看根节点 model；只有 DTS、无内核树上下文不能当唯一真值；自证无效要判出来。

## 三件基线件

| 文件 | 来源 | 角色 | 可信度 |
|---|---|---|---|
| `rk3568-nsy-g68-plus.dts.vendor-mainline-6.6` | `zhoufuli/immortalwrt-rk356x@main`，路径 `target/linux/rockchip/files/arch/arm64/boot/dts/rockchip/rk3568-nsy-g68-plus.dts`，SHA256 见 SHA256SUMS | **硬件事实**（引脚/供电/接口/时序） | 原厂型号 `model="NSY-G68 AX3000 Router"`, `compatible="nsy,g68-plus", "rockchip,rk3568"` —— 板型对；但内核是**主线 6.6**（ImmortalWrt），属另一系统 |
| `rk3568-roc-k40pro.dtsi.inextos-vendor-6.1` | `jjm2473/armbian-easepi@easepi-v26.02`，路径 `patch/kernel/rk35xx-vendor-6.1/dt/rk3568-roc-k40pro.dtsi` | **DTS 骨架真值**（同内核树官方完整基线：VPU/RGA/IEP/JPEG/NPU/mpp_srv/PCIe bifurcation 全在这里） | 同是 rk35xx-vendor 6.1 树，写法可直接继承 |
| `rk3568-roc-k40pro.dts.inextos-vendor-6.1` | 同上目录的 `.dts` 子件 | 板级子件写法参考（model/compatible + WiFi + PCIe 网卡声明） | 同树官方件 |

## 为什么这样分（不能跨内核抄）

- G68plus 原厂件是**主线 6.6**：WiFi 固件线索 `mt7916`、GPU/NPU 挂主线驱动、DTS 用主线写法。
- iNextOS 是 **vendor 6.1**：GPU 走 kbase、NPU 单节点三核、`keep_wifi_power_on` 等属性名不同。
- 所以：硬件事实（哪个脚、哪路供电、哪个口）取原厂件；内核属性（compatible/status/of_match）
  取同树官方基线。**两者混用会翻车**——这正是 skill 铁律「同 SoC 不同内核树不可互抄」。

## 待补的真值（升格条件）

1. **G68plus 厂商完整 BSP 内核树**（含 `arch/arm64/boot/dts/rockchip/` 全上下文）：拿到后核对
   5.10/6.1 双树是否一致，可把硬件事实件升格为「设计真值」。
2. **整机固件提取的同名 DTB**（多份交叉一致）：用 `tools/reverify-factory.py` 复核，
   判据若与真件冲突要以真件为准并翻案（skill pitfalls 第一节）。
3. **规格书 PDF**：`pdftotext -layout` 提取接口清单，作「该有哪些功能」的独立判据（第④道门）。

在拿到上述任一项之前，本仓结论属**设计版真值**，不是「flash 里那一份」——如实标注，不假称已验证。
