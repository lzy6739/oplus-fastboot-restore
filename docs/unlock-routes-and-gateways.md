# 跨固件解锁路线恢复可行性、欧加全球网关存活实测与应急跳板深度报告

> [!CAUTION]
> **免责声明与研究边界**：
> 1. **刷机风险自担**：读写 `oplusreserve1`、`ocdt` 等底层分区及 9008 / Fastboot 操作存在变砖、黑屏、数据丢失、通信异常及失去保修等风险。操作前请务必自行完成全字库备份，所有操作均由使用者自愿承担全部风险与后果，作者不对任何损失负责。
> 2. **仅限合法学习研究**：本报告仅用于系统安全研究、协议互操作性学习与本人合法拥有设备的故障排障，严禁用于非法解锁他人设备或商业牟利。本项目与 OPPO、realme（真我）、OnePlus（一加）、欢太科技（HeyTap）及高通（Qualcomm）无任何隶属、授权或背书关系。
> 3. **实测与参考范围提示**：
>    - **本项目工具与完整恢复流程目前仅在「真我 Q3s（`RMX3461`，早期通过跨刷国行 OPPO K9s `PERM10` 深度测试解锁）」上完成实机测试；其余同源机型（K9s、K10 活力版、海外 9 5G SE、一加 Nord CE 3 5G）及其他处理器机型均尚未进行实机测试。**
>    - 就 **真我 Q3s / OPPO K9s / OPPO K10 活力版 / realme 9 5G SE** 这一批同源机型而言，社区已知常见的跨刷解锁底包主要是**国行 OPPO K9s（`PERM10`）**、**海外版 realme 9 5G SE（`RMX3461`）**与后期**一加 Nord CE 3 5G（`CPH2569`）**三条路线（一般未见通过新款一加或 Reno 其他渠道跨刷解锁的情况）。报告中同时列出的欧加其他品牌/代际网关（国行真我 v1/v2、Find/Reno 系 v2、新款 ColorOS 16+ 一加 v3）用于记录欧加深度测试服务端整体架构，供同机制其他机型研究者参考。

---

## 零、前置结论：为什么解锁后备份过 `oplusreserve1` 就无需联网恢复？

在通过国行 OPPO K9s 或海外版 realme 9 5G SE 深度测试解锁时，点击深度测试 APP 内的「开始深度测试」重启进入 Fastboot 前，APP 已把服务端签发的 **316 字节官方 RSA-2048 签名解锁凭证**写入了 `/dev/block/by-name/oplusreserve1` 分区的 `0x45a000` 偏移处。

后续刷回原厂 Q3s / K10 活力版或刷入第三方固件时传统 Fastboot 之所以损坏，在本文实测场景下是因为 **9008（EDL）线刷包用空白镜像把 `oplusreserve1` 分区覆盖清零了**（而 UFS 硬件安全分区 `RPMB` 未被 9008 擦写且在解锁后受 TA 写保护，仍保留着解锁固件的 `model_name`）。

因此：
1. **事前预防**：刚跨刷解锁完 BL、准备用 9008 刷回目标系统前，若在 9008 `rawprogram0.xml` 中**跳过刷写 `oplusreserve1`**，或者提前把 8 MB 的 `oplusreserve1.img` 备份出来并在 9008 刷机后原样刷回，即可保留解锁凭证。
2. **有旧备份直接离线恢复**：若手头保留了当年刚解锁后未清零的全字库备份，**无需走联网登录与协议拉取流程**，直接将当年备份里的 `oplusreserve1.img` 刷回即可。

下文分析的联网拉取与临时跳板方案，主要面向**当初未保留该状态下 `oplusreserve1` 备份、已被 9008 清零**的已解锁设备。

---

## 一、`SM7325` 三条实际跨刷路线与欧加全系解锁流派恢复可行性总览

### 1. `SM7325` 同源机型族的三条历史跨刷解锁路线

在真我 Q3s、OPPO K9s、OPPO K10 活力版这一批共用同一套内核源码的机型中，由于早期国行 Q3s 与 K10 活力版未开放官方深度测试，玩家实际演化出过**三条**跨刷解锁路线，其恢复可行性截然不同：

