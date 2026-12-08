#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""NSY G68 Plus DTB 全量自证（iNextOS / RK3568 / vendor 6.1）。

用法：
  python3 tools/board-parity-check.py <dtb>        # 对产物 DTB 跑全部断言
  python3 tools/board-parity-check.py --selftest   # 判据自身正/负例自测（内存合成 DTB）

覆盖：根节点身份 / 调试串口 / 电源轨 / 双网口+RTL8367S / WiFi(MT7916 PCIe) /
      PCIe 拆分(bifurcation) / NVMe(M.2) / USB / 存储(eMMC+SPI-NOR) /
      加速器(GPU/VPU/RGA/mpp-srv/NPU 单节点三核) / LED / PMIC / 不做项。

路径映射依据（勿凭记忆改）：
  · 硬件事实 = factory/rk3568-nsy-g68-plus.dts.vendor-mainline-6.6（G68plus 原厂件）
  · DTS 骨架 = factory/rk3568-roc-k40pro.dtsi.inextos-vendor-6.1（同树官方完整基线）
  · label→地址（rk3568.dtsi）：gmac0=fe010000, gmac1=fe2a0000, sdhci=fe310000,
    sdmmc0=fe2b0000, sdmmc2=fe000000, pcie3x1=fe270000, pcie3x2=fe280000, pcie2x1=fe290000

