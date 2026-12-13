# 高通欧加同源机型跨固件解锁后恢复「亮屏传统 Fastboot」逆向技术报告

本文档基于**真我 Q3s（`RMX3461`，早期通过跨刷国行 OPPO K9s `PERM10` 深度测试解锁）**上的实机排障与 `SM7325`（骁龙 778G / `lahaina`）固件反汇编，完整记录跨固件解锁 Bootloader 后传统 Fastboot 丢失的底层机制、各分区权限边界、新旧深度测试服务端协议差异、基带射频映射核查，以及对同源机型（OPPO K9s、OPPO K10 活力版、海外版 realme 9 5G SE、一加 Nord CE 3 5G）与其他骁龙平台的扩展参考分析。

> [!CAUTION]
> **免责声明与研究边界**：
> 1. **风险自担**：底层分区读写与刷机操作存在设备变砖、数据丢失、功能异常及保修失效风险；任何实机操作前请先完成全字库备份，一切操作后果由使用者自行承担，作者不对任何直接或间接损失负责。
> 2. **合法学习与安全研究用途**：本报告仅用于系统启动安全研究、软硬件互操作性学习及设备合法所有人对本人自有设备的排障恢复，严禁用于非法解锁他人设备或任何商业牟利及违法用途。本报告为独立第三方个人技术研究，与 OPPO、realme（真我）、OnePlus（一加）、欢太科技（HeyTap）及高通（Qualcomm）等厂商无任何隶属、授权或背书关系。
> 3. **实测范围声明**：**本项目配套工具与实机恢复流程目前仅在「真我 Q3s（跨刷国行 K9s 解锁）」单台设备上完成实机测试；同平台其他 `SM7325` 机型及其他高通骁龙平台机型均尚未进行实机测试**（文中涉及其他机型的部分仅基于共用固件反汇编与协议探测提供理论参考）。文中涉及具体单机的芯片序列号与 IMEI 均使用示例占位符（如 `0x1234abcd` / `1234abcd`、`860000******001`），官方公开分发的证书、内置验签公钥及厂商网关域名保留真实实测值以便同行复核。

---

## 一、启动信任链与引导分区的修改边界

### 1. 为什么解锁 Bootloader 后仍不能直接修改 `xbl.img` 或 `abl.img`

高通平台启动信任链分为**硬件根信任校验的前半段**与**BL 解锁状态控制的后半段**：

- **前半段（`BootROM (PBL)` → `xbl.img` → `abl.img`）受高通硬件 Secure Boot 校验**：
  SoC 出厂时在熔丝（QFPROM）中烧录了根公钥哈希（实测本机 `secureboot_state = 1`）。上电后，`BootROM` 先校验 `xbl.img`，`xbl` 再校验 `abl.img` 的 ELF Hash Segment 签名。该校验独立于 Bootloader 解锁状态——直接修改 `xbl.img` 或 `abl.img` 中的字节会导致其签名校验失败，无法正常进入 `abl`（通常会回落至 `9008` EDL 模式）。
- **后半段（`abl.img` → `vbmeta` / `boot.img` / Android 系统）受 `lock_state` 控制**：
  常规所说的“解锁 BL”（RPMB 中 `lock_state = 0`），允许 `abl` 在 `vbmeta` 禁用验证后加载自定义内核（如第三方 `boot.img`）以及修改后的系统/移植包分区（如 `super` 动态分区内的系统镜像）。

### 2. 用户态 `Fastbootd` 与传统 `Bootloader Fastboot` 的区别

- **Fastbootd（`adb reboot fastboot`）**：实际已经跑完 `abl` 正常引导流程，进入 Linux 内核与用户态 `fastbootd` 进程。因此它不经过 `abl` 的 Fastboot 门禁，屏幕显示由内核 DRM 驱动接管，但仅适合操作 `super` 动态逻辑分区，无法执行 `fastboot boot` 或刷写受限底层物理分区。
- **传统 Bootloader Fastboot（`adb reboot bootloader` / 音量下 + 电源）**：停留在 `abl`（UEFI `LinuxLoader`）内部（USB `18d1:d00d`，`is-userspace: no`），此时 Linux 内核尚未加载，屏幕点亮完全依赖上一级 `xbl` 初始化好的 UEFI 帧缓冲。