| 当初解锁 BL 所走的 `SM7325` 跨刷路线 | RPMB (`0x1c00+0x20`) 保留的 `model_name` | 服务端是否有对应的 316B RSA 签名凭证 | 能否恢复「亮屏常驻」传统 Fastboot | 恢复通道与结论 |
| :--- | :--- | :--- | :--- | :--- |
| **路线 1：9008 刷国行 OPPO K9s（`PERM10`）固件**<br>申请官方深度测试等待审核通过解锁 | `PERM10`<br>（6 字节） | **有**（存储于 OPPO 国行 v2 网关） | **可以（已在真我 Q3s 实机验证）** | 登录当初申请深度测试的欢太账号 → 请求 `ilk.apps.coloros.com/api/v2/check-approve-result` 取回 316B 凭证 → 离线验签后写回 `oplusreserve1` `0x45a000` |
| **路线 2：9008 刷印度版 / 肯尼亚版 realme 9 5G SE（`RMX3461`）固件**<br>通过海外真我深度测试解锁 | `RMX3461`<br>（7 字节） | **当初已签发**（存储于真我海外 AWS 新加坡网关） | **服务器目前仍在线，视后台是否保留当年历史记录而定** | 新申请接口 `applyLkUnlock` 已对 `RMX3461` 返回 `-1002` 下架，但历史查询接口 `lkf.realmemobile.com/realme/v1/checkApproveResult` **仍在线且免账号 Token**；若库表仍保留老记录即可取回 316B 凭证恢复亮屏，若无记录可改用 `ocdt=20852` 临时跳板 |
| **路线 3：后期 9008 刷一加 Nord CE 3 5G（`CPH2569` / 项目号 `22867`）固件**<br>利用一加免深度测试直接 `fastboot flashing unlock` 解锁 | `CPH2569` 等一加代号<br>（7 字节） | **通常不存在**（本地直解未经过深度测试服务器） | **目前暂无已知的亮屏常驻恢复方案** | 需要刷写底层分区时可使用 **`ocdt` `Project=20852` 无屏 USB 传统 Fastboot 临时跳板**，**建议在退出重启前刷回原机 `ocdt`** |

### 2. 扩展参考：欧加其他品牌/代际正规深度测试后 9008 丢 Fastboot 的情况（未实测）

对于非 `SM7325` 平台、通过本机正规深度测试（或其它处理器平台各自的同源跨刷）解锁后因 9008 全量线刷覆盖了 `oplusreserve1` 的设备，按当初签发网关对应如下（迁移前须先阅读 [`docs/technical-analysis.md`](technical-analysis.md) 第六节核对目标平台 `abl`）：

- **其他国行 OPPO Find / Reno / K 系（v2 网关）**：与路线 1 同属 `ilk.apps.coloros.com/api/v2/`，凭证存储机制相同。
- **国行真我 GT / Neo / Q 系（早期 v1 → 现 v2 网关）**：早期国行真我 `lk.realmemobile.com/realme/v1/` 已返回 `404` 下线，现已迁移至同域名 `lk.realmemobile.com/api/v2/`（与 OPPO 国行 v2 共用同一张 `oppo_v2_lk_unlock.crt` 证书与 `AES-256-CTR` 协议），能否取回取决于真我迁移时是否保留了旧审批记录。
- **新款 ColorOS 16+ 一加 / 欧加机型（v3 网关，如一加 15 `PLK110`、一加 Ace 6T 等）**：凭证存储于 `lk-oneplus-cn.allawntech.com/api/v3/get-history-unlock-code`（以 `StdId GUID` 作为 `udid`），实测与老 v1/v2 数据库不互通。

---

## 二、欧加全系六大深度测试生产网关版图与存活实测（2026-12）

通过对官方各版本 `com.coloros.deeptesting` 与真我深度测试 APK 的字节码提取、境内外（国内运营商 DNS 与 Google `8.8.8.8`）双路解析及加密握手发包，确认欧加体系全部深度测试生产网关的真实物理归属与存活状态如下：

