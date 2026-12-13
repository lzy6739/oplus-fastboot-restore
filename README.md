# oplus-fastboot-restore

针对高通骁龙平台欧加系（OPPO / 真我 realme / 一加 OnePlus）设备在「9008 跨刷同源固件解锁 Bootloader → 9008 刷回原版或第三方系统」（或正规深度测试解锁后因 9008 线刷抹除保留分区）导致**传统 Bootloader Fastboot 模式丢失（执行 `adb reboot bootloader` 秒重启回系统）**的宿主机无损恢复工具与完整逆向技术报告。

对于曾通过官方深度测试审批解锁的设备，无需退回 9008 重刷当初解锁用的底包，无需重新提交深度测试申请或等待审核周期，不触碰 `RPMB`、`abl` 与当前系统的 `ocdt`，即可恢复**屏幕正常点亮显示**的传统 Bootloader Fastboot（USB `18d1:d00d`，`is-userspace: no`）。

---

## 免责声明与平台测试范围（必读）

> [!CAUTION]
> **1. 刷机与底层分区操作风险自担**
> 读写手机底层物理分区（如 `oplusreserve1`、`ocdt`）以及执行 Bootloader / 9008（EDL）刷机操作，均存在导致设备无法启动（变砖）、个人数据永久丢失、通信/硬件功能异常或丧失官方保修服务的风险。操作前请务必自行完成全字库与重要数据的完整备份，并严格核对脚本离线验签输出（`"passed": true`）。使用本项目脚本或参照本文档进行的任何操作均属使用者自愿行为，一切风险与直接、间接损失均由操作者本人独立承担，本项目作者与贡献者不承担任何担保或赔偿责任。
>
> **2. 仅限个人合法学习与安全研究用途**
> 本仓库提供的工具代码、协议分析与固件反汇编报告，**仅限用于移动安全研究、Bootloader 启动信任链学习、软硬件互操作性探讨，以及设备合法所有人对本人名下自有已解锁设备的故障恢复**。严禁将本项目用于未经授权解锁他人设备、绕过防盗锁/企业管控、非法刷机改装或任何商业倒卖、牟利及违反所在地法律法规的用途。
>
> **3. 厂商无关与权利归属声明**
> 本项目系独立的第三方个人技术研究记录，与 OPPO（广东欧加通信科技有限公司）、realme（真我）、OnePlus（一加）、广东欢太科技有限公司（HeyTap）及高通（Qualcomm）等公司不存在任何隶属、合作、官方授权或背书关系。文档与代码中提及的品牌名称、机型代号、系统组件与服务器域名均归其各自权利人所有，仅在技术说明的必要范围内作客观指代。

> [!IMPORTANT]
> **实测与适配范围说明**：
> - **本项目工具与完整恢复流程目前仅在「真我 Q3s（`RMX3461`，早期通过跨刷国行 OPPO K9s `PERM10` 深度测试解锁）」单台实机上完成测试与验证；其余所有机型（包括同属 `SM7325` 的其他机型及其他处理器机型）均尚未进行实机测试。**
> - 就 `SM7325`（真我 Q3s / OPPO K9s / K10 活力版 / realme 9 5G SE）这一批共用内核与引导代码的同源机型而言，社区常见的跨刷解锁路线主要是**国行 OPPO K9s（`PERM10`）**、**海外版 realme 9 5G SE（`RMX3461`）**与后期**一加 Nord CE 3 5G（`CPH2569`）**（一般未见通过新款一加或 Reno 其他渠道跨刷解锁的情况）。
> - 文档中对其他 `SM7325` 同源机型、欧加各代际深度测试网关协议（含 Find / Reno 系 v2、国行/海外真我 v1/v2、新款一加 ColorOS 16+ v3）及其他骁龙平台（`SM8250`～`SM8650`）迁移核查清单的分析，均基于固件反汇编与网关协议探测整理，供开发者与同机制设备研究者参考。

---

## 零、事前预防与离线直刷提示（无需联网拉取的情况）

在本文实测的跨刷场景下，传统 Fastboot 在换系统后损坏的直接原因是后续 9008 线刷用空白镜像覆盖了普通分区 `oplusreserve1`（抹掉了偏移 `0x45a000` 处的 316 字节官方签名解锁凭证）：