判据绑语义不绑字面量：phandle 解析成节点名再比、数值按 cell 比、多串 compatible 拆开比。
自测：正例全绿 + 每条判据存在一处单属性篡改能精确报红（负例有效）。
判据边界：只断言本仓改过/覆写过的项 + 硬件关键项，官方默认值不断言。
"""
import struct
import sys

FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE, FDT_END_NODE, FDT_PROP, FDT_NOP, FDT_END = 1, 2, 3, 4, 9


# ---------------------------------------------------------------- FDT 解析
def parse_fdt(path):
    """返回 (nodes, phandles, offsets)。

    nodes[路径][属性名] = 原始字节；phandles[编号] = 路径；
    offsets[(路径, 属性名)] = 该属性**值**在文件里的偏移（自测中做字节级篡改用）。
    """
    with open(path, "rb") as f:
        d = f.read()
    if len(d) < 40:
        raise ValueError("文件太短，不是 DTB")
    (magic, totalsize, off_struct, off_strings, off_rsv,
     version, last_comp, boot_cpu, size_strings, size_struct) = struct.unpack(">10I", d[:40])
    if magic != FDT_MAGIC:
        raise ValueError("魔数不是 DTB（0x%08x）" % magic)
    if off_struct + size_struct > len(d) or off_strings + size_strings > len(d):
        raise ValueError("DTB 头里的结构块/字符串块越界（文件被截断？）")

    nodes, stack, offsets, p = {}, [], {}, off_struct
    while True:
        if p + 4 > len(d):
            raise ValueError("结构块意外结束（缺 FDT_END）")
        tok = struct.unpack(">I", d[p:p + 4])[0]
        p += 4
        if tok == FDT_BEGIN_NODE:
            end = d.index(b"\x00", p)
            name = d[p:end].decode("utf-8", "replace")
            p = (end + 4) & ~3
            cur = "/" if not stack else stack[-1].rstrip("/") + "/" + name
            stack.append(cur)
            nodes[cur] = {}
        elif tok == FDT_END_NODE:
            if not stack:
                raise ValueError("END_NODE 多于 BEGIN_NODE")
            stack.pop()
        elif tok == FDT_PROP:
            ln, nameoff = struct.unpack(">II", d[p:p + 8])
            p += 8
            val = d[p:p + ln]
            nend = d.index(b"\x00", off_strings + nameoff)
            nm = d[off_strings + nameoff:nend].decode()
            nodes[stack[-1]][nm] = val
            offsets[(stack[-1], nm)] = p
            p = (p + ln + 3) & ~3
        elif tok == FDT_NOP:
            continue
        elif tok == FDT_END:
            break
        else:
            raise ValueError("未知 token %d @ %d" % (tok, p - 4))

    phandles = {}
    for pth, props in nodes.items():
        for key in ("phandle", "linux,phandle"):
            if key in props:
                phandles[struct.unpack(">I", props[key][:4])[0]] = pth
    # dtc -@ 会把 label→真实路径写进 /__symbols__。判据按 label 语义编写
    # （如 /gmac0），真实 DTB 节点名是地址名（/ethernet@fe2a0000）。
    # 解析出符号表，run_rules 据此把 label 别名挂到 nodes，绑语义不绑地址。
    symbols = {}
    for label, val in nodes.get("/__symbols__", {}).items():
        symbols[label] = as_str(val)
    return nodes, phandles, offsets, symbols


def cells(val):
    return [struct.unpack(">I", val[i:i + 4])[0] for i in range(0, len(val) // 4 * 4, 4)]


def as_str(val):
    return val.split(b"\x00")[0].decode("utf-8", "replace")


def hx(n):
    return "0x%x" % n


# ---------------------------------------------------------------- 最小 DTB 序列化（自测用）
def build_dtb(tree):
    """tree: {path: {prop: bytes}}（路径以 '/' 开头）→ 合成 DTB 字节流。

    按规范排列字符串表/结构块，头部长度全部按规范计算，
    保证 parse_fdt 能无差别读回（同时验证解析器本身）。
    """
    strings, stroff = bytearray(), {}
    struct_items = bytearray()

    def add_str(s):
        if s not in stroff:
            stroff[s] = len(strings)
            strings.extend(s.encode() + b"\x00")
        return stroff[s]

    def pad4(buf):
        return buf + b"\x00" * ((4 - len(buf) % 4) % 4)

    # 扁平路径 → 嵌套结构 {name: (props, children)}
    root_props, root_children = {}, {}
    for path in tree:
        if path == "/":
            root_props = tree[path]
            continue
        parts = [p for p in path.strip("/").split("/") if p]
        cur = root_children
        for i, part in enumerate(parts):
            if part not in cur:
                cur[part] = ({}, {})
            node = cur[part]
            if i == len(parts) - 1:
                node[0].update(tree[path])
            cur = node[1]

    def emit(children, props):
        buf = bytearray()
        for pname in sorted(props):
            val = props[pname]
            buf += struct.pack(">III", FDT_PROP, len(val), add_str(pname)) + pad4(val)
        for name in sorted(children):
            cprops, cchildren = children[name]
            buf += struct.pack(">I", FDT_BEGIN_NODE) + pad4(name.encode() + b"\x00")
            buf += emit(cchildren, cprops)
            buf += struct.pack(">I", FDT_END_NODE)
        return bytes(buf)

    struct_items += struct.pack(">I", FDT_BEGIN_NODE) + b"\x00"
    struct_items += b"\x00" * ((4 - len(struct_items) % 4) % 4)
    struct_items += emit(root_children, root_props)
    struct_items += struct.pack(">I", FDT_END_NODE)   # 根节点闭合
    struct_items += struct.pack(">I", FDT_END)

    total = 40 + len(struct_items) + len(strings)
    hdr = struct.pack(">10I", FDT_MAGIC, total, 40, 40 + len(struct_items), 0,
                      17, 16, 0, len(strings), len(struct_items))
    blob = hdr + bytes(struct_items) + bytes(strings)
    return blob


def _p32(*v):
    return b"".join(struct.pack(">I", x) for x in v)


def _s(x):
    return x.encode() + b"\x00"


# ---------------------------------------------------------------- 判据工厂
def r_status(path, want="okay"):
    def rule(n, ph):
        if path not in n:
            return "节点 %s 不存在" % path
        v = n[path].get("status")
        if v is None:
            return "缺 status 属性（应为 %r）" % want
        got = as_str(v)
        return None if got == want else "status=%r，期望 %r" % (got, want)
    return rule


def r_cells(path, prop, want, why=""):
    def rule(n, ph):
        v = n.get(path, {}).get(prop)
        if v is None:
            return "%s 缺属性 %s" % (path, prop)
        c = cells(v)
        if not c:
            return "%s %s 为空" % (path, prop)
        return None if c[0] == want else "%s %s=%s，期望 %s%s" % (
            path, prop, hx(c[0]), hx(want), ("（%s）" % why) if why else "")
    return rule


def r_cells_all(path, prop, want, why=""):
    """逐 cell 严格比对（用于 reset-delays-us 这类有序数值序列）。"""
    def rule(n, ph):
        v = n.get(path, {}).get(prop)
        if v is None:
            return "%s 缺属性 %s" % (path, prop)
        c = cells(v)
        got = [hx(x) for x in c]
        exp = [hx(x) for x in want]
        return None if got == exp else "%s %s=%s，期望 %s%s" % (
            path, prop, got, exp, ("（%s）" % why) if why else "")
    return rule


def r_str(path, prop, want):
    def rule(n, ph):
        if path not in n:
            return "节点 %s 不存在" % path
        v = n[path].get(prop)
        if v is None:
            return "%s 缺属性 %s（该节点有: %s）" % (
                path, prop, ", ".join(sorted(n[path])[:8]))
        got = as_str(v)
        return None if got == want else "%s %s=%r，期望 %r" % (path, prop, got, want)
    return rule


def r_gpio(path, prop, bank, pin, flags):
    def rule(n, ph):
        v = n.get(path, {}).get(prop)
        if v is None:
            return "%s 缺属性 %s" % (path, prop)
        c = cells(v)
        if len(c) < 3:
            return "%s %s 只有 %d 个 cell（应为 <phandle pin flags>）" % (path, prop, len(c))
        target = ph.get(c[0])
        if target != bank:
            return "%s %s 第1格 phandle %s 指向 %r，期望 %s" % (
                path, prop, hx(c[0]), target, bank)
        if c[1] != pin:
            return "%s %s 引脚 cell=%s，期望 %s" % (path, prop, hx(c[1]), hx(pin))
        if c[2] != flags:
            return "%s %s flags cell=%s，期望 %s" % (path, prop, hx(c[2]), hx(flags))
        return None
    return rule


def r_gpio_not(path, prop, bank, why=""):
    """断言该 GPIO 属性【不】指向指定 bank（用于「这块脚是别的东西，绝不能拿来当 X」）。"""
    def rule(n, ph):
        v = n.get(path, {}).get(prop)
        if v is None:
            return "%s 缺属性 %s" % (path, prop)
        c = cells(v)
        if len(c) < 3:
            return "%s %s 只有 %d 个 cell（应为 <phandle pin flags>）" % (path, prop, len(c))
        target = ph.get(c[0])
        if target == bank:
            return "%s %s 指向 %s，%s" % (
                path, prop, bank, why or "这是别的功能的专用脚，不能复用")
        return None
    return rule


# r_ph 比较时用的 label→真实路径符号表（由 run_rules 注入）。target 写成
# label 语义（/xpcs /mdio0 /vdd-gpu ...），真实 DTB 的 phandle 解析出地址名，
# 比较前把 target 经符号表归一化，绑语义不绑地址。
_SYMS = {}


def _canon(p):
    """把 label 语义路径（/xpcs）归一化成真实路径；非 label 或找不到则原样返回。"""
    if p in _SYMS:
        return _SYMS[p]
    if p.startswith("/") and p[1:] in _SYMS:
        return _SYMS[p[1:]]
    return p


def r_ph(path, prop, target, why=""):
    """断言单 cell phandle 属性指向指定节点（supply 类）。"""
    def rule(n, ph):
        # 节点不存在与属性缺失必须分开报：两者混成一句「缺属性」会让
        # 「路径写错」看起来像「DTS 少写一行」（2026-12-04 CI 踩过）。
        if path not in n:
            return "节点 %s 不存在" % path
        v = n.get(path, {}).get(prop)
        if v is None:
            return "%s 缺属性 %s" % (path, prop)
        c = cells(v)
        if not c:
            return "%s %s 为空" % (path, prop)
        got = ph.get(c[0])
        want = _canon(target)
        return None if got == want else "%s %s 指向 %r，期望 %s%s" % (
            path, prop, got, target, ("（%s）" % why) if why else "")
    return rule


def r_has(path, prop, why=""):
    def rule(n, ph):
        if path not in n:
            return "节点 %s 不存在" % path
        return None if prop in n[path] else "%s 缺 %s%s" % (
            path, prop, ("（%s）" % why) if why else "")
    return rule


def r_has_bool(path, prop, why=""):
    def rule(n, ph):
        if path not in n:
            return "节点 %s 不存在" % path
        if prop not in n[path]:
            return "%s 缺 %s%s" % (path, prop, ("（%s）" % why) if why else "")
        ln = len(n[path][prop])
        return None if ln == 0 else "%s 的 %s 不是布尔属性（长度 %d）" % (path, prop, ln)
    return rule


def r_not_has(path, prop, why=""):
    def rule(n, ph):
        return None if prop not in n.get(path, {}) else "%s 仍带 %s%s" % (
            path, prop, ("（%s）" % why) if why else "")
    return rule


def r_str_any(path, prop, want, why=""):
    """多串属性（compatible）判定：任一串命中即通过。

    为什么不能复用 r_str：dtc 把 compatible 编成 "a\\0b\\0"，as_str 只取第一串。
    GPU 的 compatible 在 vendor 树里是 "arm,mali-bifrost"（单串），但一旦有人
    照主线写法改成 "rockchip,rk3588-mali","arm,mali-valhall-csf"，只比第一串
    会误判成绿 —— 而 kbase 的 of_match 根本不认 valhall-csf，结果是 0 绑定。
    """
    def rule(n, ph):
        if path not in n:
            return "节点 %s 不存在" % path
        v = n[path].get(prop)
        if v is None:
            return "%s 缺属性 %s" % (path, prop)
        got = [x.decode("utf-8", "replace") for x in v.split(b"\x00") if x]
        return None if want in got else "%s %s=%s，不含 %r%s" % (
            path, prop, got, want, ("（%s）" % why) if why else "")
    return rule


def r_str_none(path, prop, bad, why=""):
    """多串属性里不得出现 bad 中的任一串（官方 R2 的写法混进来会抢绑/误绑）。"""
    def rule(n, ph):
        if path not in n:
            return "节点 %s 不存在" % path
        v = n[path].get(prop)
        if v is None:
            return None
        got = [x.decode("utf-8", "replace") for x in v.split(b"\x00") if x]
        hit = [x for x in got if x in bad]
        return None if not hit else "%s %s 含 %s%s" % (
            path, prop, hit, ("（%s）" % why) if why else "")
    return rule


def r_off(path, why=""):
    """断言节点「不存在或 disabled」（容忍两种出厂写法，但绝不允许 okay）。"""
    def rule(n, ph):
        if path not in n:
            return None
        v = n[path].get("status")
        if v is None:
            return "%s 存在且无 status（默认 okay）%s" % (
                path, ("（%s）" % why) if why else "")
        got = as_str(v)
        return None if got == "disabled" else "%s status=%r，期望 disabled%s" % (
            path, got, ("（%s）" % why) if why else "")
    return rule


def r_absent(path, why=""):
    """断言节点整体不存在（出厂 DTS 里没有的负载开关，本仓也不得凭空引入）。"""
    def rule(n, ph):
        return None if path not in n else "节点 %s 存在%s" % (
            path, ("（%s）" % why) if why else "")
    return rule




# ============================================================================
# 判据常量（G68plus 硬件事实，来自 factory/rk3568-nsy-g68-plus.dts.vendor-mainline-6.6）
# 节点路径按 vendor 6.1 的 rk3568.dtsi label→地址：
#   gmac0=fe010000, gmac1=fe2a0000, sdhci(eMMC)=fe310000, sdmmc0=fe2b0000,
#   sdmmc2(SDIO/WiFi)=fe000000, pcie3x1=fe270000, pcie3x2=fe280000, pcie2x1=fe290000
# ============================================================================
V3V3   = "/vcc3v3-sys"
V5SYS  = "/vcc5v0-sys"
V5USB  = "/vcc5v0-usb"
V5HOST = "/vcc5v0-host-regulator"
V5OTG  = "/vcc5v0-otg-regulator"
VDDCPU = "/vdd-cpu"
# GPU/NPU supply 在 vendor 6.1 里是 PMIC 的 DCDC_REG2/REG4，label 为
# vdd_gpu / vdd_npu（下划线）。判据按 label 语义写，_canon 经符号表归一到真实路径。
VDDGPU = "/vdd_gpu"
VDDNPU = "/vdd_npu"
PCIE33 = "/vcc3v3-pcie"

# GPIO bank 节点路径（vendor 6.1 真实 DTB：bank 挂在 /pinctrl/ 下，见 __symbols__）
# 主线 6.6 是 /gpio@fddc0000 顶层节点，vendor 6.1 是 /pinctrl/gpio@fdd60000，
# 二者地址/路径都不同；判据绑 vendor 6.1 真实路径，绝不能照抄主线。
GPIO0 = "/pinctrl/gpio@fdd60000"   # &gpio0
GPIO1 = "/pinctrl/gpio@fe740000"   # &gpio1
GPIO2 = "/pinctrl/gpio@fe750000"   # &gpio2
GPIO3 = "/pinctrl/gpio@fe760000"   # &gpio3
GPIO4 = "/pinctrl/gpio@fe770000"   # &gpio4

# Rockchip 全局引脚编号（include/dt-bindings/pinctrl/rockchip.h）
# RK_PA0=0 ... RK_PB0=8 ... RK_PC0=16 ... RK_PD0=24
PA0, PA5, PA6 = 0, 5, 6
PB0 = 8
PC1, PC3, PC4, PC6 = 17, 19, 20, 22
PD4, PD5 = 28, 29

# GPIO_ACTIVE_HIGH=0, LOW=1
AH, AL = 0, 1


# ============================================================================
# G68plus 判据分组：只断言本仓改过 / 覆写过的项 + 硬件关键项
# ============================================================================
GROUPS = []

# ── ① 根节点身份 ───────────────────────────────────────────────
GROUPS.append(("根节点身份", [
    ("root.model = NSY-G68 AX3000 Router", r_str("/", "model", "NSY-G68 AX3000 Router")),
    ("root.compatible 含 nsy,g68-plus", r_str_any("/", "compatible", "nsy,g68-plus")),
    ("root.compatible 含 rockchip,rk3568", r_str_any("/", "compatible", "rockchip,rk3568")),
    ("eth_order 与 alias 自洽：gmac0(fe2a0000)=eth0 在前",
     r_str("/", "eth_order", "fe2a0000.ethernet,fe010000.ethernet")),
    ("chosen 无 bootargs（不覆盖 root=UUID）", r_not_has("/chosen", "bootargs")),
    ("chosen.stdout-path 指向 uart2@1500000", r_str("/chosen", "stdout-path", "/serial@fe660000:1500000n8")),
]))

# ── ② 调试串口（iNextOS 形态：fiq-debugger disabled，uart2 走 ttyS2）──
GROUPS.append(("调试串口", [
    ("fiq-debugger disabled（否则独占 uart2 使 ttyS2 消失）", r_status("/fiq-debugger", "disabled")),
    ("uart2 okay（串口输出 ttyS2）", r_status("/uart2", "okay")),
]))

# ── ③ 电源轨 ───────────────────────────────────────────────────
GROUPS.append(("电源轨", [
    ("dc-12v always-on", r_has_bool("/dc-12v", "regulator-always-on")),
    ("vcc3v3-sys always-on", r_has_bool(V3V3, "regulator-always-on")),
    ("vcc5v0-sys always-on", r_has_bool(V5SYS, "regulator-always-on")),
    ("vcc5v0-usb always-on", r_has_bool(V5USB, "regulator-always-on")),
    ("vcc5v0-host always-on", r_has_bool(V5HOST, "regulator-always-on")),
    ("vcc5v0-host GPIO0 PA6 高有效", r_gpio(V5HOST, "gpio", GPIO0, PA6, AH)),
    ("vcc5v0-otg always-on", r_has_bool(V5OTG, "regulator-always-on")),
    ("vcc5v0-otg GPIO0 PA5 高有效", r_gpio(V5OTG, "gpio", GPIO0, PA5, AH)),
    ("vcc3v3-pcie GPIO0 PD4 高有效", r_gpio(PCIE33, "gpio", GPIO0, PD4, AH)),
    ("vdd-cpu PWM 调节", r_str(VDDCPU, "compatible", "pwm-regulator")),
]))

# ── ④ 双网口 -> RTL8367S ────────────────────────────────────────
GROUPS.append(("双网口与交换芯片", [
    ("gmac0 okay", r_status("/gmac0", "okay")),
    ("gmac0 phy-mode=rgmii", r_str("/gmac0", "phy-mode", "rgmii")),
    ("gmac0 clock_in_out=output", r_str("/gmac0", "clock_in_out", "output")),
    ("gmac0 FIXED-LINK（接交换芯片，非 PHY）", r_has("/gmac0/fixed-link", "speed")),
    ("gmac0 无 phy-handle", r_not_has("/gmac0", "phy-handle")),
    ("gmac0 reset GPIO1 PB0 低有效", r_gpio("/gmac0", "snps,reset-gpio", GPIO1, PB0, AL)),
    ("gmac1 okay", r_status("/gmac1", "okay")),
    ("gmac1 phy-mode=sgmii", r_str("/gmac1", "phy-mode", "sgmii")),
    ("gmac1 FIXED-LINK", r_has("/gmac1/fixed-link", "speed")),
    ("gmac1 xpcs 引用", r_ph("/gmac1", "rockchip,xpcs", "/xpcs")),
    ("mdio0 okay", r_status("/mdio0", "okay")),
    ("RTL8367S 交换芯片 okay", r_status("/rtlgsw@0", "okay")),
    ("RTL8367S compatible", r_str("/rtlgsw@0", "compatible", "realtek,rtl8367s")),
    ("RTL8367S id=29", r_cells("/rtlgsw@0", "realtek,id", 29)),
    ("RTL8367S mdio 指向 mdio0", r_ph("/rtlgsw@0", "realtek,mdio", "/mdio0")),
]))

# ── ④b 千兆 EEE/LPI（skill 10.7 实战坑：灯亮但拿不到 IP）──────────
GROUPS.append(("千兆EEE", [
    ("gmac0 snps,eee-disabled（MAC 侧关 EEE）", r_has_bool("/gmac0", "snps,eee-disabled")),
    ("gmac0 eee-broken-1000t（PHY 侧清 1000T 通告）", r_has_bool("/gmac0", "eee-broken-1000t")),
    ("gmac1 snps,eee-disabled（MAC 侧关 EEE）", r_has_bool("/gmac1", "snps,eee-disabled")),
    ("gmac1 eee-broken-1000t（PHY 侧清 1000T 通告）", r_has_bool("/gmac1", "eee-broken-1000t")),
]))

# ── ⑤ WiFi（MT7916 PCIe + WL_REG_ON 上电）────────────────────────
GROUPS.append(("WiFi", [
    ("wireless_wlan okay", r_status("/wireless-wlan", "okay")),
    ("wireless_wlan keep_wifi_power_on（WL_REG_ON）", r_has_bool("/wireless-wlan", "keep_wifi_power_on")),
    ("WiFi 上电脚 GPIO3 PD5 高有效", r_gpio("/wireless-wlan", "WIFI,poweren_gpio", GPIO3, PD5, AH)),
    ("sdio_pwrseq 复位脚 GPIO3 PD5 低有效", r_gpio("/sdio-pwrseq", "reset-gpios", GPIO3, PD5, AL)),
    ("sdmmc2 disabled（WiFi=PCIe 非 SDIO）", r_off("/sdmmc2")),
    ("无 wifi_chip_type SDIO 串（禁止照抄 BCM 路线）",
     r_not_has("/wireless-wlan", "wifi_chip_type")),
]))

# ── ⑥ PCIe 拆分（bifurcation，防开机挂死）───────────────────────
GROUPS.append(("PCIe 拆分", [
    ("pcie30phy okay", r_status("/pcie30phy", "okay")),
    ("pcie3x1 okay", r_status("/pcie3x1", "okay")),
    ("pcie3x1 显式 bifurcation", r_has_bool("/pcie3x1", "rockchip,bifurcation")),
    ("pcie3x1 reset GPIO0 PC3 高有效", r_gpio("/pcie3x1", "reset-gpios", GPIO0, PC3, AH)),
    ("pcie3x2 okay", r_status("/pcie3x2", "okay")),
    ("pcie3x2 显式 bifurcation", r_has_bool("/pcie3x2", "rockchip,bifurcation")),
    ("pcie3x2 reset GPIO0 PC6 高有效", r_gpio("/pcie3x2", "reset-gpios", GPIO0, PC6, AH)),
    ("pcie2x1 okay", r_status("/pcie2x1", "okay")),
    ("pcie2x1 reset GPIO3 PC1 高有效", r_gpio("/pcie2x1", "reset-gpios", GPIO3, PC1, AH)),
    ("PCIe 供电轨 vcc3v3-pcie always-on（NVMe/WiFi 共用）", r_has_bool(PCIE33, "regulator-always-on")),
]))

# ── ⑥b NVMe（M.2 固态，走 PCIe；内核 nvme 驱动枚举，无需专用节点）──
GROUPS.append(("NVMe", [
    ("PCIe 3.0 控制器 pcie3x1 okay（NVMe 候选 slot）", r_status("/pcie3x1", "okay")),
    ("PCIe 3.0 控制器 pcie3x2 okay（NVMe 候选 slot）", r_status("/pcie3x2", "okay")),
    ("PCIe 2.0 控制器 pcie2x1 okay（NVMe 候选 slot）", r_status("/pcie2x1", "okay")),
    ("eMMC 仍为根存储（NVMe 不作为唯一启动盘）", r_status("/sdhci", "okay")),
]))

# ── ⑦ USB（vendor 6.1 无 usb_host0_xhci label；USB3/OTG 控制器走 usbdrd_dwc3）──
GROUPS.append(("USB", [
    ("usbdrd_dwc3 okay（vendor 6.1 的 XHCI/OTG 控制器）", r_status("/usbdrd_dwc3", "okay")),
    ("usbdrd_dwc3 dr_mode=host", r_str("/usbdrd_dwc3", "dr_mode", "host")),
    ("usb_host0_ehci okay", r_status("/usb_host0_ehci", "okay")),
    ("usb2phy0 okay", r_status("/usb2phy0", "okay")),
    ("usb2phy0_host phy-supply 指向常开 5V",
     r_ph("/usb2phy0_host", "phy-supply", V5HOST)),
    ("usb2phy0_otg phy-supply 指向常开 5V",
     r_ph("/usb2phy0_otg", "phy-supply", V5OTG)),
    ("usb2phy1 disabled（本板只有一路 USB2 PHY）", r_off("/usb2phy1")),
]))

# ── ⑧ 存储 ─────────────────────────────────────────────────────
GROUPS.append(("存储", [
    ("eMMC(sdhci) okay", r_status("/sdhci", "okay")),
    ("eMMC bus-width=8", r_cells("/sdhci", "bus-width", 8)),
    ("eMMC supports-emmc", r_has_bool("/sdhci", "supports-emmc")),
    ("eMMC HS200", r_has_bool("/sdhci", "mmc-hs200-1_8v")),
    ("SD 卡 disabled", r_off("/sdmmc0")),
    ("SPI NOR(sfc) okay", r_status("/sfc", "okay")),
]))

# ── ⑨ 加速器（vendor 6.1 全开，skill 10.2）─────────────────────
GROUPS.append(("加速器", [
    ("GPU okay", r_status("/gpu", "okay")),
    ("GPU mali-supply=vdd_gpu", r_ph("/gpu", "mali-supply", VDDGPU)),
    ("vdpu okay", r_status("/vdpu", "okay")),
    ("vepu okay", r_status("/vepu", "okay")),
    ("rkvdec okay", r_status("/rkvdec", "okay")),
    ("rkvenc okay", r_status("/rkvenc", "okay")),
    ("rk_rga okay", r_status("/rk_rga", "okay")),
    ("mpp_srv okay（/dev/mpp_service）", r_status("/mpp_srv", "okay")),
    ("rng okay", r_status("/rng", "okay")),
    ("NPU bus okay", r_status("/bus_npu", "okay")),
    ("NPU 单节点 okay", r_status("/rknpu", "okay")),
    ("NPU rknpu-supply=vdd_npu", r_ph("/rknpu", "rknpu-supply", VDDNPU)),
    ("NPU IOMMU okay", r_status("/rknpu_mmu", "okay")),
    ("禁止 npu@fdac 分核节点（重复注册死循环）",
     r_absent("/npu@fdac0000")),
    ("禁止 npu@fdad 分核节点（重复注册死循环）",
     r_absent("/npu@fdad0000")),
]))

# ── ⑩ LED / PMIC / 不做项 ──────────────────────────────────────
GROUPS.append(("LED与不做项", [
    ("led-power default-state=on", r_str("/leds/led-power", "default-state", "on")),
    ("led-power GPIO0 PC4 高有效", r_gpio("/leds/led-power", "gpios", GPIO0, PC4, AH)),
    ("PMIC rk809 compatible（vendor 6.1 基线节点无显式 status，默认 okay）",
     r_str("/i2c0/pmic@20", "compatible", "rockchip,rk809")),
    ("PMIC system-power-controller", r_has_bool("/i2c0/pmic@20", "rockchip,system-power-controller")),
    ("SATA2 disabled（本板无 SATA）", r_off("/sata2")),
    ("i2c1 disabled（本板不用）", r_off("/i2c1")),
    ("uart8 disabled（BT 不做）", r_off("/uart8")),
]))

RULES = [(name, rule) for _, items in GROUPS for name, rule in items]


def apply_symbols(nodes, symbols):
    """把 dtc -@ 的 label→真实路径映射挂成别名键，让判据能按 label 语义定位节点。

    判据写在源码里用 label（/gmac0 /uart2 /sdhci ...），真实 DTB 节点名是地址名
    （/ethernet@fe2a0000 /serial@fe660000 /mmc@fe310000 ...）。dtc -@ 生成的
    /__symbols__ 保存了 label→真实路径，这里据此为每个 label 建一个别名键指向
    同一份属性 dict（浅引用即可，只读）。没有 label 的节点（chosen/fiq-debugger/
    wireless-wlan/rtlgsw@0 等本来就是字面节点名）不受影响。
    """
    for label, real in symbols.items():
        if real in nodes:
            alias = "/" + label
            if alias not in nodes:
                nodes[alias] = nodes[real]
        # 子树别名：/gmac0/fixed-link、/i2c0/pmic@20 这类"label + 子路径"，
        # 把真实子树每个节点的路径前缀替换成 label 前缀再挂别名。
        prefix = real.rstrip("/") + "/"
        for pth in list(nodes):
            if pth.startswith(prefix):
                alias = "/" + label + pth[len(real):]
                if alias not in nodes:
                    nodes[alias] = nodes[pth]


def run_rules(nodes, phandles, verbose=True, groups=None, symbols=None):
    global _SYMS
    _SYMS = symbols or {}
    if symbols:
        apply_symbols(nodes, symbols)
    results = []
    selected = groups if groups is not None else GROUPS
    for gname, items in selected:
        for name, rule in items:
            err = rule(nodes, phandles)
            results.append((gname, name, err))
            if verbose and err:
                print("  [RED] %s :: %s -> %s" % (gname, name, err))
    return results


# ============================================================================
# 合成 DTB 夹具：一棵"已知正确"的 G68plus 树（正例），负例在字节流上篡改
# ============================================================================
def synth_tree():
    t = {
        "/": {
            "model": _s("NSY-G68 AX3000 Router"),
            "compatible": _s("nsy,g68-plus") + _s("rockchip,rk3568"),
            "eth_order": _s("fe2a0000.ethernet,fe010000.ethernet"),
        },
        "/chosen": {"stdout-path": _s("/serial@fe660000:1500000n8")},
        "/fiq-debugger": {
            "compatible": _s("rockchip,fiq-debugger"),
            "rockchip,serial-id": _p32(2), "status": _s("disabled"),
        },
        "/uart2": {"status": _s("okay")},
        # 电源轨（含 phandle 节点，phandle 值见下）
        "/dc-12v": {"regulator-always-on": b""},
        V3V3: {"regulator-always-on": b""},
        V5SYS: {"regulator-always-on": b""},
        V5USB: {"regulator-always-on": b""},
        V5HOST: {"regulator-always-on": b"", "gpio": _p32(1, PA6, AH)},
        V5OTG: {"regulator-always-on": b"", "gpio": _p32(1, PA5, AH)},
        VDDCPU: {"compatible": _s("pwm-regulator")},
        VDDGPU: {}, VDDNPU: {},
        PCIE33: {"gpio": _p32(1, PD4, AH), "regulator-always-on": b""},
        GPIO0: {"phandle": _p32(1)}, GPIO1: {"phandle": _p32(2)}, GPIO3: {"phandle": _p32(3)},
        # 网口
        "/gmac0": {
            "status": _s("okay"), "phy-mode": _s("rgmii"), "clock_in_out": _s("output"),
            "snps,reset-gpio": _p32(2, 8, AL),
            "snps,eee-disabled": b"", "eee-broken-1000t": b"",
        },
        "/gmac0/fixed-link": {"speed": _p32(1000)},
        "/gmac1": {
            "status": _s("okay"), "phy-mode": _s("sgmii"),
            "rockchip,xpcs": _p32(90),
            "snps,eee-disabled": b"", "eee-broken-1000t": b"",
        },
        "/gmac1/fixed-link": {"speed": _p32(1000)},
        "/mdio0": {"status": _s("okay")},
        "/xpcs": {"phandle": _p32(90)},
        "/rtlgsw@0": {
            "status": _s("okay"), "compatible": _s("realtek,rtl8367s"),
            "realtek,id": _p32(29), "realtek,mdio": _p32(91),
        },
        "/mdio0-bridge": {"phandle": _p32(91)},  # mdio0 已用 status，另造 phandle 目标
        # WiFi
        "/wireless-wlan": {
            "status": _s("okay"), "keep_wifi_power_on": b"",
            "WIFI,poweren_gpio": _p32(3, PD5, AH),
        },
        "/sdio-pwrseq": {"reset-gpios": _p32(3, PD5, AL)},
        "/sdmmc2": {"status": _s("disabled")},
        # PCIe
        "/pcie30phy": {"status": _s("okay")},
        "/pcie3x1": {
            "status": _s("okay"), "rockchip,bifurcation": b"", "reset-gpios": _p32(1, PC3, AH),
        },
        "/pcie3x2": {
            "status": _s("okay"), "rockchip,bifurcation": b"", "reset-gpios": _p32(1, PC6, AH),
        },
        "/pcie2x1": {"status": _s("okay"), "reset-gpios": _p32(3, PC1, AH)},
        # USB（vendor 6.1：XHCI/OTG 控制器 = usbdrd_dwc3，无 usb_host0_xhci）
        "/usbdrd_dwc3": {"status": _s("okay"), "dr_mode": _s("host")},
        "/usb_host0_ehci": {"status": _s("okay")},
        "/usb2phy0": {"status": _s("okay")},
        "/usb2phy0_host": {"phy-supply": _p32(4)},
        "/usb2phy0_otg": {"phy-supply": _p32(5)},
        "/usb2phy1": {"status": _s("disabled")},
        # 存储
        "/sdhci": {
            "status": _s("okay"), "bus-width": _p32(8),
            "supports-emmc": b"", "mmc-hs200-1_8v": b"",
        },
        "/sdmmc0": {"status": _s("disabled")},
        "/sfc": {"status": _s("okay")},
        # 加速器
        "/gpu": {"status": _s("okay"), "mali-supply": _p32(6)},
        "/vdpu": {"status": _s("okay")}, "/vepu": {"status": _s("okay")},
        "/rkvdec": {"status": _s("okay")}, "/rkvenc": {"status": _s("okay")},
        "/rk_rga": {"status": _s("okay")}, "/mpp_srv": {"status": _s("okay")},
        "/rng": {"status": _s("okay")},
        "/bus_npu": {"status": _s("okay")},
        "/rknpu": {"status": _s("okay"), "rknpu-supply": _p32(7)},
        "/rknpu_mmu": {"status": _s("okay")},
        # LED
        "/leds/led-power": {"status": _s("okay"), "default-state": _s("on"), "gpios": _p32(1, PC4, AH)},
        # PMIC
        "/i2c0/pmic@20": {
            "status": _s("okay"), "compatible": _s("rockchip,rk809"),
            "rockchip,system-power-controller": b"",
        },
        "/sata2": {"status": _s("disabled")}, "/i2c1": {"status": _s("disabled")},
        "/uart8": {"status": _s("disabled")},
    }
    # 让 V* 轨可被 r_ph 解析：把 phandle 挂到对应节点
    t[V5HOST]["phandle"] = _p32(4)
    t[V5OTG]["phandle"] = _p32(5)
    t[VDDGPU]["phandle"] = _p32(6)
    t[VDDNPU]["phandle"] = _p32(7)
    # mdio0 需同时有 status 和 phandle（r_ph 要解析 phandle）
    t["/mdio0"]["phandle"] = _p32(91)
    del t["/mdio0-bridge"]
    return t


def selftest():
    """每条判据：正例必须过；再针对每条造负例，必须精确报红（若 ¬ 该条件）。"""
    base = synth_tree()
    good_blob = build_dtb(base)
    import tempfile, os
    fd, path = tempfile.mkstemp(suffix=".dtb")
    os.write(fd, good_blob); os.close(fd)
    try:
        nodes, ph, _, _ = parse_fdt(path)
    finally:
        os.unlink(path)

    # 正例：全绿
    res = run_rules(nodes, ph, verbose=False)
    bad = [(g, n, e) for g, n, e in res if e]
    if bad:
        print("[selftest] 正例未全绿，判据/夹具不一致：")
        for g, n, e in bad:
            print("   [RED] %s :: %s -> %s" % (g, n, e))
        return 1

    total, passed = 0, 0
    # 负例策略（严谨）：对每条判据，逐一尝试「删除单个属性」或「把整个节点删掉」，
    # 只要存在某一种篡改能让它精确报红，就认定该判据可被拦红（skill 原则 4）。
    # 这比"全局一次性篡改"严谨：后者会让不依赖 status/布尔的判据（model/gpio/default-state）
    # 永远判不出失效。
    def parse_tree(tree):
        fd2, path2 = tempfile.mkstemp(suffix=".dtb")
        os.write(fd2, build_dtb(tree)); os.close(fd2)
        try:
            return parse_fdt(path2)
        finally:
            os.unlink(path2)

    # 预生成"删单个属性"的变体集合（节点路径, 属性名）→ 解析结果
    variants = []
    # 否定型判据（r_not_has / r_absent / 多串禁用串）需要「添加型」变体才能报红：
    # 向明知不该有的位置塞入该属性/节点，对应判据必须变红。
    def add_prop(t, path, prop, val=b""):
        out = {k: dict(v) for k, v in t.items()}
        out.setdefault(path, {})[prop] = val
        return out
    variants.append(("加 chosen:bootargs", parse_tree(add_prop(base, "/chosen", "bootargs", _s("root=/dev/mmcblk0")))))
    variants.append(("加 gmac0:phy-handle", parse_tree(add_prop(base, "/gmac0", "phy-handle", _p32(99)))))
    variants.append(("加 wireless-wlan:wifi_chip_type", parse_tree(add_prop(base, "/wireless-wlan", "wifi_chip_type", _s("ap6275p")))))
    variants.append(("加 /npu@fdac0000 节点", parse_tree(add_prop(base, "/npu@fdac0000", "status", _s("okay")))))
    variants.append(("加 /npu@fdad0000 节点", parse_tree(add_prop(base, "/npu@fdad0000", "status", _s("okay")))))
    for p in list(base):
        # 变体：整节点删除
        t2 = {k: dict(v) for k, v in base.items() if k != p}
        variants.append(("删节点 %s" % p, parse_tree(t2)))
        for prop in list(base[p]):
            t3 = {k: dict(v) for k, v in base.items()}
            del t3[p][prop]
            variants.append(("删属性 %s:%s" % (p, prop), parse_tree(t3)))

    for gname, items in GROUPS:
        for name, rule in items:
            total += 1
            red_by = None
            for desc, (nv, pv, _, _) in variants:
                if rule(nv, pv) is not None:
                    red_by = desc
                    break
            if red_by:
                passed += 1
            else:
                print("  [selftest负例无效] %s :: %s（任何单处篡改都仍绿，判据失效）" % (gname, name))
    print("[selftest] %d/%d 负例有效（判据 %d 条，变体 %d 个）" % (
        passed, total, len(RULES), len(variants)))
    return 0 if passed == total else 1


def main(argv):
    if "--selftest" in argv[1:]:
        return selftest()
    if len(argv) != 2:
        print("用法: python3 tools/board-parity-check.py <dtb> | --selftest", file=sys.stderr)
        return 2
    fd_ok = False
    try:
        nodes, ph, _, symbols = parse_fdt(argv[1]); fd_ok = True
    except Exception as e:
        print("DTB 解析失败: %s" % e, file=sys.stderr)
        return 3
    res = run_rules(nodes, ph, symbols=symbols)
    red = [(g, n, e) for g, n, e in res if e]
    print("=== G68plus DTB 板级判据：%d 条，红 %d 条 ===" % (len(res), len(red)))
    if red:
        for g, n, e in red:
            print("  [RED] %s :: %s -> %s" % (g, n, e))
        return 1
    print("全部通过（%d/%d）" % (len(res), len(res)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
