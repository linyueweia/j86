# factory/ —— 只读基线件

三件基线件 + SHA256SUMS，任何判据升格前先 `sha256sum -c SHA256SUMS`。
来源与证据边界见 `SOURCE.md`。CI 有指纹校验步，防止误替换基线。

- `rk3568-nsy-g68-plus.dts.vendor-mainline-6.6` —— G68plus 原厂硬件事实（主线 6.6）
- `rk3568-roc-k40pro.dtsi.inextos-vendor-6.1` —— 同树官方完整基线（IP 块骨架）
- `rk3568-roc-k40pro.dts.inextos-vendor-6.1` —— 板级子件写法参考
