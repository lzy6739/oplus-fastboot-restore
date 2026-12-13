#!/usr/bin/env python3
"""
OPPO / Realme / OnePlus DeepTesting Unlock Credential Recovery & Offline Verifier
=================================================================================
Host-side recovery toolkit for Qualcomm Oplus devices that lost traditional Bootloader
Fastboot mode after cross-firmware unlocking and 9008 (EDL) re-flashing:

1. Authenticate with HeyTap CN UserCenter (storing 0600 tokens strictly in local .cache/).
2. Query historical 316-byte (632-hex) bootloader unlock credentials across both:
   - OPPO CN v2 gateway (https://ilk.apps.coloros.com/api/v2/check-approve-result, RSA+AES-256-CTR)
   - HeyTap/OnePlus CN v3 gateway (https://lk-oneplus-cn.allawntech.com/api/v3/get-history-unlock-code, ECDH+AES-256-GCM)
3. Perform exact offline RSA-2048 PKCS#1 v1.5 SHA-256 signature & field verification
   against the official public keys extracted from Qualcomm abl.img BEFORE touching device storage.
4. Build an aligned 4096-byte block (block #1114 / offset 0x45a000) from a local oplusreserve1
   backup image, gated by mandatory offline RSA signature verification.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import base64
import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import requests
from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from deeptesting.captcha_handler import solve_captcha
from deeptesting.client import DeepTestingClient
from deeptesting.errors import DeepTestingError, HeyTapApiError, ProtocolError
from deeptesting.heytap_auth import HeyTapAuthClient, SecureJsonCache
from deeptesting.heytap_models import (
    HeyTapConfig,
    HeyTapDeviceProfile,
    LoginChallenge,
    LoginSession,
    PrimaryAccountToken,
)
from deeptesting.heytap_transport import HeyTapV1Transport
from deeptesting.models import BusinessToken, DeviceProfile
from deeptesting.private_file import atomic_write_private


BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / ".cache"
CERTS_DIR = BASE_DIR / "certs"
DEFAULT_V2_CERT = CERTS_DIR / "oppo_v2_lk_unlock.crt"
RESERVE_OFFSET = 0x45A000  # 4096-byte block #1114
SCENE_ID = "63GpVxAJXBp3TcCARNDa"

# Default OTA string presets by unlock model (can be overridden via --ota-version)
DEFAULT_OTA_PRESETS: dict[str, list[str]] = {
    "PERM10": [
        "PERM10_11.A.12_0120_202111262259",
        "PERM10_11.C.09_1090_202206180005",
        "PERM10_11.F.17_2170_202305161808",
    ],
}

OPPO_V2_BIZ_CONFIGS = [
    {
        "label": "oppo-dt-1.1.0-keyA",
        "biz_package": "com.coloros.deeptesting",
        "biz_package_sign": "d6a6fca6cc19e84bc4b32a4e9ea6125c",
        "biz_version": "1.1.0",
        "biz_app_id": "19000130",
        "biz_app_key": "4900734c010240a846af4887983ab420",
    },
    {
        "label": "oppo-dt-1.1.0-keyB",
        "biz_package": "com.coloros.deeptesting",
        "biz_package_sign": "d6a6fca6cc19e84bc4b32a4e9ea6125c",
        "biz_version": "1.1.0",
        "biz_app_id": "19000130",
        "biz_app_key": "bcb6b006fd96cb6cf4245dc2a4b99c48",
    },
]


def clear_proxy_env() -> None:
    for var in ("http_proxy", "https_proxy", "all_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        os.environ.pop(var, None)


def ensure_cache_dir() -> Path:
    CACHE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(CACHE_DIR, 0o700)
    return CACHE_DIR


def mask_secret(val: str, head: int = 6, tail: int = 3) -> str:
    if not val:
        return "<empty>"
    if len(val) <= head + tail:
        return val[:2] + "***"
    return f"{val[:head]}{'*' * (len(val) - head - tail)}{val[-tail:]}"


def find_adb() -> str:
    env_adb = os.environ.get("ADB_PATH")
    candidates = [
        Path(env_adb) if env_adb else None,
        Path(shutil.which("adb") or "") if shutil.which("adb") else None,
        Path.home() / "Tools" / "platform-tools" / "adb",
        Path.cwd() / "platform-tools" / "adb",
    ]
    for cand in candidates:
        if cand and cand.is_file():
            return str(cand)
    raise RuntimeError("未找到 adb 可执行文件，请将其加入 PATH、设置 ADB_PATH 环境变量，或显式传入 --chip-id 与 --imei")


def parse_parcel_utf16(parcel_out: str) -> str:
    hex_words = re.findall(r"\b([0-9a-fA-F]{8})\b", parcel_out)
    if len(hex_words) < 3:
        return ""
    raw = b"".join(int(w, 16).to_bytes(4, "little") for w in hex_words[2:])
    chars = []
    for i in range(0, len(raw) - 1, 2):
        ch = int.from_bytes(raw[i : i + 2], "little")
        if ch == 0:
            break
        if 0x20 <= ch <= 0x7E:
            chars.append(chr(ch))
    return "".join(chars).strip()


def detect_adb_device_params(adb_serial: str | None = None) -> dict[str, Any]:
    adb = find_adb()
    if not adb_serial:
        out = subprocess.check_output([adb, "devices"], text=True, timeout=10)
        devs = []
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[1] == "device":
                devs.append(parts[0])
        if not devs:
            raise RuntimeError("未检测到在线 ADB 设备")
        usb_devs = [d for d in devs if "." not in d and ":" not in d]
        adb_serial = usb_devs[0] if usb_devs else devs[0]

    def adb_shell(cmd: str) -> str:
        return subprocess.check_output([adb, "-s", adb_serial, "shell", cmd], text=True, timeout=10).strip()

    chip_id = adb_shell("cat /proc/oplusVersion/serialID 2>/dev/null || cat /proc/oppoVersion/serialID 2>/dev/null")
    if not chip_id.lower().startswith("0x"):
        chip_id = "0x" + chip_id.strip().lower()
    else:
        chip_id = "0x" + chip_id[2:].strip().lower()

    imeis: list[str] = []
    for slot in (0, 1):
        out = adb_shell(f"service call iphonesubinfo 4 i32 {slot} s16 com.android.shell")
        imei = parse_parcel_utf16(out)
        if re.fullmatch(r"\d{14,16}", imei) and imei not in imeis:
            imeis.append(imei)

    oem_model = adb_shell("getprop ro.vendor.product.oem")
    cur_product = adb_shell("getprop ro.product.name")
    return {
        "adb_serial": adb_serial,
        "chip_id": chip_id,
        "imeis": imeis,
        "oem_model": oem_model,
        "cur_product": cur_product,
    }


class HybridSecondaryVerifier:
    """Handles HeyTap secondary account verification (e.g. account password check after SMS OTP)."""

    def __init__(self, process_token: str, host: str, model: str = "PERM10", timeout: float = 30.0):
        self.process_token = process_token
        self.transport = HeyTapV1Transport(
            config=HeyTapConfig(host=host),
            device=HeyTapDeviceProfile(model=model, product_name=model, device_name=model),
            timeout=timeout,
            rsa_key_path=CACHE_DIR / "heytap-rsa.der",
        )

    def list_methods(self) -> dict[str, Any]:
        checked = self.transport.post(
            "/api/verification/check",
            {
                "envInfo": json.dumps(
                    {
                        "sceneId": SCENE_ID,
                        "thirdPartyAppInfo": "",
                        "enableFinger": False,
                        "enablePin": False,
                    },
                    separators=(",", ":"),
                ),
                "processToken": self.process_token,
                "captchaCode": "",
                "deviceToken": {},
            },
        )
        if checked.get("code") != 200 or not isinstance(checked.get("data"), dict):
            raise ProtocolError(f"二次校验环境初始化失败: {checked}")
        pt = checked["data"].get("processToken")
        if isinstance(pt, str) and pt:
            self.process_token = pt
        res = self.transport.post("/api/verification/list", {"processToken": self.process_token})
        if res.get("code") != 200 or not isinstance(res.get("data"), dict):
            raise ProtocolError(f"获取二次校验方式列表失败: {res}")
        data = res["data"]
        if isinstance(data.get("processToken"), str) and data["processToken"]:
            self.process_token = data["processToken"]
        return data

    def verify_password(self, password: str) -> str:
        res = self.transport.post(
            "/api/verification/validate-data",
            {
                "verMethod": "PASSWORD",
                "validateData": password,
                "processToken": self.process_token,
            },
        )
        if res.get("code") != 200 or not isinstance(res.get("data"), dict):
            raise ProtocolError(f"二次密码校验未通过: {res}")
        ticket = res["data"].get("ticket")
        if not isinstance(ticket, str) or not ticket:
            raise ProtocolError("二次密码校验未返回 completion ticket")
        return ticket


def build_auth_client(host: str, model: str, open_browser: bool = True, captcha_timeout: float = 300.0) -> HeyTapAuthClient:
    ensure_cache_dir()
    device = HeyTapDeviceProfile(model=model, product_name=model, device_name=model, brand="OPPO")
    transport = HeyTapV1Transport(
        config=HeyTapConfig(host=host),
        device=device,
        timeout=30.0,
        rsa_key_path=CACHE_DIR / "heytap-rsa.der",
    )

    def _on_captcha(html: str) -> str:
        print("\n[提示] 欢太服务器要求人工滑块验证，将在本地桌面浏览器打开验证页（若未自动弹出请手动复制下方链接到浏览器打开）：")
        return solve_captcha(html, timeout=captcha_timeout, auto_open_browser=open_browser, verbose=True)

    return HeyTapAuthClient(transport, captcha_handler=_on_captcha)


def oppo_v2_request(
    endpoint: str,
    *,
    chip_id: str,
    imei: str,
    model: str,
    ota_version: str,
    token: str,
    client_lock_status: int = 0,
    operator: str = "",
    cert_path: Path = DEFAULT_V2_CERT,
    host: str = "https://ilk.apps.coloros.com/api/v2/",
    timeout: float = 20.0,
) -> dict[str, Any]:
    cert = x509.load_der_x509_certificate(cert_path.read_bytes())
    pub = cert.public_key()
    if not isinstance(pub, rsa.RSAPublicKey):
        raise ProtocolError("lk_unlock.crt 不包含 RSA 公钥")

    ek = os.urandom(32)
    iv = hashlib.md5(ek).digest()

    def _aes_ctr(data: bytes) -> bytes:
        enc = Cipher(algorithms.AES(ek), modes.CTR(iv)).encryptor()
        return enc.update(data) + enc.finalize()

    key_header = base64.b64encode(pub.encrypt(base64.b64encode(ek), padding.PKCS1v15())).decode("ascii")
    payload = {
        "chipId": chip_id,
        "udid": imei,
        "model": model,
        "otaVersion": ota_version,
        "token": token,
        "clientLockStatus": client_lock_status,
        "operator": operator,
    }
    pt = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    body = json.dumps({"params": base64.b64encode(_aes_ctr(pt)).decode("ascii")}, separators=(",", ":"))
    url = host.rstrip("/") + "/" + endpoint.lstrip("/")
    resp = requests.post(
        url,
        data=body,
        headers={
            "model": model,
            "otaVersion": ota_version,
            "language": "zh-CN",
            "key": key_header,
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "okhttp/3.12.2",
        },
        timeout=timeout,
    )
    resp.raise_for_status()
    wrapper = resp.json()
    if "resps" not in wrapper or not isinstance(wrapper["resps"], str):
        raise ProtocolError(f"v2 响应缺少加密 resps 字段: {wrapper}")
    dec_bytes = _aes_ctr(base64.b64decode(wrapper["resps"]))
    return json.loads(dec_bytes.decode("utf-8"))


def verify_unlock_token_offline(
    raw: bytes,
    *,
    expected_chip_id: str | None = None,
    expected_rpmb_model: str | None = None,
    pubkey_dir: Path = CERTS_DIR,
) -> dict[str, Any]:
    """
    Exact reproduction of Oplus Qualcomm abl.img fastboot_unlock_verify:
      - 0x000..0x0ff: 256-byte RSA-2048 PKCS#1 v1.5 SHA-256 signature
      - 0x100..0x107: 8-byte lowercase ASCII hex chip serial
      - 0x108..0x10b: 4-byte format header ("0002" -> modern 60-byte signed struct)
      - 0x10c..0x12b: 32-byte permission flags (0x10c == '1' / 0x31)
      - 0x12c..0x13b: 16-byte model_name right-padded with '#' (0x23) or '\x00';
                      abl compares strncmp(rpmb_model_name, token + 0x12c, model_name_len).
    """
    report: dict[str, Any] = {
        "length_bytes": len(raw),
        "length_ok": len(raw) == 316,
    }
    if len(raw) != 316:
        report["passed"] = False
        report["reason"] = f"长度错误：期望 316 字节，实际 {len(raw)} 字节"
        return report

    sig = raw[0x000:0x100]
    serial_ascii = raw[0x100:0x108].decode("ascii", "replace")
    fmt_ver = raw[0x108:0x10C]
    flag_byte = raw[0x10C]
    extra_field = raw[0x10C:0x12C]
    model_raw = raw[0x12C:0x13C]
    model_raw_ascii = model_raw.decode("ascii", "replace")
    model_str = model_raw.rstrip(b"\x00#").decode("ascii", "replace")

    is_modern_v00 = raw[0x108:0x10A] == b"00"
    signed_msg = raw[0x100:0x13C] if is_modern_v00 else raw[0x100:0x108]

    report.update(
        {
            "embedded_serial": serial_ascii,
            "format_header_hex": fmt_ver.hex(),
            "format_header_ascii": fmt_ver.decode("ascii", "replace"),
            "is_modern_v00": is_modern_v00,
            "unlock_flag_byte": f"0x{flag_byte:02x} ({chr(flag_byte) if 32 <= flag_byte <= 126 else '?'})",
            "unlock_flag_ok": (flag_byte == 0x31) if is_modern_v00 else True,
            "extra_32b_ascii": extra_field.split(b"\x00", 1)[0].decode("ascii", "replace"),
            "embedded_model_raw_16b": model_raw_ascii,
            "embedded_model_name": model_str,
            "signed_message_len": len(signed_msg),
            "signed_message_sha256": hashlib.sha256(signed_msg).hexdigest(),
        }
    )

    if expected_chip_id:
        norm_expected = expected_chip_id.lower().removeprefix("0x")
        report["expected_serial"] = norm_expected
        report["serial_match"] = serial_ascii.lower() == norm_expected
    else:
        report["serial_match"] = True

    if expected_rpmb_model and is_modern_v00:
        exp_bytes = expected_rpmb_model.encode("ascii")
        prefix_ok = model_raw[: len(exp_bytes)] == exp_bytes
        pad_ok = all(b in (0x23, 0x00) for b in model_raw[len(exp_bytes) :])
        report["expected_rpmb_model"] = expected_rpmb_model
        report["abl_strncmp_len"] = len(exp_bytes)
        report["rpmb_model_match"] = prefix_ok and pad_ok
    else:
        report["rpmb_model_match"] = True

    pubkey_files = sorted(pubkey_dir.glob("abl_unlock_verify_pubkey*.pem"))
    if not pubkey_files:
        raise RuntimeError(f"在 {pubkey_dir} 中未找到 abl_unlock_verify_pubkey*.pem，请先运行 extract_abl_pubkeys.py")

    matched_key: str | None = None
    seen_mods: set[int] = set()
    key_diagnostics: list[dict[str, Any]] = []
    for p in pubkey_files:
        pub = serialization.load_pem_public_key(p.read_bytes())
        assert isinstance(pub, rsa.RSAPublicKey)
        nums = pub.public_numbers()
        if nums.n in seen_mods:
            continue
        seen_mods.add(nums.n)
        em = pow(int.from_bytes(sig, "big"), nums.e, nums.n).to_bytes(256, "big")
        pkcs1_ok = False
        try:
            pub.verify(sig, signed_msg, padding.PKCS1v15(), hashes.SHA256())
            pkcs1_ok = True
            matched_key = p.name
        except InvalidSignature:
            pass
        key_diagnostics.append(
            {
                "key_file": p.name,
                "pkcs1v15_sha256_valid": pkcs1_ok,
                "raw_emsa_head_hex": em[:16].hex(),
                "raw_emsa_tail_hex": em[-32:].hex(),
            }
        )
        if pkcs1_ok:
            break

    report["matched_abl_pubkey"] = matched_key
    report["rsa_signature_valid"] = matched_key is not None
    report["key_diagnostics"] = key_diagnostics
    report["passed"] = (
        report["length_ok"]
        and report["serial_match"]
        and report["unlock_flag_ok"]
        and report["rpmb_model_match"]
        and report["rsa_signature_valid"]
    )
    return report


def save_business_tokens(client: HeyTapAuthClient, primary: PrimaryAccountToken) -> dict[str, BusinessToken]:
    ensure_cache_dir()
    primary_cache = SecureJsonCache(CACHE_DIR / "primary-auth.json", PrimaryAccountToken.from_dict)
    primary.host = client.transport.host
    primary_cache.save(primary)
    print(f"[OK] 已保存主账号凭证至: {CACHE_DIR / 'primary-auth.json'} (权限 0600)")
    if primary.secondary_token_map:
        print(f"[OK] secondaryTokenMap 包含包名: {list(primary.secondary_token_map.keys())}")

    issued: dict[str, BusinessToken] = {}
    try:
        op_biz = client.biz_auth(primary)
        SecureJsonCache(CACHE_DIR / "auth-v3-oneplus.json", BusinessToken.from_dict).save(op_biz)
        issued["v3-oneplus"] = op_biz
        print("[OK] 已签发 v3 (OnePlus) 业务 Token")
    except Exception as exc:
        print(f"[提示] v3 业务 Token 签发跳过: {exc}")

    for cfg in OPPO_V2_BIZ_CONFIGS:
        try:
            oppo_hcfg = replace(
                client.config,
                biz_package=cfg["biz_package"],
                biz_package_sign=cfg["biz_package_sign"],
                biz_version=cfg["biz_version"],
                biz_app_id=cfg["biz_app_id"],
                biz_app_key=cfg["biz_app_key"],
            )
            oppo_tr = HeyTapV1Transport(
                config=oppo_hcfg,
                device=client.transport.device,
                timeout=30.0,
                rsa_key_path=CACHE_DIR / "heytap-rsa.der",
            )
            oppo_client = HeyTapAuthClient(oppo_tr)
            oppo_biz = oppo_client.biz_auth(primary)
            fname = f"auth-{cfg['label']}.json"
            SecureJsonCache(CACHE_DIR / fname, BusinessToken.from_dict).save(oppo_biz)
            issued[cfg["label"]] = oppo_biz
            print(f"[OK] 已签发 {cfg['label']} 业务 Token")
            break
        except Exception:
            # OPPO v2 uses secondaryTokenMap["com.coloros.deeptesting"] directly; v3 biz_auth is optional
            pass
    return issued


def cmd_login(args: argparse.Namespace) -> int:
    ensure_cache_dir()
    client = build_auth_client(args.host, args.model, open_browser=not args.no_open_browser)
    login_cache = SecureJsonCache(CACHE_DIR / "login-session.json", LoginSession.from_dict)
    channel = "phone" if args.phone else "email"
    account_id = args.phone or args.email
    cc = args.country_calling_code if channel == "phone" else ""
    res = client.begin_login(account_id, channel, country_calling_code=cc)
    if isinstance(res, LoginChallenge):
        print(json.dumps({"status": "interaction_required", "kind": res.kind, "url": res.url, "message": res.message}, ensure_ascii=False, indent=2))
        return 3
    res.host = client.transport.host
    login_cache.save(res)
    print(f"[OK] 验证码已发送（长度 {res.code_length or 6} 位），会话已保存至 {CACHE_DIR / 'login-session.json'}")
    print("下一步请执行: .venv/bin/python -B deeptest_restore_tool.py verify <收到的验证码>")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    ensure_cache_dir()
    login_cache = SecureJsonCache(CACHE_DIR / "login-session.json", LoginSession.from_dict)
    session = login_cache.load()
    host = args.host or session.host or "https://client-uc.heytapmobi.com"
    client = build_auth_client(host, args.model, open_browser=True)
    result = client.verify_code(session, args.code.strip())
    if isinstance(result, LoginChallenge):
        session.host = client.transport.host
        login_cache.save(session)
        if result.kind == "verification":
            print("[提示] 短信验证码校验通过，欢太账号触发二次安全校验（如账号登录密码）。")
            hv = HybridSecondaryVerifier(session.process_token, client.transport.host, model=args.model)
            methods_data = hv.list_methods()
            ver_names = [m.get("verMethod") for m in methods_data.get("verMethodList", []) if isinstance(m, dict)]
            print("支持的二次校验方式:", ver_names)
            pwd = args.password
            if not pwd and sys.stdin.isatty():
                pwd = getpass.getpass("请输入欢太账号登录密码（输入不回显）: ")
            if not pwd:
                print("请执行 verify-password 子命令完成二次密码验证: .venv/bin/python -B deeptest_restore_tool.py verify-password")
                return 3
            ticket = hv.verify_password(pwd)
            session.process_token = hv.process_token
            done = client.complete(session, ticket)
            if isinstance(done, LoginChallenge):
                print(json.dumps({"status": "interaction_required", "kind": done.kind, "url": done.url}, ensure_ascii=False, indent=2))
                return 3
            result = done
        else:
            print(json.dumps({"status": "interaction_required", "kind": result.kind, "url": result.url, "message": result.message}, ensure_ascii=False, indent=2))
            return 3

    save_business_tokens(client, result)
    print("[OK] 欢太账号授权完成！现在可执行 query 拉取历史解锁码并离线验签。")
    return 0


def cmd_verify_password(args: argparse.Namespace) -> int:
    ensure_cache_dir()
    login_cache = SecureJsonCache(CACHE_DIR / "login-session.json", LoginSession.from_dict)
    session = login_cache.load()
    host = args.host or session.host or "https://client-uc.heytapmobi.com"
    client = build_auth_client(host, args.model, open_browser=True)
    hv = HybridSecondaryVerifier(session.process_token, host, model=args.model)
    methods_data = hv.list_methods()
    ver_names = [m.get("verMethod") for m in methods_data.get("verMethodList", []) if isinstance(m, dict)]
    print("支持的二次校验方式:", ver_names)
    pwd = args.password or getpass.getpass("请输入欢太账号登录密码（输入不回显）: ")
    ticket = hv.verify_password(pwd)
    session.process_token = hv.process_token
    done = client.complete(session, ticket)
    if isinstance(done, LoginChallenge):
        print(json.dumps({"status": "interaction_required", "kind": done.kind, "url": done.url}, ensure_ascii=False, indent=2))
        return 3
    save_business_tokens(client, done)
    print("[OK] 欢太二次密码校验及授权完成！")
    return 0


def collect_candidate_tokens() -> list[tuple[str, str, BusinessToken | None]]:
    candidates: list[tuple[str, str, BusinessToken | None]] = []
    seen: set[str] = set()

    def _add(label: str, tok: str, biz_obj: BusinessToken | None = None) -> None:
        if tok and tok not in seen:
            seen.add(tok)
            candidates.append((label, tok, biz_obj))

    p_path = CACHE_DIR / "primary-auth.json"
    if p_path.is_file():
        primary = SecureJsonCache(p_path, PrimaryAccountToken.from_dict).load()
        sec_dt = primary.secondary_token_map.get("com.coloros.deeptesting", "")
        _add("secondaryTokenMap[com.coloros.deeptesting]", sec_dt)
        for fname in sorted(CACHE_DIR.glob("auth-*.json")):
            try:
                b = SecureJsonCache(fname, BusinessToken.from_dict).load()
                _add(f"{fname.stem}.access_token", b.access_token, b)
                _add(f"{fname.stem}.new_token", b.new_token, b)
            except Exception:
                pass
        _add("primary.access_token", primary.access_token)
        _add("primary.primary_token", primary.primary_token)
    return candidates


def load_token_bytes(path: Path) -> bytes:
    data = path.read_bytes()
    if len(data) != 316:
        txt = data.decode("ascii", "ignore").strip()
        if re.fullmatch(r"[0-9a-fA-F]{632}", txt):
            return bytes.fromhex(txt)
    return data


def cmd_query(args: argparse.Namespace) -> int:
    ensure_cache_dir()
    chip_id = args.chip_id
    imeis: list[str] = [args.imei] if args.imei else []

    if not chip_id or not imeis:
        detected = detect_adb_device_params(args.adb_serial)
        chip_id = chip_id or detected["chip_id"]
        if not imeis:
            imeis = detected["imeis"]
        print(
            f"[ADB 检测] serial={detected['adb_serial']}, chipId={chip_id}, "
            f"IMEI 数量={len(imeis)} ({', '.join(mask_secret(x) for x in imeis)}), "
            f"oem={detected['oem_model']}, cur_product={detected['cur_product']}"
        )

    if not chip_id or not imeis:
        raise RuntimeError("缺少 chipId 或 IMEI，请连接 ADB 或显式传入 --chip-id 与 --imei")

    candidates = collect_candidate_tokens()
    if not candidates:
        raise RuntimeError(f"在 {CACHE_DIR} 中未找到已登录的欢太 Token，请先运行 login 与 verify")

    model = args.model
    ota_candidates = (
        [args.ota_version]
        if args.ota_version
        else DEFAULT_OTA_PRESETS.get(model, [f"{model}_11.A.01_0010_202201010000"])
    )
    expected_rpmb_model = args.expected_rpmb_model or model

    found_hex: str | None = None
    found_source: str = ""

    print("\n=== 1. 查询 OPPO 国行 v2 网关 (https://ilk.apps.coloros.com/api/v2/) ===")
    for tok_label, tok_val, _ in candidates:
        token_rejected = False
        for imei_idx, imei in enumerate(imeis):
            ota = ota_candidates[0]
            for ep in ("get-all-status", "check-approve-result"):
                try:
                    res = oppo_v2_request(
                        ep,
                        chip_id=chip_id,
                        imei=imei,
                        model=model,
                        ota_version=ota,
                        token=tok_val,
                        client_lock_status=args.client_lock_status,
                        cert_path=Path(args.v2_cert),
                    )
                except Exception as exc:
                    print(f"  [{tok_label}] {ep} 异常: {exc}")
                    continue

                code = res.get("code", res.get("resultCode"))
                msg = res.get("message", res.get("msg", ""))
                data = res.get("data")
                safe_data = data
                if isinstance(data, dict) and isinstance(data.get("unlockCode"), str):
                    uc = data["unlockCode"]
                    safe_data = {**data, "unlockCode": f"<{len(uc)} hex chars>"}
                print(f"  [{tok_label} | model={model} | IMEI#{imei_idx}] {ep} -> code={code}, msg={msg}, data={safe_data}")

                if code == -1007:
                    token_rejected = True
                    break
                if isinstance(data, dict) and isinstance(data.get("unlockCode"), str) and len(data["unlockCode"]) >= 512:
                    found_hex = data["unlockCode"].strip()
                    found_source = f"oppo_v2:{ep} ({tok_label}, model={model}, IMEI#{imei_idx})"
                    break
            if token_rejected or found_hex:
                break
        if found_hex:
            break

    if not found_hex or args.also_query_v3:
        print("\n=== 2. 查询 HeyTap/OnePlus v3 网关 (https://lk-oneplus-cn.allawntech.com/api/v3/get-history-unlock-code) ===")
        v3_biz_files = sorted(CACHE_DIR.glob("auth-*.json"))
        for bf in v3_biz_files:
            try:
                biz = SecureJsonCache(bf, BusinessToken.from_dict).load()
                udids_to_try = [args.guid] if args.guid else imeis
                for u_idx, udid_val in enumerate(udids_to_try):
                    prof = DeviceProfile(
                        udid=udid_val,
                        device_id=biz.device_id,
                        model=model,
                        ota_version=ota_candidates[0],
                        brand="OPPO",
                        chip_id=chip_id,
                    )
                    cli = DeepTestingClient(prof, biz)
                    r_hist = cli.get_history_unlock_code()
                    uc = r_hist.unlock_code
                    disp = f"<{len(uc)} hex chars>" if uc else repr(r_hist.data)
                    print(f"  [{bf.stem} | udid#{u_idx}] get-history-unlock-code -> code={r_hist.code}, msg={r_hist.message}, data={disp}")
                    if uc and len(uc) >= 512 and not found_hex:
                        found_hex = uc.strip()
                        found_source = f"heytap_v3:get-history-unlock-code ({bf.stem}, udid#{u_idx})"
                        break
            except Exception as exc:
                print(f"  [{bf.stem}] v3 查询返回: {exc}")
            if found_hex:
                break

    if not found_hex:
        print("\n[结果] 本轮查询尚未拿到 632 位历史 unlockCode。请检查上方接口返回码（如审核状态、解锁时所用机型代号或欢太账号）。")
        return 2

    raw_bytes = bytes.fromhex(found_hex)
    bin_out = CACHE_DIR / "unlock_code_316.bin"
    hex_out = CACHE_DIR / "unlock_code_632.hex"
    atomic_write_private(bin_out, raw_bytes, prefix=".unlock-bin-")
    atomic_write_private(hex_out, (found_hex + "\n").encode("ascii"), prefix=".unlock-hex-")
    print(f"\n[OK] 成功获取 {len(raw_bytes)} 字节 ({len(found_hex)} hex) 解锁凭证！来源: {found_source}")
    print(f"[OK] 已离线保存至: {bin_out} (SHA256: {hashlib.sha256(raw_bytes).hexdigest()})")

    print("\n=== 3. 执行离线 abl.img 官方公钥 RSA-2048 验签 ===")
    rep = verify_unlock_token_offline(
        raw_bytes,
        expected_chip_id=chip_id,
        expected_rpmb_model=expected_rpmb_model,
        pubkey_dir=Path(args.pubkey_dir),
    )
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    if not rep["passed"]:
        print("\n[警告] 离线验签未全部通过，严禁写入 oplusreserve1！")
        return 4
    print("\n[验签通过] 该 316 字节解锁凭证已通过 abl.img 官方 RSA-2048 公钥离线验签，且序列号与 RPMB 机型名完全匹配！")
    return 0


def cmd_verify_offline(args: argparse.Namespace) -> int:
    data = load_token_bytes(Path(args.file))
    chip_id = args.chip_id
    if not chip_id and args.auto_adb:
        chip_id = detect_adb_device_params(args.adb_serial)["chip_id"]
    rep = verify_unlock_token_offline(
        data,
        expected_chip_id=chip_id,
        expected_rpmb_model=args.expected_rpmb_model,
        pubkey_dir=Path(args.pubkey_dir),
    )
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0 if rep["passed"] else 4


def cmd_build_4k_block(args: argparse.Namespace) -> int:
    ensure_cache_dir()
    tok = load_token_bytes(Path(args.token))
    chip_id = args.chip_id
    if not chip_id and not args.no_adb:
        chip_id = detect_adb_device_params(args.adb_serial)["chip_id"]

    rep = verify_unlock_token_offline(
        tok,
        expected_chip_id=chip_id,
        expected_rpmb_model=args.expected_rpmb_model,
        pubkey_dir=Path(args.pubkey_dir),
    )
    if not rep["passed"]:
        print(json.dumps(rep, ensure_ascii=False, indent=2), file=sys.stderr)
        raise RuntimeError("离线 RSA-2048 验签未通过，已拒绝构造写入块")

    bak_path = Path(args.backup)
    if not bak_path.is_file() or bak_path.stat().st_size < RESERVE_OFFSET + 4096:
        raise RuntimeError(f"备份镜像无效或小于 0x45b000 字节: {bak_path}")

    with bak_path.open("rb") as fp:
        fp.seek(RESERVE_OFFSET)
        orig_4k = fp.read(4096)
    if len(orig_4k) != 4096:
        raise RuntimeError("无法从备份镜像读取完整 4096 字节块")

    new_4k = tok + orig_4k[316:]
    out_path = Path(args.output)
    atomic_write_private(out_path, new_4k, prefix=".blk1114-")
    print(f"[OK] 离线验签通过 (匹配公钥: {rep['matched_abl_pubkey']}, 序列号: {rep['embedded_serial']}, 机型: {rep['embedded_model_name']})")
    print(f"[OK] 已生成 4096 字节对齐写入块 (block #1114 / 0x45a000): {out_path}")
    print(f"     316B 凭证 SHA256: {hashlib.sha256(tok).hexdigest()}")
    print(f"     4096B 块 SHA256:  {hashlib.sha256(new_4k).hexdigest()}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="OPPO/Realme/OnePlus DeepTesting 历史解锁码拉取与离线 abl 验签工具")
    p.add_argument("--keep-proxy", action="store_true", help="保留当前环境变量中的代理（默认自动清除以直连国内欢太网关）")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_login = sub.add_parser("login", help="发送欢太账号短信或邮箱验证码")
    grp = p_login.add_mutually_exclusive_group(required=True)
    grp.add_argument("--phone", help="欢太绑定手机号（不含 +86）")
    grp.add_argument("--email", help="欢太绑定邮箱")
    p_login.add_argument("--country-calling-code", default="+86")
    p_login.add_argument("--model", default="PERM10", help="解锁时申请深度测试的机型代号（默认: PERM10 / OPPO K9s）")
    p_login.add_argument("--host", default="https://client-uc.heytapmobi.com")
    p_login.add_argument("--no-open-browser", action="store_true")

    p_ver = sub.add_parser("verify", help="提交短信/邮箱验证码并缓存欢太 Token")
    p_ver.add_argument("code", help="收到的验证码")
    p_ver.add_argument("--password", default="", help="若触发欢太二次密码校验，可传入登录密码（留空则交互式隐藏输入）")
    p_ver.add_argument("--model", default="PERM10")
    p_ver.add_argument("--host", default="")

    p_vp = sub.add_parser("verify-password", help="完成欢太二次密码校验（当 verify 提示需要密码时使用）")
    p_vp.add_argument("--password", default="", help="留空则在终端隐藏输入")
    p_vp.add_argument("--model", default="PERM10")
    p_vp.add_argument("--host", default="")

    p_q = sub.add_parser("query", help="向 OPPO v2 / HeyTap v3 网关查询历史 316 字节解锁凭证并离线 RSA 验签")
    p_q.add_argument("--adb-serial", default=None)
    p_q.add_argument("--chip-id", default=None, help="例如 0x1234abcd（默认自动通过 ADB 读取 /proc/oplusVersion/serialID）")
    p_q.add_argument("--imei", default=None, help="15 位 IMEI（默认自动通过 ADB 读取双卡槽）")
    p_q.add_argument("--guid", default=None, help="可选 v3 StdId GUID")
    p_q.add_argument("--model", default="PERM10", help="解锁时申请深度测试的机型代号（例如 OPPO K9s 为 PERM10）")
    p_q.add_argument("--ota-version", default=None, help="可选指定解锁机型的 OTA 版本号")
    p_q.add_argument("--client-lock-status", type=int, default=0)
    p_q.add_argument("--expected-rpmb-model", default=None, help="期望与 RPMB 匹配的机型代号（默认与 --model 相同）")
    p_q.add_argument("--v2-cert", default=str(DEFAULT_V2_CERT))
    p_q.add_argument("--pubkey-dir", default=str(CERTS_DIR))
    p_q.add_argument("--also-query-v3", action="store_true")

    p_vo = sub.add_parser("verify-offline", help="对本地 316 字节解锁凭证执行 abl.img 官方公钥离线 RSA-2048 验签")
    p_vo.add_argument("--file", default=str(CACHE_DIR / "unlock_code_316.bin"))
    p_vo.add_argument("--chip-id", default=None, help="期望匹配的芯片序列号（如 0x1234abcd）")
    p_vo.add_argument("--auto-adb", action="store_true", help="通过 ADB 自动读取当前设备 chipId 进行核对")
    p_vo.add_argument("--adb-serial", default=None)
    p_vo.add_argument("--expected-rpmb-model", default="PERM10")
    p_vo.add_argument("--pubkey-dir", default=str(CERTS_DIR))

    p_b4k = sub.add_parser("build-4k-block", help="在离线验签通过的前提下，基于 oplusreserve1 备份构造第 1114 块 (4096B)")
    p_b4k.add_argument("--backup", required=True, help="预先导出的 oplusreserve1 全分区备份路径")
    p_b4k.add_argument("--token", default=str(CACHE_DIR / "unlock_code_316.bin"))
    p_b4k.add_argument("--output", default=str(CACHE_DIR / "blk1114_unlock.bin"))
    p_b4k.add_argument("--chip-id", default=None)
    p_b4k.add_argument("--no-adb", action="store_true", help="离线构造（不连接 ADB 核对实时 chipId，需传入 --chip-id）")
    p_b4k.add_argument("--adb-serial", default=None)
    p_b4k.add_argument("--expected-rpmb-model", default="PERM10")
    p_b4k.add_argument("--pubkey-dir", default=str(CERTS_DIR))

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if not args.keep_proxy:
        clear_proxy_env()
    try:
        if args.cmd == "login":
            return cmd_login(args)
        if args.cmd == "verify":
            return cmd_verify(args)
        if args.cmd == "verify-password":
            return cmd_verify_password(args)
        if args.cmd == "query":
            return cmd_query(args)
        if args.cmd == "verify-offline":
            return cmd_verify_offline(args)
        if args.cmd == "build-4k-block":
            return cmd_build_4k_block(args)
        return 1
    except (DeepTestingError, HeyTapApiError, ProtocolError, requests.RequestException, RuntimeError, ValueError) as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