---

## 二、`xbl` 亮屏白名单与 `abl` 准入门禁反汇编分析

对 `SM7325` 平台 `xbl.img` 与 `abl.img` 解压 UEFI Firmware Volume 后反汇编，可完整定位屏幕供电与 Fastboot 放行的两套独立逻辑。

### 1. `xbl.img` → `DisplayDxe`（`0xa04c`）：`ocdt` 决定 LCD 是否上电亮屏

- `ocdt`（128 KB 项目配置分区，`OCDT` 头 + 52 字节半字节交换与 7 字节周期密钥 `76 56 97 96 87 57 56` XOR 混淆载荷）**无高通 Secure Boot 签名**，可跨同平台机型刷写或重打包。解密原厂国行 Q3s 与海外印度版 9 5G SE 的 `ocdt.img` 可见，其内部仅包含 3 个非零 `uint32` 字段：`Project`（国行 `21644` / 印度版 `21695`）、`Dtsi = 21643`、`Audio = 21643`。
- `xbl` 中的 UEFI 显示驱动 `DisplayDxe`（`0xa04c`）读取 `ocdt->Project` 项目号，**仅对本套同源平台的 8 个 LCD 项目号执行面板与背光上电初始化**：
  - `21071`（OPPO K9s）
  - `21075`（OPPO K10 活力版）
  - `21612`、`21643`、`21645`
  - `21644`（真我 Q3s 国行）
  - `21695`（realme 9 5G SE 印度版）
  - `22831`（OPPO K10x）
- 当 `ocdt->Project` 不在上述 8 个项目号之内时，测试基线的 `xbl` 不会初始化这块 LCD 面板，进入 `abl` 后屏幕黑屏无显示。

### 2. `abl.img` → `FastbootInit`（`0x21fd0`）：欧加传统 Fastboot 双分支门禁

与原生 AOSP/CAF 高通 `abl` 不同，欧加修改了 `FastbootInit`（`0x21fd0` → `0x22008: bl 0x598b0`）：**即便 `lock_state == 0`（已解锁），每次进入传统 Fastboot 仍必须通过 `fastboot_unlock_verify`（`0x598b0`）的两条放行分支之一**，否则在 `0x22040` 打印 `fastboot_unlock_verify error and reboot.` 并调用 `0x297c0` 直接重启进系统。

#### 分支 A：一加项目号免检分支（`0x59904: bl 0x5a488`）
- `is_oneplus_project`（`0x12ef0` → `0x64453`）硬编码了 7 个一加项目号（`19815`、`19825`、`2085A`、`20854`、`20852`、`2080A`、`22867`，其中 `22867` 即后期部分玩家跨刷免深测直解所用的一加 Nord CE 3 5G `CPH2569`），结合产品核对表（`0x59af8` / `0x7bd0c`）允许一加项目号免深度测试凭证进入传统 Fastboot。
- 其中 `Project = 20852`（一加 9R 项目号）位于 `is_oneplus_project` 白名单内且未列入 `0x7bd0c` 的 RPMB `model_name` 核对表，因此将 `ocdt` 改为 `20852` 可在无任何凭证的情况下进入真正的传统 Fastboot（实测 `18d1:d00d`、`is-userspace: no`、`unlocked: yes`）。
- **局限性与不建议常驻的静态分析依据**：
  1. **显示侧（`abl` 反汇编与本机 `devinfo` 核查）**：`abl` 内置的上述 7 个一加项目号均为 OLED 机型，与 `xbl` `DisplayDxe` 的 8 个 LCD 项目号无交集；在本机测试基线上刷入 `20852` 后，传统 Fastboot 阶段无屏幕显示，且因 `xbl` 跳过面板探测导致 `abl`（`0x36bd8` `DisplayPanelConfiguration` → `0x40310` `devinfo+0xa08` 在原机备份中为全 `0`）未获取 35 选 1 的屏幕面板参数，若不刷回原 `ocdt` 直接引导进 Android，可能同样导致屏幕无法正常点亮。
  2. **基带射频与 `odm` 属性侧（固件二进制静态核查，未在 `20852` 下进系统实测）**：检索原厂 Q3s `modem_a.img`（偏移 `0x6939f18`，25 项）与 K10 活力版 `modem.img`（偏移 `0x745be30..0x745bf28`，31 项，紧邻 `oem_mcfg_proc.c` `"loading nv file, rf_id 0x%2x"`）可见，基带固件内置了一张 `project_id -> rf_id` 射频映射表，其中 `21075/21643/21644/21645/21695/22831` 均映射到 `oplusstanvbk.img`（`OEMNVBK`）静态射频 NV 分区所绑定的 **`rf_id = 0x09`**，而 `20852` 未出现在这两版 `modem.img` 的映射表中；同时 `/odm/etc/build.prop`、`/odm/bin/self-init` 与 `/odm/bin/hw/mdm_feature` 也会读取 `ro.boot.prjname` 匹配双卡与项目配置。注：本工程在阶段 0 Fastboot 验证后即当场刷回了原 `ocdt`，**并未在 `ocdt=20852` 状态下引导进入 Android 实机测试显示与信号表现**；为稳妥起见，建议仅将其作为临时跳板并在退出 Fastboot 前刷回原 `ocdt`（详见 [`docs/unlock-routes-and-gateways.md`](unlock-routes-and-gateways.md) 第四节）。