1. **如果你刚在解锁底包上解完 BL、还没刷回原厂/第三方系统（事前预防）**：
   - 在解锁完毕后先把 8 MB 的 `oplusreserve1` 分区完整备份出来；或者在使用 9008（EDL）刷回原厂包时，在 `rawprogram0.xml` / 刷机工具分区列表中**取消勾选 `oplusreserve1`（跳过不刷它）**，即可避免其中的解锁凭证被覆盖。
2. **如果你手里还留着当年刚解锁完时的全字库备份（离线恢复）**：
   - **无需运行本项目的联网拉取流程**——直接把当年备份里的 `oplusreserve1.img` 刷回手机 `/dev/block/by-name/oplusreserve1`（或提取其中偏移 `0x45a000` 处的 316 字节写回），即可离线恢复传统 Fastboot。

**当初解锁后未保留该状态下 `oplusreserve1` 备份、且已被后续 9008 线刷清零的设备，可参考下文流程尝试从服务端取回历史凭证。**

---

## 一、适用机型、解锁路线与恢复可行性速查

### 1. 硬件平台层次

1. **已实机验证机型**：
   - **真我 Q3s**（`RMX3461`，国行 LCD 项目号 `21644`，早期通过跨刷国行 OPPO K9s `PERM10` 深度测试解锁；仓库已内置本平台官方 `abl` 双验签公钥）。
2. **同源固件参考机型（同属 `SM7325`，基于共用固件代码分析，尚未实机测试）**：
   - 共用同一套内核源码仓库与 `xbl` 8 款 LCD 面板白名单的机型：
     - **OPPO K9s**（`PERM10`，国行 LCD 项目号 `21071`）
     - **OPPO K10 活力版**（`PERM10`，国行 LCD 项目号 `21075`）
     - **realme 9 5G SE**（海外版 `RMX3461`，印度 `IN` / 肯尼亚 `KE` 等 LCD 项目号 `21695`）
     - **OPPO K10x**（`PGGM10`，国行 LCD 项目号 `22831`）及同套 `DisplayDxe` 涵盖的 `21612` / `21643` / `21645`
   - 后期部分玩家跨刷免深测直解所使用的独立一加内核源码仓库、同属 `SM7325-AF`（骁龙 782G）衍生平台的机型：
     - **一加 Nord CE 3 5G**（海外/印度版 `CPH2569`，工程项目号 `22867`，OLED 机型）
3. **跨平台架构参考（其他高通骁龙欧加机型，未实测）**：
   对于其他高通平台（如 `SM8250`、`SM8350`、`SM8450/8475`、`SM8550`、`SM8650` 等）上采用相同 `fastboot_unlock_verify` 机制、正规深度测试解锁后因 9008 线刷抹除 `oplusreserve1` 而丢失传统 Fastboot 的欧加机型，仓库提供了公钥提取脚本 `extract_abl_pubkeys.py` 及迁移核查清单（见 [`docs/technical-analysis.md`](docs/technical-analysis.md) 第六节，**未在其他机型实机测试，仅供参考**）。

### 2. 按「当初解锁 Bootloader 所走路线」对号入座

完整协议分析与全球网关存活实测见 [`docs/unlock-routes-and-gateways.md`](docs/unlock-routes-and-gateways.md)：