| 网关基础 URL | DNS CNAME / 物理机房归属 | 适用品牌与客户端版本 | 传输加密方案 | 当前实测状态（2026-12） |
| :--- | :--- | :--- | :--- | :--- |
| `https://ilk.apps.coloros.com/api/v2/` | `ilk-apps-coloros-coma-86de7.cn-s01.cngw.coloros.com`<br>（中国大陆节点 `120.233.119.15`） | 国行 OPPO 深度测试 `1.1.0`（**OPPO K9s `PERM10`** 及国行 Find/Reno/K 系使用） | `lk_unlock.crt` RSA-2048 PKCS#1 v1.5 + `AES-256-CTR`（`IV = MD5(key)`） | **在线**（`get-all-status` / `check-approve-result` 正常返回历史 316B 凭证） |
| `https://lk.realmemobile.com/realme/v1/` | 中国深圳移动/电信节点<br>（`120.238.145.86` / `119.147.98.134`） | 早期国行真我 v1（Realme UI 2/3/4 旧版，无 `oppo.version.exp`） | `O_NETON` 头 + 10 组固定盐拼接 15 位随机串 `AES-128-ECB` | **已下线**（返回 `HTTP 404: path location is not configured`） |
| `https://lk.realmemobile.com/api/v2/` | 同上（中国深圳节点） | 国行真我深度测试 v2（`DeepTesting-realme.apk`，无 `oppo.version.exp`） | 与 OPPO 国行 v2 完全相同（共用 `CN=coloros.com` 的 `lk_unlock.crt`） | **在线**（加密握手实测 `HTTP 200`，解密返回 `-1007 会员登录状态查询返回错误`） |
| `https://lkf.realmemobile.com/realme/v1/` | `sgp-alwn-fourier-realmemobile-pb-452190309.ap-southeast-1.elb.amazonaws.com`<br>（AWS 新加坡 `ap-southeast-1`，`47.130.189.11` / `13.215.24.59`） | **海外版真我 v1**（印度 `IN` / 肯尼亚 `KE` / 欧版 `EEA` 等带 `oppo.version.exp` 的 Realme UI 2/3/4 固件，**realme 9 5G SE 使用此网关**） | `O_NETON` 头 + 10 组固定盐拼接 15 位随机串 `AES-128-ECB`（**免欢太账号 Token**） | **在线**（`applyLkUnlock` 对 `RMX3461` 返回 `-1002 该机型不支持申请`；`checkApproveResult` **未拦截机型**，返回 `-1008 未提交申请`） |
| `https://lkf.realmemobile.com/api/v2/` | 同上（AWS 新加坡 `ap-southeast-1`） | 海外版真我新版 v2（`DeepTesting-releaseExp-0925.1.apk`，带 `oppo.version.exp`） | 与 OPPO 国行 v2 完全相同（共用同一张 `lk_unlock.crt`） | **在线**（加密握手实测 `HTTP 200`，解密返回 `-1007`） |
| `https://lk-oneplus-cn.allawntech.com/api/v3/` | 中国大陆阿里云/欢太网关 | 新款一加 / ColorOS 16+ 深度测试 `17.0.3+`（不适用于 `SM7325` 老机型） | `/crypto/cert/upgrade` 动态证书 + P-256 ECDH + HKDF-SHA256 + `AES-256-GCM` | **在线**（仅存 v3 新机型数据，查 K9s 等老 v2 机型返回 `-1018 不存在解锁码`） |

---

## 三、专题拆解：海外版 realme 9 5G SE「解锁服务器已关闭」的真相与免登录查询协议

社区普遍流传“印度版 / 肯尼亚版 realme 9 5G SE 的深度测试服务器已经关了”。经解包 6 个历史版本官方真我深度测试 APK 并对海外节点发包实测，真实情况如下：

### 1. 印度版与肯尼亚版统一连接 AWS 新加坡 `lkf.realmemobile.com`

解包 `Deeptest_RUI3.apk`、`deeptest_RUI4.apk`、`DeepTesting-realme.apk`、`DeepTesting-releaseExp-0925.1.apk`、`default.apk`、`-2.apk` 全部 DEX 字符串表确认：
- 客户端内部不存在任何 `in-...` 或按国家拆分的独立服务器域名；
- 所解包版本客户端中按系统属性 Feature `oppo.version.exp`（通过 `PackageManager.hasSystemFeature("oppo.version.exp")` 判断）分流：
  - 国行固件（`false`）→ `https://lk.realmemobile.com/...`
  - 所有海外/外销固件（`true`，涵盖印度 `IN`、肯尼亚 `KE`、欧洲 `EEA` 等）→ **`https://lkf.realmemobile.com/...`**（`lkf` 即 `lk foreign`，境内外 DNS 均 CNAME 至 AWS 新加坡 `sgp-alwn-fourier-realmemobile-pb-452190309.ap-southeast-1.elb.amazonaws.com`）。