#### 分支 B：OPPO / 真我官方 316 字节深度测试凭证验签（`0x59968` → `0x596a8`）
- 所有 8 个 LCD 项目号均走此分支。
- **关键事实**：反汇编 `0x598b0` 至 `0x59808` 全程确认，**分支 B 完全不读取也不核对 `ocdt->Project`，亦不关心当前 Android 系统刷的是哪款 ROM**。它仅从 `oplusreserve1` 第 `1114` 个 4 KB 块（`0x45a * 0x1000 = 0x45a000`，`0x5a560: mov w1, #0x45a`）读取 `316` 字节（`0x13c`）结构体：

| 字节偏移 | 长度 | 示例值 | `abl` 校验逻辑 |
| :--- | :--- | :--- | :--- |
| `0x000..0x0ff` | 256 B | `<256B RSA Sig>` | 服务端 RSA-2048 PKCS#1 v1.5 SHA-256 签名 |
| `0x100..0x107` | 8 B | `"1234abcd"` | 小写十六进制芯片序列号，`0x59a70` 与硬件 SoC 序列号比对 |
| `0x108..0x10b` | 4 B | `"0002"` | 结构版本头；前两字节为 `"00"`（`0x30, 0x30`）时命中 `0x596c4` `"use the new struct."` 分支 |
| `0x10c..0x12b` | 32 B | `"1000...0000"` | 权限位字段；`0x59704` 强制检查 `token[0x10c] == '1'`（`0x31`） |
| `0x12c..0x13b` | 16 B | `"PERM10##########"` | 签发凭证时绑定的机型代号，不足 16 字节由服务端以 `'#'`（`0x23`）右填充 |

- **`#` 右填充机型名的精确比对指令（`0x59520`）**：
  在 `0x59588` 调用 `get_model_name_from_rpmb(rpmb_buf, &model_name_len)` 从 RPMB 读取机型名及实际有效长度（例如 `"PERM10"` 返回 `model_name_len = 6`），随后在 `0x59618..0x59624` 执行：
  ```text
  0x59618: ldur w2, [x22, #-28]   ; w2 = model_name_len (例如 6)
  0x5961c: add  x1, x20, #0x12c   ; x1 = token + 0x12c ("PERM10##########")
  0x59620: mov  x0, x21           ; x0 = rpmb_model_name ("PERM10")
  0x59624: bl   0x5a538           ; strncmp(rpmb_model_name, token + 0x12c, model_name_len)
  ```
  只比对前 `model_name_len` 个字节，匹配则打印 `the model name is match`。