| 当初解锁 BL 所走路线 | 代表场景（区分 Q3s 实测与同源/全系参考） | 能否恢复「亮屏常驻」传统 Fastboot | 恢复通道与边界说明 |
| :--- | :--- | :--- | :--- |
| **路线 1：国行 OPPO v2 深度测试解锁** | **真我 Q3s 已实测**：9008 跨刷国行 **OPPO K9s（`PERM10`）** 解锁<br>*同源/全系参考（未实测）*：K10 活力版跨刷 K9s，或其他国行 Find / Reno / K 系深测后 9008 丢 FB | **可以（已在真我 Q3s 实机验证，本工具直接支持）** | 登录原欢太账号，通过本工具直连 OPPO 国行 v2 网关 `ilk.apps.coloros.com/api/v2/check-approve-result` 取回 316B 历史凭证，离线验签后写回 `oplusreserve1` `0x45a000`。 |
| **路线 2：海外 / 国行真我深度测试解锁** | **`SM7325` 跨刷路线**：9008 跨刷印度 / 肯尼亚版 **realme 9 5G SE（`RMX3461`）** 解锁<br>*全系参考*：国行真我 `lk.realmemobile.com/api/v2/` | **海外服务器至今在线，视后台历史审批表是否保留而定** | 实测真我海外 AWS 新加坡网关 `lkf.realmemobile.com` **未关机**：仅新申请接口 `applyLkUnlock` 对 `RMX3461` 返回 `-1002` 下架，历史查询接口 `/realme/v1/checkApproveResult` **仍在线且免欢太账号登录**（协议规范见专项报告第三节）。 |
| **路线 3：后期刷免深度测试一加固件直解**<br>（或原欢太账号遗失） | **`SM7325` 后期常见跨刷路线**：9008 跨刷**一加 Nord CE 3 5G（`CPH2569` / 项目号 `22867`）** 直接 `fastboot flashing unlock` 解锁 | **目前暂无已知的亮屏常驻恢复方案**<br>可走**无屏 USB 传统 Fastboot 临时跳板** | 一加直解未经过深度测试服务器，服务端通常不存在该芯片的 316B 官方 RSA 签名凭证。需刷底层分区时可临时将 `ocdt` 改为 `20852` 进入无屏 USB 传统 Fastboot，**建议在退出重启前刷回原机 `ocdt`**（详见专项报告第四节）。 |
| **附：新款 ColorOS 16+ / 一加 v3 深度测试**<br>*（非 `SM7325` 路线，仅作欧加新协议参考）* | *新平台参考（未实测）*：一加 15（`PLK110`）、一加 Ace 6T 等 v3 协议机型深测解锁后被 9008 抹除保留分区 | **协议层已内置支持（未在 v3 机型实测）** | 本工具底层复用 `mikoker/deeptest` 支持请求 v3 网关 `lk-oneplus-cn.allawntech.com/api/v3/get-history-unlock-code`（传入 `--guid <StdId GUID>`），使用前须先按迁移清单提取并核对目标平台 `abl.img`。 |

---

## 二、故障根因简述

欧加高通平台 `abl` 在进入传统 Fastboot（`FastbootInit`）前设有一道专有门禁：即便设备已解锁（`lock_state == 0`），非一加项目号设备仍必须读取普通分区 `oplusreserve1` 偏移 `0x45a000`（4 KB 块号 `1114`）处的 **316 字节官方签名凭证**，同时与 UFS 硬件安全分区 **RPMB**（`0x1c00 + 0x20`）中保存的 `model_name` 比对机型名并执行 RSA-2048 验签；任一环节失败即打印 `fastboot_unlock_verify error and reboot.` 直接重启。

跨固件解锁后再走 9008 刷机导致传统 Fastboot 失效，主要源于以下机制叠加：
1. **`RPMB` 保留了当初解锁固件的机型代号**：设备跨刷至目标解锁固件后，在上锁态（`lock_state == 1`）首次开机时会将当时的系统 `ro.product.name`（如 K9s 为 `PERM10`，9 5G SE 为 `RMX3461`，一加 Nord CE 3 为 `CPH2569`）写入 RPMB；完成解锁（`lock_state == 0`）后，本平台生产版 TEE `cryptoeng` TA 对改写 `model_name` 的 `cmd_id = 0x10` 开启写保护（返回 `10043`），9008 常规线刷也不会改写 RPMB，因此 RPMB 中继续保留解锁时所用固件的机型代号。
2. **`oplusreserve1` 被 9008 空白镜像清零**：9008 线刷普通分区时将 `oplusreserve1` 偏移 `0x45a000` 覆盖为全 `0`，导致 `abl` 验签不通过。
3. **各品牌与代际深度测试网关数据库相互独立**：实测国行 OPPO v2 网关（`ilk.apps.coloros.com`）、国行真我 v2 网关（`lk.realmemobile.com`）、海外真我网关（`lkf.realmemobile.com`）与新款一加 v3 网关（`lk-oneplus-cn.allawntech.com`）后端数据互不互通，需向**当初签发解锁许可的对应网关**传入匹配的硬件标识（v1/v2 用 `15 位 IMEI`，v3 用 `StdId GUID`）才能取回与 RPMB 中 `model_name` 配对的 316 字节凭证。

---

## 三、目录结构与文档导航

```text
oplus-fastboot-restore/
├── certs/
│   ├── abl_unlock_verify_pubkey_1.pem  # SM7325 abl.img 内置官方验签公钥 #1 (0x789c4)
│   ├── abl_unlock_verify_pubkey_2.pem  # SM7325 abl.img 内置官方验签公钥 #2 (0x78ac4)
│   └── oppo_v2_lk_unlock.crt           # 欧加深度测试 v2 网关通用请求加密证书 (CN=coloros.com)
├── docs/
│   ├── technical-analysis.md           # 启动信任链、xbl/abl/TA/modem 反汇编与跨骁龙平台迁移参考报告
│   └── unlock-routes-and-gateways.md   # 解锁路线可行性、欧加全球网关存活实测与一加 Nord CE 3 / 20852 跳板报告
├── deeptest_restore_tool.py            # 欢太登录、v2/v3 历史凭证拉取、离线 RSA 验签与 4K 块构造工具
├── extract_abl_pubkeys.py              # 从高通欧加 abl.img 自动解压提取内置 RSA-2048 验签公钥脚本
├── requirements.txt                    # Python 依赖清单
└── LICENSE                             # MIT 许可证
```

