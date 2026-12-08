#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
reverify-factory.py —— 拿到原厂固件 DTB 后，一条命令判断哪些结论要翻案

为什么有这个工具：
  factory/ 里的基线件来自第三方仓库，**来源未证实**（见 factory/README.md）。
  等用户从原厂 Android 12 / Ubuntu / DB12 固件里 dump 出真 DTB 后，需要立刻知道：
    ① 真件长什么样（model / 节点数 / 指纹）
    ② 与本仓构建产物差在哪（硬红 / 仅出厂 / 仅本仓）
    ③ 与当前基线在**有争议的关键项**上是否一致（LED、电源轨、vepu/rng、mmc 序号）
    ④ 如果不一样，哪几条判据要改、改成什么值

  「与本仓相同」和「与基线相同」是两件事：本仓是按基线写的，两者一致只说明
  基线自洽；真正要问的是**真件**指向哪边。

用法：
  python3 tools/reverify-factory.py /path/to/原厂.dtb
  python3 tools/reverify-factory.py 原厂.dtb --board build/rk3568-g68-plus.dtb
  python3 tools/reverify-factory.py 原厂.dtb --baseline <基线.dtb>（需先 dtc 编译 factory 内 DTS）

退出码：0 = 与基线在所有争议项上一致（或输入就是基线件本身，属自证）；
        1 = 存在差异（需人工判读）；2 = 用法/解析错误