- **为什么新加坡节点返回的 JSON `msg` 是简体中文？**
  后端 Java 微服务为国内团队开发后部署在 AWS 新加坡，JSON 里的 `msg` 仅为后端调试说明；海外版 APK 客户端并不直接展示 `msg`，而是按整型 `resultCode` 映射本地英文 UI 文本（例如收到 `resultCode = -1002`，英文界面即弹窗 `"This phone model does not support deep testing."`）。

### 2. 为什么在手机上打开 9 SE 深度测试 APP 会被拦死，而协议请求仍能查库？

使用 `model = "RMX3461"` 及 9 SE 海外版 OTA 版本号（如 `RMX3461_11_A.09_0090_202203102350`、`RMX3461_11.C.05_0050_202211081741`、`RMX3461_EX_11.C.03_2022082721280117`）对新加坡节点实测对比：

1. **提交新申请接口 `POST https://lkf.realmemobile.com/realme/v1/applyLkUnlock`**：
   实测返回 **`{"resultCode": -1002, "msg": "该机型不支持申请"}`**。
   说明真我官方确实已在服务端下架了 `RMX3461` 的新申请通道。这不仅阻止了未解锁新机再用 9 SE 解锁，也导致**当年已用 9 SE 解过锁的老用户**在 9008 刷回 9 SE 新装深度测试 APP 时，因新装 APP 本地状态为空，点击首页申请按钮直接触发 `applyLkUnlock` 撞上 `-1002` 被挡在第一步，在 APP 界面上根本点不到查询审核结果入口。
2. **查询历史审核结果接口 `POST https://lkf.realmemobile.com/realme/v1/checkApproveResult`**：
   传入完全相同的 `model = "RMX3461"`，新加坡服务器**并未返回 `-1002` 拦截机型**，而是正常查询后台审批数据库并返回 **`{"resultCode": -1008, "msg": "未提交申请，请先提交解锁申请"}`**（`acquireClientStatus` 亦正常返回 `resultCode: 0, SUCCESS`）。

### 3. 海外真我 v1 免账号查询协议规范（供当年刷 9 SE 解锁的设备核验）

与国行 OPPO K9s 的 v2 接口不同，海外真我 `/realme/v1/checkApproveResult` **不校验欢太账号登录态（无需 `token`）**，仅凭硬件序列号 `pcb` 与 `imei` 查询：

- **接口地址**：`POST https://lkf.realmemobile.com/realme/v1/checkApproveResult`
- **HTTP 请求头**：
  - `Content-Type: application/json; charset=utf-8`
  - `User-Agent: okhttp/3.12.2`
  - `O_NETON`：将明文 `"000000000000000;0;RMX3461;V2.0;;31;1.0.3;WIFI;1.0.1"` 用固定 16 字节密钥 `"netton.client.st"` 做 `AES-128-ECB`（PKCS#5 填充）加密后转为小写十六进制串。
- **请求体与响应体加解密（`params` / `resps`）**：
  - 固定 10 组 8 字节盐表：
    `JUNK = ["oppo1997", "baed2017", "java7865", "231uiedn", "09e32ji6", "0oiu3jdy", "0pej387l", "2dkliuyt", "20odiuye", "87j3id7w"]`
  - 生成 15 字符随机串 `rnd`（首字符为 `'0'..'9'` 的数字 `d`），16 字节 AES 密钥由 `JUNK[d] + rnd[4:12]` 拼接而成；
  - 明文 JSON：`{"pcb":"0x<8位小写序列号>","imei":"<15位IMEI1>","model":"RMX3461","otaVersion":"RMX3461_11.C.05_0050_202211081741","clientStatus":0,"adbDvice":""}`；
  - 请求体：`{"params": Base64(AES_128_ECB_PKCS5(json, key)) + rnd}`；
  - 响应体 `{"resps": "<str>"}`：取末尾 15 字符 `r_rnd`（首字符非数字时下标取 `0`），用 `JUNK[idx] + r_rnd[4:12]` 对 `Base64Decode(resps[:-15])` 做 `AES-128-ECB` 解密即可得到明文 JSON。

