#!/usr/bin/env python3
"""
Extract official Oplus fastboot_unlock_verify RSA-2048 public keys from Qualcomm abl.img.

Qualcomm Oplus LinuxLoader (abl.efi) embeds two consecutive 256-byte big-endian RSA-2048
moduli followed immediately by a 3-byte big-endian public exponent (01 00 01 = 65537).
This script decompresses the LZMA-compressed UEFI Firmware Volume inside abl.img,
locates valid 2048-bit modulus pairs preceding 01 00 01, and exports standard SPKI PEM files.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import hashlib
import lzma
import math
import re
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


SMALL_PRIMES = (2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47)


def looks_like_rsa2048_modulus(buf: bytes) -> bool:
    if len(buf) != 256 or not (buf[0] & 0x80) or not (buf[-1] & 0x01):
        return False
    # Reject monotonous buffers (low byte diversity)
    if len(set(buf)) < 100:
        return False
    n = int.from_bytes(buf, "big")
    if n.bit_length() != 2048:
        return False
    return all(n % p != 0 for p in SMALL_PRIMES)


def decompress_abl_fv(abl_bytes: bytes) -> bytes:
    for match in re.finditer(b"\x5d\x00\x00", abl_bytes):
        try:
            dec = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE).decompress(abl_bytes[match.start() :])
            if len(dec) > 200_000:
                return dec
        except lzma.LZMAError:
            continue
    raise RuntimeError("Could not locate a valid LZMA-compressed UEFI Firmware Volume in abl.img")


def extract_pubkeys(abl_path: Path, out_dir: Path) -> list[Path]:
    raw_abl = abl_path.read_bytes()
    fv = decompress_abl_fv(raw_abl)
    out_dir.mkdir(parents=True, exist_ok=True)

    exported: list[Path] = []
    seen_moduli: set[int] = set()

    # Scan for 3-byte exponent 01 00 01 preceded by two consecutive 256-byte RSA-2048 moduli
    for match in re.finditer(b"\x01\x00\x01", fv):
        exp_off = match.start()
        if exp_off < 512:
            continue
        mod1 = fv[exp_off - 512 : exp_off - 256]
        mod2 = fv[exp_off - 256 : exp_off]
        if looks_like_rsa2048_modulus(mod1) and looks_like_rsa2048_modulus(mod2):
            for idx, mod in enumerate((mod1, mod2), start=1):
                n = int.from_bytes(mod, "big")
                if n in seen_moduli:
                    continue
                seen_moduli.add(n)
                pub = rsa.RSAPublicNumbers(65537, n).public_key()
                pem = pub.public_bytes(
                    serialization.Encoding.PEM,
                    serialization.PublicFormat.SubjectPublicKeyInfo,
                )
                spki_der = pub.public_bytes(
                    serialization.Encoding.DER,
                    serialization.PublicFormat.SubjectPublicKeyInfo,
                )
                out_file = out_dir / f"abl_unlock_verify_pubkey_{len(exported) + 1}.pem"
                out_file.write_bytes(pem)
                exported.append(out_file)
                print(
                    f"[OK] Key #{len(exported)} (FV offset 0x{exp_off - (3 - idx) * 256:x}): "
                    f"mod={mod[:8].hex()}... SPKI_SHA256={hashlib.sha256(spki_der).hexdigest()} -> {out_file}"
                )

    if not exported:
        raise RuntimeError("No RSA-2048 modulus pair found before exponent 01 00 01 in decompressed abl FV")
    return exported


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract Oplus fastboot_unlock_verify RSA-2048 public keys from abl.img")
    parser.add_argument("abl_img", type=Path, help="Path to Qualcomm abl.img")
    parser.add_argument("--out-dir", type=Path, default=Path("certs"), help="Output directory for PEM files (default: certs)")
    args = parser.parse_args()
    extract_pubkeys(args.abl_img, args.out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