"""

import hashlib
import importlib.util
import os
import struct
import sys

_dir = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location("fpa", os.path.join(_dir, "factory-parity-audit.py"))
_fpa = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fpa)

parse_fdt = _fpa.parse_fdt
audit = _fpa.audit
norm = _fpa.norm
status_of = _fpa.status_of


def cstr(v):
    if not v:
        return ""
    return v.split(b"\x00")[0].decode("utf-8", "replace")


def find_fixed_regs(nodes):
    """所有 regulator-fixed 节点（电源轨），按路径排序。"""
    return sorted(p for p, pr in nodes.items()
                  if cstr(pr.get("compatible", b"")) == "regulator-fixed")


def find_leds(nodes):
    return sorted(p for p in nodes if p.startswith("/leds/"))


def key_props(nodes, phandles):
    """有争议的关键项 —— 逐项取归一化后的值，供两边对照。"""
    out = []
    # ① SYS LED：脚 / 极性 / 触发器
    for p in find_leds(nodes):
        pr = nodes[p]
        out.append((p, "gpios", norm(pr.get("gpios", b""), phandles, "gpios")))
        out.append((p, "linux,default-trigger",
                    cstr(pr.get("linux,default-trigger", b""))))
    # ② 电源轨：全部 regulator-fixed（有/无 = 结论）
    for p in find_fixed_regs(nodes):
        out.append((p, "compatible", "regulator-fixed"))
        out.append((p, "gpio", norm(nodes[p].get("gpio", b""), phandles, "gpio")))
        out.append((p, "regulator-always-on",
                    "有" if "regulator-always-on" in nodes[p] else "无"))
    # ③ 编码器 / 随机数
    for p in ("/vepu@fdb50000", "/rng@fe378000", "/vdpu@fdb50400"):
        out.append((p, "status", cstr(nodes.get(p, {}).get("status", b"missing"))))
    # ④ mmc 序号
    for k, v in sorted(nodes.get("/aliases", {}).items()):
        if k.startswith("mmc"):
            out.append(("/aliases", k, cstr(v)))
    return out


def show_diff(a, b, la, lb, limit=40):
    """两份 key_props 的对称差。"""
    da = {(p, pr): v for p, pr, v in a}
    db = {(p, pr): v for p, pr, v in b}
    rows = []
    for k in sorted(set(da) | set(db)):
        va, vb = da.get(k, "<缺失>"), db.get(k, "<缺失>")
        if va != vb:
            rows.append((k, va, vb))
    print("\n=== %s vs %s（有争议项逐项）===" % (la, lb))
    if not rows:
        print("  ✅ 全部一致")
    for (p, pr), va, vb in rows[:limit]:
        print("  %-42s %-22s\n      %s = %s\n      %s = %s"
              % (p, pr, la, str(va)[:90], lb, str(vb)[:90]))
    if len(rows) > limit:
        print("  ... 另有 %d 条" % (len(rows) - limit))
    return rows


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    new = argv[1]
    base = None  # 必须显式 --baseline（j86 基线是 DTS 源，先编译成 DTB 再传）
    board = None
    i = 2
    while i < len(argv):
        if argv[i] == "--baseline" and i + 1 < len(argv):
            base = argv[i + 1]; i += 2
        elif argv[i] == "--board" and i + 1 < len(argv):
            board = argv[i + 1]; i += 2
        else:
            print("未知参数 %s" % argv[i]); return 2
    for f in [new] + ([base] if base else []) + ([board] if board else []):
        if not os.path.exists(f):
            print("找不到文件：%s" % f); return 2

    nn, nph, _ = parse_fdt(new)
    sha = hashlib.sha256(open(new, "rb").read()).hexdigest()
    base_sha = None
    if base:
        bn, bph, _ = parse_fdt(base)
        base_sha = hashlib.sha256(open(base, "rb").read()).hexdigest()
    print("=== 待验证件 %s ===" % new)
    print("  size   %d B" % os.path.getsize(new))
    print("  sha256 %s" % sha)
    print("  model  %s" % cstr(nn.get("/", {}).get("model", b"?")))
    print("  节点数 %d%s" % (len(nn), ("（基线 %d）" % len(bn)) if base else ""))

    # 「自己验自己」必须先挡掉：输入若就是基线件，一致性是恒真的，没有信息量。
    selfsame = (base is not None and sha == base_sha)
    if selfsame:
        print("\n⚠️ 输入与基线件逐字节相同（sha256 一致）—— 这是自证，不构成验证。")
        print("   真复核要传从原厂固件 / 运行系统里提取的那一份：")
        print("     板子能启动：cat /sys/firmware/fdt > /tmp/real.dtb")
        print("     只有固件包：python3 extract-dtb.py 原厂.img -o out")
        if not board:
            print("\n=== 判定 ===")
            print("   ⛔ 无有效验证结论（输入即基线）。")
            return 0
        print("   下面仍会做「基线 → 本仓」的对比，那部分是有意义的。")

    model = cstr(nn.get("/", {}).get("model", b""))
    if "G68" not in model.upper() and "NSY" not in model.upper():
        print("  ⚠️ model 不含 'G68'/'NSY' —— 可能不是 G68plus 的件，先确认再往下看")

    # ① 真件 vs 基线：有争议项
    rows = show_diff(key_props(nn, nph), key_props(bn, bph), "真件", "基线") if base else []

    # ② 真件 vs 本仓（若给了）
    if board:
        bn2, b2ph, _ = parse_fdt(board)
        print("\n=== 真件 vs 本仓构建产物（全树审计）===")
        hard, bring, props, of, oo, wl, nf, no = audit(new, board)
        print("  [audit] 真件 %d 节点 vs 本仓 %d 节点" % (nf, no))
        print("  硬红 %d ／ bring-up %d ／ 属性差异 %d ／ 仅真件 %d ／ 仅本仓 %d"
              % (len(hard), len(bring), len(props), len(of), len(oo)))
        for x in hard[:15]:
            print("    ❌", x)
        for x in of[:15]:
            print("    🟡 仅真件有：", x)
        if len(hard) == 0 and len(of) == 0:
            print("  ✅ 本仓相对真件无缺失、无篡改")

    # ③ 结论与行动建议
    print("\n=== 判定 ===")
    if selfsame:
        print("  ⛔ 待验证件就是基线本身，无法据此证明基线正确。")
        print("     上面的「基线 vs 本仓」对比只说明本仓相对基线改了什么，")
        print("     不说明基线相对真实出厂件对不对。")
        return 0
    if not rows:
        print("  ✅ 待验证件与当前基线在所有争议项上一致。")
        print("     但「一致」只说明这份基线没写错方向，不等于「已证实」——")
        print("     基线本身仍是 BSP 源码件，不是固件提取物。要升格为出厂真值，")
        print("     还需要：① 固件里那份 DTB 与本件属性差异 0；② 实机启动日志佐证")
        print("     （LED 心跳、USB 5V、4G 供电、TF 识别）。两者齐了再改 factory/README.md。")
        return 0
    print("  ⚠️ 存在 %d 处差异，逐条判断归属：" % len(rows))
    leds = [r for r in rows if r[0][0].startswith("/leds")]
    regs = [r for r in rows if "vcc" in r[0][0] or "fan" in r[0][0] or "reg" in r[0][0]]
    misc = [r for r in rows if r not in leds and r not in regs]
    if leds:
        print("     · LED：以真件为准改 patch/.../rk3568-g68-plus.dtsi 的 &leds，")
        print("       并同步 board-parity-check.py 的 (2i) 组（脚/极性/trigger 三条断言）")
    if regs:
        print("     · 电源轨：真件有而基线无 → 基线漏了，先在 factory/ 补节点，再改")
        print("       patch/ 与 (2j) 组（正向断言：必须存在 + 引脚 + always-on）；")
        print("       真件无而基线有 → 该轨是厂商发布时关掉的，按真件删，并把")
        print("       (2j) 对应条从 r_has 改成 r_absent。")
    if misc:
        print("     · 其他（%d 条）：逐条看是否属树版本差异，是则加审计白名单并写明理由"
              % len(misc))
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