**恢复边界说明**：若真我运维仅下架了 `applyLkUnlock` 申请配置而未清空历史已审批表（类似国行 K9s 虽返回 `disable app version` 但仍保留历史 `unlockCode`），则当年用 9 SE 解锁的机器调用该接口即可免登录拿回 632 位 `unlockCode`，经 `deeptest_restore_tool.py verify-offline --expected-rpmb-model RMX3461` 离线验签通过后写回 `oplusreserve1` `0x45a000` 即可恢复亮屏传统 Fastboot；若真我已将新加坡库表中的老审批行一并清空，则只能使用第四节的 `ocdt=20852` 一次性无屏跳板方案。

---

## 四、后期跨刷「一加 Nord CE 3 5G（`CPH2569`）」解锁机型的限制与临时跳板方案

在国行 K9s 审核周期较长、海外 9 5G SE 申请接口返回 `-1002` 下架之后，后期出现了第三条常见解锁路线：通过 9008 跨刷 2023 年发布的**一加 Nord CE 3 5G（海外/印度版型号 `CPH2569`，工程项目号 `22867`，代号 `ziti`，搭载高通骁龙 782G `SM7325-AF`）**固件——该机型使用独立的一加内核源码仓库（与早期 Q3s / K9s / K10 活力版 / 9 SE 不同），因骁龙 782G 属骁龙 778G（`SM7325`）衍生型号，底层引导兼容（在 `SM7325` `abl.img` 的 `is_oneplus_project` 函数 `0x12ef0` → `0x64453` 白名单末尾可直接看到硬编码的 `22867` 项目号），且作为海外 OxygenOS 一加机型无需申请深度测试，开启 OEM 解锁后即可进 Fastboot 执行 `fastboot flashing unlock` 解锁。

### 1. 为什么一加 Nord CE 3 5G 解锁路线目前难以恢复「亮屏常驻」传统 Fastboot

基于对当前测试基线固件（`xbl.img`、`abl.img`、`cryptoeng` TA）的反汇编分析，该路线面临三重限制：

1. **缺乏服务端签发的 316 字节 RSA-2048 解锁凭证**：
   刷入一加 Nord CE 3 5G（`CPH2569`）解锁在本地通过 `fastboot flashing unlock` 完成，未经过欧加深度测试服务器审批，因此没有历史 `unlockCode` 可拉取；在没有厂商 2048 位 RSA 私钥的前提下，无法在本地构造通过 `abl` `0x5a768` 验签的签名数据。
2. **RPMB 中保留了一加代号且受 TA 写保护**：
   解锁前（`lock_state == 1`）在 `CPH2569` 固件上开机时，`cryptoeng` 会将当时系统的机型代号写入 RPMB `0x1c00 + 0x20`；解锁后 `lock_state == 0` 触发本平台生产版 `cryptoeng` TA 的 `10043` 写保护，无法通过常规系统接口改写。
3. **当前基线固件中 LCD 亮屏项目号与一加免检项目号无交集**：
   - 反汇编 `SM7325` `abl.img` 的 `is_oneplus_project`（`0x12ef0`）可见，其内置的 7 个一加项目号（`19815`、`19825`、`2085A`、`20854`、`20852`、`2080A`、`22867`）均为 OLED 机型，与本机 `xbl.img` `DisplayDxe`（`0xa04c`）中的 8 个 LCD 亮屏项目号（`21071/21075/21612/21643/21644/21645/21695/22831`）没有重叠；
   - 在当前这套 `xbl` + `abl` 组合下，`ocdt->Project` 填上述 8 个 LCD 项目号时 `abl` 会走 `fastboot_unlock_verify` 校验 `oplusreserve1` 316 字节凭证（无凭证则重启），而 `xbl.img` 与 `abl.img` 本身带有硬件 Secure Boot 签名无法直接修改代码。

因此在现有已知机制下，通过刷一加 Nord CE 3 5G（`CPH2569`）直解的设备暂无已知的“日常亮屏传统 Fastboot”恢复方法。

### 2. `ocdt`（`Project=20852`）无屏临时跳板原理及不建议常驻进系统的静态依据

虽然难以实现日常亮屏进入传统 Fastboot，但这类机器在需要刷写底层物理分区或执行 `fastboot boot` 时，仍可借助 `is_oneplus_project` 白名单中的 **`20852`**（一加 9R 项目号）作为**无屏 USB 传统 Fastboot 临时跳板**。

