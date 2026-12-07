#!/usr/bin/env python3
r"""
batch_xcp.py — Smart Batch Unpacker (and Packer) for Casio fx-CP400 .xcp files.
Place next to classpad_encoder.py in txt2xcp-main.

Usage:
  python batch_xcp.py "C:\path\to\xcp_folder"
  python batch_xcp.py "C:\path\to\xcp_folder" -r -o "C:\path\to\txt_out"
  python batch_xcp.py "C:\path\to\file-(Program).xcp" --inspect
"""

import argparse
import os
import re
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

try:
    from classpad_encoder import CONVERSION_TABLE
except ImportError:
    print("ERROR: Could not find classpad_encoder.py in the same folder as batch_xcp.py.")
    sys.exit(1)

CP_PREFIX_BYTES = {0xEC, 0xED, 0xEE}


class SkipTokenizedError(Exception):
    """Raised when an .xcp file is eActivity / FUNC / tokenized-only without readable text."""


def decode_cp400_single_pass(raw: bytes) -> tuple[str, int]:
    """
    Single-pass decoder from Casio fx-CP400 bytes to UTF-8 text.
    Returns (decoded_text, invalid_byte_count).
    """
    out = bytearray()
    invalid_count = 0
    i = 0
    n = len(raw)

    while i < n:
        b = raw[i]

        # Newlines: \r\n or \r -> \n
        if b == 0x0D:
            out.extend(b"\n")
            if i + 1 < n and raw[i + 1] == 0x0A:
                i += 2
            else:
                i += 1
            continue
        if b == 0x0A or b == 0x09:
            out.append(b)
            i += 1
            continue

        # Standard printable ASCII
        if 0x20 <= b <= 0x7E:
            out.append(b)
            i += 1
            continue

        # 2-byte ClassPad special symbols (0xEC / 0xED / 0xEE + byte)
        if b in CP_PREFIX_BYTES and i + 1 < n:
            key = f"{b:02x}{raw[i + 1]:02x}"
            if key in CONVERSION_TABLE:
                out.extend(bytes.fromhex(CONVERSION_TABLE[key]))
                i += 2
                continue
            invalid_count += 1
            i += 2
            continue

        # Anything else (0x00..0x08, 0xE8/0xE9 bytecode tokens, 0xFF, etc.)
        invalid_count += 1
        i += 1

    return out.decode("utf-8", errors="replace"), invalid_count


def parse_xcp_header(raw: bytes) -> dict:
    """Parse VCP.XDATA header dynamically without fragile hardcoded offsets."""
    if len(raw) < 20 or raw[:10] != b"VCP.XDATA\x00":
        raise ValueError("Not a valid Casio VCP.XDATA .xcp file.")

    magic_type = raw[10:18].decode("ascii", errors="replace")
    pos = 18

    if magic_type == "5f464c53":
        raise SkipTokenizedError("eActivity (.xcp FLS container) — open in ClassPad Manager to export individual programs.")

    # Folder length + folder name
    f_len = int(raw[pos:pos + 2].decode("ascii"), 16)
    pos += 2
    folder = raw[pos:pos + f_len].rstrip(b"\x00").decode("ascii", errors="replace")
    pos += f_len

    # Variable length + variable name
    v_len = int(raw[pos:pos + 2].decode("ascii"), 16)
    pos += 2
    varname = raw[pos:pos + v_len].rstrip(b"\x00").decode("ascii", errors="replace")
    pos += v_len

    # Find GUQ + 10x 0xFF anchor
    guq_marker = b"GUQ" + (b"\xff" * 10)
    guq_idx = raw.find(guq_marker, pos)
    if guq_idx == -1:
        raise ValueError("Missing GUQ marker in XCP header.")

    block_31 = raw[pos:pos + 8].decode("ascii", errors="replace")
    len1asc_start = guq_idx + len(guq_marker)
    len1asc = raw[len1asc_start:len1asc_start + 8].decode("ascii", errors="replace")
    body_start = len1asc_start + 8
    body_end = max(body_start, len(raw) - 2)  # strip 2-byte trailing hex checksum

    return {
        "magic_type": magic_type,
        "block_31": block_31,
        "folder": folder or "main",
        "varname": varname or "file",
        "len1asc": len1asc,
        "body_start": body_start,
        "body_end": body_end,
        "body": raw[body_start:body_end],
    }