- **双 RSA-2048 官方公钥验签（`0x5a768` → `0x5ab50`）**：
  对于 `"00"` 新结构，`0x59720..0x597a8` 将 `0x100..0x13b` 共 **60 字节**（包含末尾的 `#` 填充字节）原样拼入待验签缓冲区，使用 UEFI `gEfiHashAlgorithmSha256Guid` 计算 SHA-256，并依次尝试 `abl` 内置的两把 2048 位官方公钥（共用 `0x78bc4` 处的指数 `0x010001 = 65537`）进行 `RSA PKCS#1 v1.5` 验签：
  - 公钥 #1（PE 偏移 `0x789c4`）：模数首字节 `de:c0:a6:bb:5e:a0:fb:cc...`，SPKI SHA256 `00d1dadccd7815726e8ce6a239ad072d65a3991265f23e5dd925b16c22d2064c`
  - 公钥 #2（PE 偏移 `0x78ac4`）：模数首字节 `c2:e1:e9:48:34:f1:3b:cb...`，SPKI SHA256 `b8c4bda8ff97a8178cf7a0f44b8990c062a072d2842300b2cc25eb4597fc167e`
  任一把公钥验签通过即进入传统 Fastboot。

---

## 三、QSEE `cryptoeng` TA 逆向：为什么 RPMB 保留了解锁机型名且无需修改

每次 Android 系统开机（`vendor.oplus.cryptoeng.need_init=1`）时，`/odm/bin/hw/vendor.oplus.hardware.cryptoeng@1.0-service` 的后台线程 `initial_in_sub_thread`（`0xba38`）都会读取当前系统的 `ro.product.name`，并向 QSEE TEE 发送 `cmd_id = 0x10`。

核查固件需注意区分两个容易混淆的二进制：
1. `oplus_sec.img` 分区（288 KB）：未实际加载的旧版 TA 镜像；
2. `/odm/vendor/firmware/cryptoeng.mdt` + `.b00..b07`（725 KB）：**设备实际加载运行的生产版 QSEE TA**（`vendor.oplus.hardware.cryptoeng@1.0-service` 按搜索路径优先从 `/odm/vendor/firmware` 加载）。

实机通过 `libQSEEComAPI.so`（配合 VNDK v30 `libion.so`）建立会话并反汇编生产版 `cryptoeng.b02` 确认：
1. RPMB `boot_info` 位于偏移 `0x1c00`，总长 `1024` 字节：`+0x04` 为 `secureboot_state`（`1`），`+0x0c` 为 `lock_state`（`0` = 已解锁，`1` = 未解锁），`+0x20` 为 16 字节 `model_name`，`+0x3e0..0x3ff` 为前 992 字节的 SHA-256 校验和。
2. 生产版 725 KB TA 已封禁裸读写命令 `cmd_id = 9` 与 `cmd_id = 10`（实测均直接返回 `ta_status = 10045`）。
3. 该 TA 中用于更新 `model_name` 的命令 `cmd_id = 0x10`（`cryptoeng.b02` `0xac7` → `0x1279` → `0x1295..0x129d`）在写入前强制检查 `lock_state`：
   - 仅当 `lock_state == 1`（**未解锁态**，即设备跨刷至目标解锁固件首次开机时），才允许将当时的系统 `ro.product.name` 写入 RPMB `0x1c00 + 0x20`；
   - 一旦 Bootloader 解锁（`lock_state == 0`），`cmd_id = 0x10` 立即跳转至 `0x9d0` 返回错误码 **`10043`（`0x273b`）**，不对 RPMB 做任何写入。

这解释了本平台跨固件解锁后的现象链：
- 解锁前写入的解锁固件机型代号（例如 `PERM10`）受 TA 解锁态写保护保留在 RPMB 中，常规 9008 刷机或刷入其他原厂包/移植包不会将其覆盖；
- 9008 刷机清零了普通分区 `oplusreserve1` 的 `0x45a000`；
- 因此恢复亮屏传统 Fastboot **无需也不建议触碰 RPMB**，只需向对应服务端取回当初签发的 316 字节解锁凭证写回 `oplusreserve1` `0x45a000`，即可与 RPMB 中保存的 `model_name` 重新闭合验签。

---

## 四、深度测试服务端协议代际差异（OPPO 国行 v2 vs 一加 / 欢太 v3）

