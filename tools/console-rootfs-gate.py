#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""NSY G68 Plus 控制台 / 挂根门禁（iNextOS / RK3568 / vendor 6.1）。

用法：
  python3 tools/console-rootfs-gate.py <dtb>        # 对产物 DTB 跑门禁（三条全过才 0）
  python3 tools/console-rootfs-gate.py --selftest   # 判据自身正/负例自测

为什么要有这道门（GG 仓 DC_A588 实机事故，两条独立故障都像"网络坏了"）：
  ① /chosen 硬编码 bootargs（含 root=PARTUUID=<Android 占位>）会盖掉 boot.scr
     现场生成的 root=UUID=<p2 实盘> ⇒ 挂根失败进急救 shell ⇒ 系统从未进 systemd。
     U-Boot 的 fdt fixup 只在 /chosen 没有 bootargs 时才注入 bootargs。
  ② fiq-debugger 为 okay 且内核 CONFIG_FIQ_DEBUGGER=y ⇒ 独占 uart2 注册成 ttyFIQ0，
     ttyS2 消失 ⇒ armbianEnv 的 console=ttyS2,1500000 静默失效，内核日志全丢。

判据（三条全过才放行）：
  · /chosen 不得含 bootargs              —— 交给引导器按介质现场生成；
  · /chosen 必须有 stdout-path 指向 uart2(fe660000)@1500000；
  · /fiq-debugger 必须 disabled           —— 否则 ttyS2 消失。

口径：属性存在性走 parse_fdt 字节解析（复用 board-parity-check.py 同一份解析器）。
"""

import importlib.util
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BOARD_CHECK = os.path.join(HERE, "board-parity-check.py")


def _load_board_check():
    spec = importlib.util.spec_from_file_location("_board_parity_check", BOARD_CHECK)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_bc = _load_board_check()
parse_fdt, build_dtb = _bc.parse_fdt, _bc.build_dtb

STDOUT_NODE_ADDR = b"fe660000"   # RK3568 uart2
STDOUT_BAUD = b"1500000"


def _txt(val):
    return val.rstrip(b"\x00").decode("utf-8", "replace")


def verdict(nodes):
    fails = []
    chosen = nodes.get("/chosen")
    if chosen is None:
        fails.append("根下没有 /chosen 节点")
    else:
        if "bootargs" in chosen:
            fails.append("/chosen 仍有 bootargs（会盖掉 boot.scr 的 root=UUID=）: %s"
                         % _txt(chosen["bootargs"]))
        sp = chosen.get("stdout-path")
        if sp is None:
            fails.append("/chosen 缺 stdout-path")
        else:
            spt = _txt(sp)
            if STDOUT_NODE_ADDR.decode() not in spt and "serial2" not in spt:
                fails.append("/chosen/stdout-path 没指向 uart2(fe660000): %s" % spt)
            elif STDOUT_BAUD.decode() not in spt:
                fails.append("/chosen/stdout-path 波特率不是 1500000: %s" % spt)

    fiq = nodes.get("/fiq-debugger")
    if fiq is not None:
        st = _txt(fiq.get("status", b"okay"))
        if st != "disabled":
            fails.append('/fiq-debugger status="%s"，未 disabled —— 会独占 uart2、'
                         'ttyS2 不出现，console=ttyS2 静默失效' % st)
    return fails


def check(path):
    nodes, _ph, _off, _syms = parse_fdt(path)
    return verdict(nodes)


def _report(title, fails, want_pass):
    ok = (not fails) if want_pass else bool(fails)
    print("  %s %s" % ("✅" if ok else "❌", title))
    for f in fails:
        print("       · %s" % f)
    return ok


def selftest():
    print("[selftest] console-rootfs-gate (G68plus)")
    ok = True
    pos_tree = {
        "/": {},
        "/chosen": {"stdout-path": b"/serial@fe660000:1500000n8\x00"},
        "/fiq-debugger": {"status": b"disabled\x00"},
    }
    neg_tree = {
        "/": {},
        "/chosen": {"bootargs": b"console=ttyFIQ0 root=PARTUUID=614e0000-0000 rw rootwait\x00"},
        "/fiq-debugger": {"status": b"okay\x00"},
    }
    tmp = []
    try:
        for name, tree in (("pos", pos_tree), ("neg", neg_tree)):
            fd, p = tempfile.mkstemp(suffix=".dtb")
            with os.fdopen(fd, "wb") as f:
                f.write(build_dtb(tree))
            tmp.append(p)
            fails = check(p)
            if name == "pos":
                ok &= _report("正例（本仓形态：stdout-path + fiq disabled）应放行", fails, True)
            else:
                ok &= _report("负例（原厂形态：bootargs 写死 + fiq okay）应拦下", fails, False)
    finally:
        for p in tmp:
            try:
                os.unlink(p)
            except OSError:
                pass
    print("[selftest] %s" % ("通过" if ok else "失败"))
    return 0 if ok else 1


def main(argv):
    if "--selftest" in argv[1:]:
        return selftest()
    if len(argv) != 2 or argv[1].startswith("-"):
        print(__doc__)
        return 2
    fails = check(argv[1])
    if fails:
        print("[gate] ❌ 控制台/挂根门禁未通过（%d 条）" % len(fails))
        for f in fails:
            print("  · %s" % f)
        print("\n处置：/chosen 只留 stdout-path，bootargs 交给引导器；fiq-debugger 置 disabled。")
        return 1
    print("[gate] ✅ 通过：/chosen 无 bootargs、stdout-path 指向 uart2@1500000、fiq-debugger 未占用 uart2")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