def extract_clean_text(raw: bytes) -> dict:
    """Extract UTF-8 Casio BASIC text from Program(Text) or hybrid PRGM .xcp files."""
    info = parse_xcp_header(raw)
    body = info["body"]

    # Strategy 1: Exact Program(Text) layout -> len2(4) + 9x\x00 + text + \x00\xff
    if len(body) >= 15:
        len2 = int.from_bytes(body[0:4], "little")
        block_zero = body[4:13]
        d_len = len2 - 3
        if (
            block_zero == b"\x00" * 9
            and d_len >= 0
            and 13 + d_len + 2 <= len(body)
            and body[13 + d_len:13 + d_len + 2] == b"\x00\xff"
        ):
            payload = body[13:13 + d_len]
            text, bad = decode_cp400_single_pass(payload)
            if bad == 0:
                return {**info, "kind": "Program(Text)", "text": text}

    # Strategy 2: PRGM / Program with embedded plaintext before first \x00\xff
    eof_idx = body.find(b"\x00\xff")
    pre_eof = body[:eof_idx] if eof_idx != -1 else body

    # Take segment after the last null byte in the pre-EOF header/text section
    candidate = pre_eof.rsplit(b"\x00", 1)[-1]

    # Strip up to a few leading binary metadata bytes (< 0x20, not newline/tab)
    idx = 0
    while idx < len(candidate) and candidate[idx] < 0x20 and candidate[idx] not in (0x09, 0x0A, 0x0D):
        idx += 1
    candidate = candidate[idx:]

    if candidate:
        text, bad = decode_cp400_single_pass(candidate)
        total_chars = len(text) + bad
        # Accept only if cleanly decoded text with virtually zero binary noise
        if total_chars > 0 and bad == 0 and text.strip():
            return {**info, "kind": "PRGM (text section)", "text": text}

    # If we reach here, the file only contains tokenized ClassPad bytecode (no plaintext block)
    raise SkipTokenizedError(
        "Tokenized-only PRGM/FUNC (no plaintext section inside .xcp). "
        "In ClassPad Manager: Edit -> Mode Change -> 'Text (for PRGM), or copy-paste (for FUNC)."
    )


def inspect_xcp(path: str):
    """Print detailed binary breakdown of an .xcp file for debugging."""
    with open(path, "rb") as f:
        raw = f.read()
    print(f"=== INSPECT: {path} ({len(raw)} bytes) ===")
    try:
        info = parse_xcp_header(raw)
        print(f"  magic_type : {info['magic_type']}")
        print(f"  block_31   : {info['block_31']}")
        print(f"  folder     : {info['folder']}")
        print(f"  varname    : {info['varname']}")
        print(f"  len1asc    : {info['len1asc']}")
        print(f"  body_bytes : {len(info['body'])} (offset {info['body_start']}..{info['body_end']})")
        body = info["body"]
        print(f"  body[:32]  : {body[:32].hex(' ')}")
        eof_idx = body.find(b"\x00\xff")
        print(f"  first 00ff : {eof_idx}")
        if eof_idx != -1:
            seg = body[:eof_idx].rsplit(b"\x00", 1)[-1]
            print(f"  pre-00ff   : {seg[:48].hex(' ')}")
        res = extract_clean_text(raw)
        print(f"  DETECTED   : {res['kind']}")
        print("  --- DECODED PREVIEW ---")
        print(res["text"][:300])
    except Exception as e:
        print(f"  RESULT     : {e}")