实测对比确认，欧加体系下的深度测试后端按品牌、地区与系统代际拆分为多套互不互通的网关（包含国行 OPPO v2 `ilk.apps.coloros.com`、国行真我 v2 `lk.realmemobile.com`、海外真我 AWS 新加坡 v1/v2 `lkf.realmemobile.com` 以及新款一加 ColorOS 16+ v3 `lk-oneplus-cn.allawntech.com`；全部网关的存活实测与海外真我免登录 v1 协议规范详见姊妹篇报告 [`docs/unlock-routes-and-gateways.md`](unlock-routes-and-gateways.md)）。其中本工具代码覆盖的两代欢太账号鉴权协议对比如下：

| 对比维度 | OPPO 国行 v2 网关（K9s 及国行 OPPO 老机型适用） | 一加 / ColorOS 16+ v3 网关（`mikoker/deeptest` 默认） |
| :--- | :--- | :--- |
| 网关地址 | `https://ilk.apps.coloros.com/api/v2/` | `https://lk-oneplus-cn.allawntech.com/api/v3/` |
| 历史解锁码接口 | `POST /api/v2/check-approve-result`（状态：`get-all-status`） | `POST /api/v3/get-history-unlock-code` |
| 传输层加密 | 随机 32B `ek`，请求/响应 `AES-256-CTR(key=ek, iv=MD5(ek))`；HTTP 头 `key:` 为 `lk_unlock.crt` `RSA-PKCS1v1.5(base64(ek))` | `/crypto/cert/upgrade` 动态协商，P-256 ECDH + HKDF-SHA256 + `AES-256-GCM`（`x-otci-cipherInfo`） |
| `udid` 字段语义 | **15 位 IMEI**（通常为卡槽 0 / IMEI 1） | Oplus `StdId` GUID（`com.heytap.openid`） |
| `token` 字段来源 | 欢太登录返回的 `secondaryTokenMap["com.coloros.deeptesting"]` | `biz_auth` 业务 `accessToken` 或 `secondaryTokenMap` |
| K9s 解锁设备实测返回 | **`code=200, msg=SUCCESS`，一次性返回 632 位 hex `unlockCode`** | `code=-1018, msg=不存在解锁码` |

其中 OPPO v2 网关加密证书 `oppo_v2_lk_unlock.crt` 提取自官方签名版 `com.coloros.deeptesting` `1.1.0`（APK 签名证书 SHA256 `fc98dae63ad39626c8c67fbe83f2f06f74932a9cd146b92cecfc6a047a904386`，证书 `CN=coloros.com`，文件 SHA256 `597a77c50cd550cb51eb415d73809ef0fef570141269a4a92363211c8e98abf0`）。

---

## 五、附录：传统 Fastboot 界面两处“空白显示”的原生原因

恢复亮屏传统 Fastboot 后，主菜单与子菜单中有两处字段为空，反汇编 `abl.img` 均确认为出厂原生行为，并非故障：

1. **主界面 `BOOTLOADER VERSION` 与 `BASEBAND` 为空**
   在 Fastboot 下执行 `fastboot getvar version-bootloader` 与 `fastboot getvar version-baseband`，`abl` 返回值本身即为空字符串——高通 `lahaina` 平台欧加 `abl` 未填充这两个展示变量。
2. **点开 `Show barcode` 后 `IMEI:` 为空**
   - 反汇编 `abl.img` 菜单处理函数（`0x39c20` → `0x39c4c: bl 0x1a0d8` → `0x39c84: bl 0x5c770`）可见：`Show barcode` 调用 `GetParamIMEI`（`0x1a0d8`）获取 15 位 IMEI 字符串后交给 `draw_barcode`（`0x5c770`）绘制条形码。
   - `GetParamIMEI`（`0x1a12c..0x1a13c`）硬编码调用 `get_param_by_index_and_offset(SID = 0x134, offset = 0x80, buf, 15)`（`0x16588`），仅从**一加专有的加密 `param` 分区**（`SID = 308`、偏移 `0x80`）读取 IMEI。
   - 核对本套同平台 OPPO / 真我测试机型的 UFS GPT 分区表，**分区表中不存在 `param` 分区**（其双卡 IMEI 加密存储于高通基带 NV 分区 `modemst1/2`、`fsg`、`oplusstanvbk` / `oplusdycnvbk` 中，进入 Android 系统后由 MPSS 基带固件解密）。因此在原厂固件或同平台 OPPO / 真我固件下，`GetParamIMEI` 在 Bootloader 阶段读取不到 `param` 分区并返回空串，`Show barcode` 不会显示 IMEI。

