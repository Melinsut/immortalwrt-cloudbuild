# immortalwrt-cloudbuild

`Melinsut/immortalwrt` 的**云端编译流水线**。本仓库不存源码，只放 workflow 和配置，运行时去 clone 源码树再编，所以体积小、换机型只改一处。

## 怎么用

1. 打开仓库的 **Actions** 页 → 左侧选 **Build ImmortalWrt** → 右侧 **Run workflow**
2. 三个参数：
   - **device**：下拉选机型（默认小米 AX3600 原厂布局）
   - **packages**：额外软件包，空格分隔，例如 `luci-app-passwall luci-app-openclash`
   - **source_ref**：源码分支或 commit，默认 `owrt`
3. 点绿色的 Run workflow。全量编译约 2–3 小时。

编完在 **Releases** 里能直接下载，同时 Actions 页面底部有 artifact（保留 30 天）。

## 文件说明

| 文件 | 作用 |
|---|---|
| `.github/workflows/build.yml` | 编译流水线：克隆源码 → 写 `.config` → feeds → 编译 → 打包 → 发布 → 生成说明页 |
| `scripts/gen_artifacts_doc.py` | 产物说明生成器：编译完成后从本次 Release 的实际数据生成 `firmware-artifacts.html` 并附到 Release。也可本地跑：`python3 scripts/gen_artifacts_doc.py --tag <tag>` |
| `devices.json` | 机型映射表：`显示名 → {target, subtarget, device}`，**下拉框的选项由这里决定** |
| `packages.txt` | 默认编进固件的软件包，每行一个，`#` 开头是注释 |
| `.gitignore` | 忽略本地校验脚本、生成的说明页与本地编译目录 |

## 机型对照

只保留两个型号，都在 `qualcommax/ipq807x` 平台上，每个型号两种分区布局：

| 显示名 | profile | 布局 |
|---|---|---|
| 小米 AX3600 (原厂布局) | `xiaomi_ax3600-stock` | 原厂 U-Boot + 原厂分区 |
| 小米 AX3600 (OpenWrt 扩容布局) | `xiaomi_ax3600` | 扩容分区 |
| 红米 AX6 (原厂布局) | `redmi_ax6-stock` | 原厂 U-Boot + 原厂分区 |
| 红米 AX6 (OpenWrt 扩容布局) | `redmi_ax6` | 扩容分区 |

### 注意命名陷阱

在 qualcommax 平台上，**不带后缀的那个才是扩容布局**，`-stock` 反而是原厂布局。这跟 filogic 平台（`-stock` / `-ubootmod` 成对出现）的习惯正好相反，源码里也是这么定义的：

```make
define Device/xiaomi_ax3600
	DEVICE_VARIANT := (OpenWrt expand layout)   # 扩容布局
...
define Device/xiaomi_ax3600-stock
	$(call Device/xiaomi_ax3600)
	DEVICE_VARIANT := (stock layout)            # 原厂布局
```

**刷错会变砖**。没刷过自定义 U-Boot 的，一律选「原厂布局」。扩容布局要求先刷入自定义 U-Boot，换来的是更大的 overlay 空间。

红米 AX6 的 profile 名是 `redmi_ax6*`，不是 `xiaomi_...`，因为它是继承 AX3600 模板独立定义的（`redmi_ax6` 里写着 `$(call Device/xiaomi_ax3600)`）。

## 刷机路径（AX3600 / AX6）

两台机器同为 IPQ8071A、原厂双 rootfs 分区（mtd12 / mtd13），核心逻辑一致：**把镜像刷到「当前没在用的那个 rootfs 分区」，改启动标志，重启切过去**。

### 第 0 步：解锁 SSH（必做）

原厂固件默认关 SSH，进不去 shell 什么都做不了。两种布局、两个型号都从这里开始。

- **小米 AX3600**：官方 wiki 有完整流程 <https://openwrt.org/toh/xiaomi/ax3600>。需先降级到中国版固件 **1.0.17**，登录 Web 后台从 URL 里拿到 `stok`，再用 `set_config_iotdev` 接口注入命令，依次完成：`nvram set ssh_en=1` → `nvram commit` → 备份并改写 `/etc/init.d/dropbear`（删掉 release 判断）→ 设置 root 密码 → 启动 dropbear。
- **红米 AX6**：同一套注入手法，官方 commit 指向的指引在 <https://openwrt.org/inbox/toh/xiaomi/xiaomi_redmi_ax6_ax3000#ssh_access>
- 验证：`ssh root@192.168.31.1`