#### （1）为什么 RPMB 里存着 `CPH2569`（或其他代号），`Project=20852` 仍可免检放行？
导出 `SM7325` `abl.img` 偏移 `0x7bd0c` 处的一加产品核对表（由 `0x59af8` 调用比对 `ocdt->Project` 与 RPMB `model_name`）可见，表内仅核对了 3 个项目号：
- `0x4d67`（`19815`）：要求 RPMB 匹配 `OnePlus9Pro_*`；
- `0x4d71`（`19825`）：要求 RPMB 匹配 `OnePlus9_*`；
- `0x2085a`（`133210` / `2085A`）：要求 RPMB 匹配 `OnePlus9ProTMO`。

`20852`（以及 `22867` 等）未列入 `0x7bd0c` 核对表，因此 `abl` 会跳过 `fastboot_unlock_verify` 进入传统 Fastboot（实测电脑端可识别 `18d1:d00d`、`is-userspace: no`、`unlocked: yes`）。

#### （2）若不刷回原 `ocdt` 直接引导进 Android 系统的潜在影响（仅静态固件核查，未进系统实测）

本工程在阶段 0 实测 `ocdt=20852` 进入无屏 Fastboot 后即当场刷回了原 `ocdt`，**并未在 `ocdt=20852` 状态下引导进入 Android 系统做实机测试**。从测试基线固件的静态反汇编来看，常驻 `20852` 存在以下两方面失配风险：

1. **屏幕显示参数缺失风险（`abl` 与 `devinfo` 静态核查）**：
   - 本平台 `dtbo.img` 内包含 35 个 DSI 屏幕节点（涵盖多款二供 LCD 与 OLED 面板），正常启动时由 `xbl.img` 的 `DisplayDxe` 探测面板并写入 UEFI 变量 `DisplayPanelConfiguration`，再由 `abl`（`0x36c10`）拼入内核 `cmdline` 供 `msm_drm` 绑定驱动；
   - 当 `ocdt->Project` 为 `20852` 时，`xbl` `DisplayDxe` 跳过 LCD 面板探测，不生成该 UEFI 变量；`abl`（`0x36c38` `Unable to get Panel Config` → `0x40310`）回退读取的 `devinfo` 偏移 `0xa08` 在原机备份中全为 `0x00`，可能导致内核缺少面板选择参数而无法正常点亮屏幕。
2. **基带射频映射表与 `odm` 项目属性失配风险（`modem.img` 与 `odm.img` 静态核查）**：
   - 原厂 Q3s `modem_a.img`（偏移 `0x6939f18`，25 项）与 K10 活力版 `modem.img`（偏移 `0x745be30..0x745bf28`，31 项，位于 `oem_mcfg_proc.c` `"loading nv file, rf_id 0x%2x"` 模块内）的 `project_id -> rf_id` 射频映射表中，`21075/21643/21644/21645/21695/22831` 均映射至 **`rf_id = 0x09`**（对应静态射频备份分区 `oplusstanvbk.img` 内嵌 `VTNV` 数据块的 `rf_id = 0x09`），而 `20852` 未出现在该映射表中；
   - Android `odm.img` 中的 `/odm/etc/build.prop`、`/odm/bin/self-init` 与 `/odm/bin/hw/mdm_feature` 也会按 `ro.boot.prjname` 加载项目属性与单双卡配置。
   - 注：对于 `modemst1/2` EFS 已初始化的设备，未实测首次进系统是否会立即掉信号，但在触发 `oem_mcfg` 射频 NV 同步/重建或项目属性加载时存在失配隐患。

#### （3）推荐的「临时跳板」稳妥操作步骤
1. 提前将当前正常亮屏系统下的 `ocdt`（如国行 `21644` 或印度版 `21695`，大小 128 KB）备份到电脑：`ocdt_orig.img`；
2. 需要用传统 Fastboot 时，在系统 Root 下将 `ocdt_20852.img` 写入 `/dev/block/by-name/ocdt`，执行 `adb reboot bootloader`；
3. 此时手机屏幕无显示，电脑端执行 `fastboot devices` 确认 `18d1:d00d` 在线后，执行所需的底层 `fastboot` 刷写操作；
4. **建议在执行 `fastboot reboot` 之前，先执行 `fastboot flash ocdt ocdt_orig.img` 将原机 `ocdt` 刷回**，再执行 `fastboot reboot` 回到日常系统。