---

## 六、向其他高通骁龙欧加平台迁移适配的通用核查清单（架构参考，未实测）

> [!WARNING]
> **未测试声明**：本项目目前**仅在真我 Q3s（`RMX3461`，跨刷国行 K9s 解锁）上完成实机验证，其余同平台机型及其他处理器平台机型均尚未实机测试**。以下核查步骤基于欧加高通平台（如 `SM7325` 同源机型及 `SM8250`、`SM8350`、`SM8450/8475`、`SM8550`、`SM8650` 等代际）共用 UEFI `LinuxLoader`（`abl`）与 `QSEE cryptoeng` 框架的共性整理，仅供具备固件反汇编与救砖能力的研究者参考，切勿在未核实目标机型二进制前直接刷写分区。

若其他高通骁龙欧加机型在正规深度测试解锁（或同芯片同源机型跨刷解锁）后因 9008 线刷抹除 `oplusreserve1` 而丢失传统 Fastboot，迁移评估时须逐项核查以下 4 点：

1. **利用 `oplusreserve1` 引导日志反推 RPMB 内冻结的 `model_name` 长度**
   对于不确定当初使用哪款固件解锁的设备，导出 `/dev/block/by-name/oplusreserve1` 后可直接检索 `abl` 写入的引导日志：
   ```bash
   strings oplusreserve1_bak.img | grep -E "model_name_len|product name|fastboot_unlock|use the new struct"
   ```
   输出的 `model_name_len = N` 即为 RPMB `0x1c00 + 0x20` 中保存的机型代号字节数（例如在 `SM7325` 上，`6` 对应 `PERM10`，`7` 对应 `RMX3461` 或 `CPH2569`；在其他平台上，`6` 可能对应 `PGGM10` / `PLK110`，`7` 可能对应 `RMX3300` 等，可据此排除长度不匹配的候选机型代号）。
2. **提取目标机型 `abl.img` 的官方 RSA-2048 验签公钥并核对块偏移**
   - 运行 `extract_abl_pubkeys.py /path/to/abl.img --out-dir certs` 自动解压 UEFI LZMA 固件卷并导出该平台内置的 RSA-2048 模数对（特征为连续两个 256 字节大端模数后紧跟 3 字节指数 `01 00 01`）。
   - **必须反汇编核对块偏移**：在解压出的 `abl.efi` 中检索日志串 `"fastboot_unlock_verify"` 定位读取函数，确认目标平台是否仍从 `oplusreserve1` 第 `0x45a`（`1114`）个 4 KB 块（`mov w1, #0x45a` → `0x45a * 4096 = 0x45a000`）读取 316 字节凭证，切勿未经反汇编确认直接按 `seek=1114` 写入其他平台的分区。
3. **核对目标机型 `xbl.img`（或 `xbl_config.img`）的 `DisplayDxe` 亮屏项目号**
   对于跨刷了其他地区或同芯片同源机型 `ocdt` 的设备，若需确保传统 Fastboot 亮屏，需保证当前 `ocdt->Project` 位于该机型 `xbl` `DisplayDxe` 支持的面板初始化项目号列表中（同屏同源机型通常共享同一组项目号；跨屏幕种类如 LCD 刷 OLED 项目号则会导致 Bootloader 阶段甚至内核阶段黑屏）。
4. **定位固件中实际加载生效的 `cryptoeng` TA 二进制**
   分析 TEE 侧 RPMB 保护逻辑时，切勿直接以独立分区 `oplus_sec.img` 为准；应反汇编 `/odm/bin/hw/vendor.oplus.hardware.cryptoeng@1.0-service`（或新平台 AIDL 版服务）确认其 `QSEECom_start_app` 的固件搜索路径顺序（通常优先加载 `/my_product/vendor/firmware` 或 `/odm/vendor/firmware/cryptoeng.mdt`）。