---

## 四、标准恢复步骤（基于真我 Q3s 跨刷国行 K9s `PERM10` 深度测试解锁实测）

**前置条件**：当前系统具备 Root 权限、ADB 连接正常，且持有当初申请深度测试时的欢太账号。

### 1. 初始化独立虚拟环境

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

> **其他高通平台参考提示（未实测）**：仓库默认内置 `SM7325` 平台的 `abl` 验签公钥。若在理解风险的前提下向其他同机制骁龙欧加机型迁移研究，须先从该机型当前固件导出 `abl.img` 提取对应验签公钥（并按 [`docs/technical-analysis.md`](docs/technical-analysis.md) 第六节核对 `0x45a` 偏移）：
> ```bash
> .venv/bin/python -B extract_abl_pubkeys.py /path/to/your/abl.img --out-dir certs
> ```

### 2. 全量备份 `oplusreserve1` 并自检 RPMB 冻结的机型名长度（必做）

连接手机 USB 调试，导出完整的 8 MB `oplusreserve1` 原始备份并核对双端 SHA256：

```bash
adb shell "su -c 'dd if=/dev/block/by-name/oplusreserve1 bs=4096 2>/dev/null | sha256sum'"
adb shell "su -c 'cat /dev/block/by-name/oplusreserve1'" > oplusreserve1_bak.img
sha256sum oplusreserve1_bak.img
```

确认双端 64 位 SHA256 完全一致且文件大小为 `8388608` 字节。

> **二手设备 / 不确定当初走哪条路线解锁时的自检技巧**：
> `abl` 每次启动都会向 `oplusreserve1` 写入引导日志，可直接从备份镜像中检索 `model_name_len`：
> ```bash
> strings oplusreserve1_bak.img | grep -E "model_name_len|product name|fastboot_unlock" | tail -n 10
> ```
> 在 `SM7325` 这一批机型中：`model_name_len = 6` 对应 `PERM10`（跨刷国行 K9s 解锁）；`model_name_len = 7` 对应 `RMX3461`（跨刷海外 9 5G SE 解锁）或 `CPH2569`（后期跨刷一加 Nord CE 3 5G 直解）。

### 3. 登录当初申请深度测试的欢太账号

所有会话与 Token 均以 `0600` 权限保存在当前目录 `.cache/` 下（已加入 `.gitignore`，不污染 `~/.config/`；脚本默认清除环境变量中的代理以直连国内欢太服务器）：

```bash
# 使用手机号发送验证码（或改用 --email 绑定邮箱；--model 填当初解锁时的机型代号）
# 若触发滑块验证，本地浏览器会自动打开 http://127.0.0.1:2137/captcha.html，手动滑过即可
.venv/bin/python -B deeptest_restore_tool.py login --phone '13800000000' --model PERM10

# 提交收到的 6 位验证码（若账号开启了二次密码保护，终端会提示隐藏输入一次欢太登录密码）
.venv/bin/python -B deeptest_restore_tool.py verify 123456 --model PERM10
```

### 4. 拉取历史 316 字节解锁凭证并执行离线 `abl` RSA-2048 验签

将 `--model` 设为**当初解锁时刷入固件的 `ro.product.name`**（跨刷国行 K9s 解锁填 `PERM10`）：

```bash
.venv/bin/python -B deeptest_restore_tool.py query --model PERM10
```

脚本会通过 ADB 自动读取本机 `/proc/oplusVersion/serialID`（`chipId`）与双卡槽 15 位 `IMEI`（终端自动脱敏显示），查询历史 316 字节凭证保存至 `.cache/unlock_code_316.bin`，并立即用 `certs/abl_unlock_verify_pubkey_*.pem` 执行离线验签。

**安全红线**：只有看到 JSON 报告末尾 `"passed": true`（长度 `316` 字节、内嵌序列号与本机一致、解锁标志位 `'1'`、内嵌机型名前缀与 RPMB 预期值一致、RSA-2048 签名验证 `true`）后，才允许进入下一步写入分区。