> 强烈建议顺手打开串口：`nvram set uart_en=1; nvram set boot_wait=on; nvram commit`。AX3600 原厂**默认禁用 RX**，不开的话万一变砖，连串口都看不到启动输出。

### 第 1 步：看清分区，不要照抄分区号

```
cat /proc/mtd
nvram get flag_boot_rootfs     # 0 = 当前从 rootfs 启动，1 = 从 rootfs_1 启动
```

原厂布局下通常是 `mtd12 = rootfs`、`mtd13 = rootfs_1`，但**必须自己确认**——刷错分区等于直接覆盖正在运行的系统。

### 第 2 步 A：原厂布局（`-stock`）怎么刷

用产物里的 `*-squashfs-factory.ubi`。源码里 `-stock` 把 `ARTIFACTS` 覆盖成空，**不产出 initramfs 版本**，所以是「一次刷入」，不需要中间系统：

```
scp openwrt-qualcommax-ipq807x-xiaomi_ax3600-stock-squashfs-factory.ubi root@192.168.31.1:/tmp/
```

SSH 进去，假设 `flag_boot_rootfs` 是 `0`（那就刷到 mtd13）：

```
ubiformat /dev/mtd13 -y -f /tmp/openwrt-qualcommax-ipq807x-xiaomi_ax3600-stock-squashfs-factory.ubi
nvram set flag_boot_rootfs=1
nvram set flag_last_success=1
nvram commit
reboot
```

返回 `1` 的话全部反过来：刷 `/dev/mtd12`，两个参数都设 `0`。之后升级用 `*-sysupgrade.bin`。

### 第 2 步 B：扩容布局怎么刷

官方文档写的流程分两次：先把 **initramfs** 刷进分区当临时系统，再在临时系统里 `sysupgrade` 正式固件。下面是 AX3600 的命令，AX6 只需把文件名里的 `xiaomi_ax3600` 换成 `redmi_ax6`，命令一字不差。

`flag_boot_rootfs` 为 `0` 时（刷到 mtd13）：

```
ubiformat /dev/mtd13 -y -f /tmp/openwrt-qualcommax-ipq807x-xiaomi_ax3600-initramfs-factory.ubi -s 2048 -O 2048 \
  && nvram set flag_boot_rootfs=1 && nvram set flag_last_success=1 && nvram commit
reboot
```

重启后进的是临时系统，地址变成 **192.168.1.1**。从 LAN 口 SSH 进去，再刷正式固件：

```
sysupgrade -n /tmp/openwrt-qualcommax-ipq807x-xiaomi_ax3600-squashfs-sysupgrade.bin
```

> 已经刷过自定义 U-Boot 的，可以直接在 U-Boot 网页里上传 `.ubi`。但**别直接传 `squashfs-factory.ubi`**，它要先传 `initramfs-factory.ubi`——这是社区里「黄灯常亮」最常见的成因。

### 变砖了怎么救

TFTP recovery：断电 → 按住 reset 通电 → 等系统灯**橙色闪烁** → 路由器通过 DHCP 请求固件，文件名是分到的 IP 的十六进制（`192.168.31.2` → `C0A81F02.img`）。AX3600 的恢复固件是 `miwifi_r3600_firmware_5da25_1.0.17.bin`（型号代码是 r3600，不是 ax3600）。Windows 下也可以用 MiWIFI Repair Tool。

串口救援参数：**115200 8N1，1.8V 电平**——用 3.3V 或 5V 的适配器会烧毁 SoC。

> 以上整理自 OpenWrt 官方 wiki 与 openwrt.git 中 `ipq807x: add Redmi AX6`、`ipq807x: add Xiaomi AX3600` 两个 commit 的安装说明。刷机不可逆，动手前先 `cat /proc/mtd` 对一遍分区。

## 加新机型

编辑 `devices.json` 加一条，再把同一个键加到 `build.yml` 的 `options` 列表里，两处必须完全一致（有校验，不一致会在「解析设备参数」这一步直接报错）。

profile 名怎么查：在源码仓里看 `target/linux/<平台>/image/<子平台>.mk`，找 `define Device/<名字>`，名字去掉 `define Device/` 就是 device 字段。

## 注意

- 流水线里有一步「生成最终配置并核对」，会断言设备 profile 真的生效了。如果这里报错，说明 `devices.json` 里的 target/subtarget 写错了，不会白等两小时
- 源码是 `--depth 1` 浅克隆，跟着上游分支走，不锁定 commit。要复现某次构建，把 `source_ref` 填成当时的 commit sha