def safe_out_name(xcp_filename: str, internal_varname: str, use_internal_name: bool) -> str:
    if use_internal_name and internal_varname:
        stem = re.sub(r'[<>:"/\\|?*]', "_", internal_varname)
    else:
        stem = os.path.splitext(xcp_filename)[0]
        stem = re.sub(r"-\((Program|Function|Text|eActivity)\)$", "", stem, flags=re.IGNORECASE)
    return f"{stem}.txt"


def main():
    # Force UTF-8 console output on Windows
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="Smart batch unpacker for Casio ClassPad .xcp files -> UTF-8 .txt")
    parser.add_argument("target", nargs="?", help="Folder containing .xcp files, or a single .xcp file")
    parser.add_argument("-o", "--out", help="Output folder (default: <target>/txt_out)")
    parser.add_argument("-r", "--recursive", action="store_true", help="Scan subfolders recursively")
    parser.add_argument("--keep-raw-name", action="store_true", help="Use original filename instead of internal ClassPad variable name")
    parser.add_argument("--inspect", action="store_true", help="Inspect internal structure of .xcp file(s) without writing output")
    args = parser.parse_args()

    target = args.target
    if not target:
        target = input("Enter path to .xcp file or folder: ").strip().strip('"')
    if not target or not os.path.exists(target):
        print(f"[FAIL] Path not found: {target}")
        sys.exit(1)

    # Collect .xcp files
    if os.path.isfile(target):
        xcp_files = [target]
        root_dir = os.path.dirname(os.path.abspath(target))
    else:
        root_dir = os.path.abspath(target)
        xcp_files = []
        if args.recursive:
            for r, _, fns in os.walk(root_dir):
                for fn in sorted(fns):
                    if fn.lower().endswith(".xcp"):
                        xcp_files.append(os.path.join(r, fn))
        else:
            for fn in sorted(os.listdir(root_dir)):
                fp = os.path.join(root_dir, fn)
                if os.path.isfile(fp) and fn.lower().endswith(".xcp"):
                    xcp_files.append(fp)

    if not xcp_files:
        print(f"No .xcp files found in: {target}")
        sys.exit(0)

    if args.inspect:
        for xp in xcp_files:
            inspect_xcp(xp)
        return

    out_root = os.path.abspath(args.out) if args.out else os.path.join(root_dir, "txt_out")
    os.makedirs(out_root, exist_ok=True)

    ok_count, skip_count, fail_count = 0, 0, 0

    for xp in xcp_files:
        rel_dir = os.path.relpath(os.path.dirname(os.path.abspath(xp)), root_dir)
        dest_dir = out_root if rel_dir == "." else os.path.join(out_root, rel_dir)
        os.makedirs(dest_dir, exist_ok=True)

        try:
            with open(xp, "rb") as f:
                raw = f.read()
            res = extract_clean_text(raw)
            out_fn = safe_out_name(os.path.basename(xp), res["varname"], not args.keep_raw_name)
            dest_path = os.path.join(dest_dir, out_fn)

            # Avoid overwriting if two different folders share the same internal varname
            if os.path.exists(dest_path) and os.path.abspath(dest_path) != os.path.abspath(xp):
                base, ext = os.path.splitext(out_fn)
                dest_path = os.path.join(dest_dir, f"{base}_{res['folder']}{ext}")

            with open(dest_path, "w", encoding="utf-8", newline="\n") as out_f:
                out_f.write(res["text"])

            print(f"[OK]   {os.path.basename(xp)} -> {os.path.relpath(dest_path, out_root)} ({res['kind']})")
            ok_count += 1

        except SkipTokenizedError as se:
            print(f"[SKIP] {os.path.basename(xp)} — {se}")
            skip_count += 1
        except Exception as e:
            print(f"[FAIL] {os.path.basename(xp)} — {e}")
            fail_count += 1

    print("\n--- Batch Summary ---")
    print(f"Converted : {ok_count}")
    print(f"Skipped   : {skip_count} (tokenized-only / eActivity)")
    print(f"Failed    : {fail_count}")
    print(f"Output    : {out_root}")


if __name__ == "__main__":
    main()