### 5. 构造 4 KB 对齐块并定点写回 `oplusreserve1` 偏移 `0x45a000`

基于第 2 步导出的 `oplusreserve1_bak.img` 构造第 `1114` 块（偏移 `0x45a000..0x45afff`，仅替换前 316 字节，保留后 3780 字节原内容）：

```bash
.venv/bin/python -B deeptest_restore_tool.py build-4k-block \
  --backup oplusreserve1_bak.img \
  --expected-rpmb-model PERM10 \
  --output .cache/blk1114_unlock.bin
```

推送并按 4 KB 块对齐写入手机 `oplusreserve1` 第 `1114` 块，清空页缓存后直接从物理闪存回读核验 SHA256：

```bash
adb push .cache/blk1114_unlock.bin /data/local/tmp/blk1114_unlock.bin
adb shell "su -c '
set -e
dd if=/data/local/tmp/blk1114_unlock.bin of=/dev/block/by-name/oplusreserve1 bs=4096 seek=1114 count=1 conv=notrunc,fsync
sync
blockdev --flushbufs /dev/block/by-name/oplusreserve1
echo 3 > /proc/sys/vm/drop_caches
dd if=/dev/block/by-name/oplusreserve1 bs=4096 skip=1114 count=1 2>/dev/null | head -c 316 | sha256sum
rm -f /data/local/tmp/blk1114_unlock.bin
'"
sha256sum .cache/unlock_code_316.bin
```

确认回读出的 316 字节 SHA256 与本地 `.cache/unlock_code_316.bin` 完全一致。

### 6. 重启实机验证亮屏传统 Fastboot

```bash
adb reboot bootloader
fastboot devices
fastboot getvar is-userspace
fastboot getvar unlocked
```

当手机屏幕正常点亮显示传统 Fastboot 菜单，且电脑端 `is-userspace` 返回 `no`、`unlocked` 返回 `yes` 时即恢复成功。执行 `fastboot reboot` 即可正常回到系统。

> **后续 9008 线刷保存提示**：请将生成的 `.cache/unlock_code_316.bin`（或写好凭证后的整份 `oplusreserve1.img`）与本机字库备份一并妥善留存。只要芯片序列号与 RPMB 机型名未变，该凭证即可继续通过 `abl` 验签；日后若再次使用 9008 线刷，取消勾选 `oplusreserve1` 或刷后将该备份写回即可，无需再次联网查询。

---

## 五、常见现象说明

1. **传统 Fastboot 主界面 `BOOTLOADER VERSION` 和 `BASEBAND` 为空**
   高通 `SM7325`（`lahaina`）平台欧加原厂 `abl` 未向这两个显示字段赋值（执行 `fastboot getvar version-bootloader` 与 `fastboot getvar version-baseband` 返回值本身即为空字符串），属出厂原生表现。
2. **Fastboot 菜单点开 `Show barcode` 后 `IMEI:` 显示为空**
   反汇编 `abl.img`（`0x39c20` → `GetParamIMEI` @ `0x1a0d8`）确认：该菜单项硬编码调用 `get_param_by_index_and_offset(SID=0x134, offset=0x80)` 读取**一加机型独有的 `param` 分区**。OPPO 与真我机型的 GPT 分区表中不存在 `param` 分区（IMEI 仅加密保存在高通基带 NV 分区 `modemst1/2`、`fsg`、`oplusstanvbk` / `oplusdycnvbk` 中，须进入系统加载基带固件后才能解密），因此在 Bootloader 阶段无法读出 IMEI，属正常现象。

---

## 致谢与参考

- [mikoker/deeptest](https://github.com/mikoker/deeptest)：HeyTap CN UserCenter 登录与 DeepTesting v3 协议客户端实现
- [turistu/rmx3474-rooting](https://github.com/turistu/rmx3474-rooting)：OPPO `com.coloros.deeptesting` 1.1.0 v2 与海外真我 v1 接口结构研究
- [koaaN/DeepTest2.0](https://github.com/koaaN/DeepTest2.0)：欢太二次密码验证（Hybrid Verification）流程参考

---

## 许可证

本项目原创脚本与技术文档采用 [MIT License](LICENSE) 发布。请严格遵守本文开头的**免责声明**，仅在您本人合法拥有所有权的设备上用于学习与故障恢复研究，切勿提交或公开任何包含个人 Token、IMEI、序列号或 `.cache/` 目录的文件。
