#!/usr/bin/env python3
"""Build a single-file, zero-dependency, cross-platform runnable distribution of Steno.

Produces dist/steno.py which can run directly on macOS (ARM64/x86_64),
Windows 11 (x86_64/ARM64), and Linux without manual dependency installation,
via an embedded uv polyglot self-bootstrapper.
"""

from __future__ import annotations

import ast
import base64
import hashlib
import struct
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_ROOT = ROOT_DIR / "src"
SRC_DIR = SRC_ROOT / "mote"
DIST_DIR = ROOT_DIR / "dist"
DIST_FILE = DIST_DIR / "steno.py"
DIST_COM_FILE = DIST_DIR / "steno.com"
DIST_SHA256_FILE = DIST_DIR / "SHA256SUMS.txt"

POLYGLOT_HEADER = r'''#!/bin/sh
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "pywebview>=5.3; sys_platform == 'darwin' or sys_platform == 'win32' or sys_platform == 'linux'",
#   "markdown>=3.5",
#   "static-ffmpeg>=2.7; sys_platform == 'darwin' or (sys_platform == 'win32' and platform_machine == 'AMD64') or (sys_platform == 'linux' and platform_machine == 'x86_64')",
# ]
# ///
"true" ''' + "'''\\'" + r'''
# 2>nul & goto :windows_boot
export PATH="${PREFIX:-/data/data/com.termux/files/usr}/bin:$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.local/share/mise/shims:/opt/homebrew/bin:/usr/local/bin:$PATH"
if [ -n "${TERMUX_VERSION:-}" ] || [ -d "/data/data/com.termux/files/usr" ] || [ "$(uname -o 2>/dev/null)" = "Android" ]; then
  export STENO_TERMUX=1
  command -v python3 >/dev/null 2>&1 || (command -v pkg >/dev/null 2>&1 && pkg install -y python ffmpeg >/dev/null 2>&1) || true
  exec python3 "$0" "$@"
fi
if [ -f /etc/alpine-release ] && [ ! -f /usr/lib/libstdc++.so.6 ] && command -v apk >/dev/null 2>&1; then
  apk add --no-cache libstdc++ >/dev/null 2>&1 || true
fi
if ! command -v uv >/dev/null 2>&1; then
  echo "Installing uv (standalone Python runtime) / Installerer uv..."
  if command -v curl >/dev/null 2>&1; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
  elif command -v wget >/dev/null 2>&1; then
    wget -qO- https://astral.sh/uv/install.sh | sh
  fi
  export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
fi
exec uv run --python 3.12 --script "$0" "$@"
:windows_boot
@echo off
cls
where uv >nul 2>nul || (
  echo Installing uv ^(standalone Python runtime^) / Installerer uv...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
)
set "PATH=%USERPROFILE%\\.local\\bin;%LOCALAPPDATA%\\uv\\bin;%LOCALAPPDATA%\\Microsoft\\WinGet\\Links;%PATH%"
uv run --python 3.12 --script "%~f0" %*
exit /b %ERRORLEVEL%
''' + "'''" + r'''
# Universal single-file distribution for Steno - a modern annalist for your meetings - an automaton stenographer.
# Automatically bootstrapped for macOS (ARM64/AMD64), Windows 11 (ARM64/AMD64), Linux (ARM64/AMD64), and Android Termux (aarch64-linux-android).
from __future__ import annotations

import sys
from pathlib import Path
'''

BOOTSTRAP_CODE = r'''
def _self_bootstrap_if_needed() -> None:
    """If launched via raw 'python steno.py' without uv, auto-install uv and re-exec (bypassed on Termux)."""
    import os, platform
    if any(flag in sys.argv for flag in ("-h", "--help", "--self-test", "--check-hw", "--status", "--install", "--uninstall")):
        return
    if os.environ.get("STENO_BOOTSTRAPPED") == "1" or os.environ.get("STENO_TERMUX") == "1":
        return
    if "TERMUX_VERSION" in os.environ or Path("/data/data/com.termux/files/usr").is_dir() or "android" in platform.platform().lower():
        return
    try:
        import markdown  # noqa: F401
        import webview  # noqa: F401

        machine = platform.machine().lower()
        needs_static_ffmpeg = (
            sys.platform == "darwin"
            or (sys.platform == "win32" and machine in ("amd64", "x86_64"))
            or (sys.platform == "linux" and machine in ("x86_64", "amd64"))
        )
        if needs_static_ffmpeg:
            import static_ffmpeg  # noqa: F401
        return
    except ModuleNotFoundError:
        pass

    print("Preparing standalone Python environment via uv / Forbereder frittstående Python-miljø via uv...")
    import shutil, subprocess
    search_paths = [
        str(Path.home() / ".local" / "bin"),
        str(Path.home() / ".cargo" / "bin"),
        str(Path.home() / ".local" / "share" / "mise" / "shims"),
        "/opt/homebrew/bin",
        "/usr/local/bin",
        os.environ.get("PATH", ""),
    ]
    os.environ["PATH"] = os.pathsep.join(p for p in search_paths if p)
    uv_bin = shutil.which("uv")

    if not uv_bin:
        print("Laster ned uv...")
        if os.name == "nt":
            subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    "irm https://astral.sh/uv/install.ps1 | iex",
                ],
                check=True,
            )
        else:
            import urllib.request
            sh_bin = "/bin/sh" if Path("/bin/sh").exists() else (shutil.which("sh") or "/system/bin/sh")
            with urllib.request.urlopen("https://astral.sh/uv/install.sh", timeout=30) as resp:
                install_script = resp.read()
            subprocess.run([sh_bin], input=install_script, check=True)
        os.environ["PATH"] = str(Path.home() / ".local" / "bin") + os.pathsep + os.environ["PATH"]
        uv_bin = shutil.which("uv")

    if not uv_bin:
        raise RuntimeError("Klarte ikke å finne eller installere 'uv'.")

    os.environ["STENO_BOOTSTRAPPED"] = "1"
    cmd = [uv_bin, "run", "--python", "3.12", "--script", str(Path(__file__).resolve()), *sys.argv[1:]]
    raise SystemExit(subprocess.call(cmd))

_self_bootstrap_if_needed()
'''


MODULE_ORDER: tuple[str, ...] = (
    "constants.py",
    "context.py",
    "hardware.py",
    "render.py",
    "audio.py",
    "pipeline.py",
    "core.py",
    "gui_bridge.py",
    "gui.py",
)

RUNNER_NAMES: tuple[str, ...] = (
    "macos_coreaudio_record.py",
    "whisperx_stage_runner.py",
    "live_chunk_worker.py",
)


def _strip_module_for_bundle(code: str, *, is_last: bool) -> str:
    """Remove package-internal imports and entry-guard boilerplate for single-file bundling."""
    lines = code.splitlines(keepends=True)
    tree = ast.parse(code)
    skip_ranges: list[tuple[int, int]] = []
    for node in tree.body:
        end_ln = node.end_lineno if node.end_lineno is not None else node.lineno
        if isinstance(node, ast.ImportFrom) and (
            node.module == "__future__"
            or (node.module is not None and (node.module == "mote" or node.module.startswith("mote.")))
        ):
            skip_ranges.append((node.lineno - 1, end_ln))
        elif isinstance(node, ast.Import) and any(
            alias.name == "mote" or alias.name.startswith("mote.") for alias in node.names
        ):
            skip_ranges.append((node.lineno - 1, end_ln))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            src_seg = "".join(lines[node.lineno - 1 : end_ln])
            if src_seg.startswith("SRC_DIR =") or src_seg.startswith("__test__"):
                skip_ranges.append((node.lineno - 1, end_ln))
        elif isinstance(node, ast.For):
            src_seg = "".join(lines[node.lineno - 1 : end_ln])
            if "_submod" in src_seg and "__test__" in src_seg:
                skip_ranges.append((node.lineno - 1, end_ln))
        elif isinstance(node, ast.If):
            src_seg = "".join(lines[node.lineno - 1 : end_ln])
            if "str(SRC_DIR) not in sys.path" in src_seg or (not is_last and "__name__" in src_seg):
                skip_ranges.append((node.lineno - 1, end_ln))

    keep: list[str] = []
    cursor = 0
    for start, end in sorted(skip_ranges):
        if start > cursor:
            keep.extend(lines[cursor:start])
        cursor = max(cursor, end)
    keep.extend(lines[cursor:])
    return "".join(keep)


def generate_single_file_content() -> str:
    """Assemble and AST-validate the single-file distribution content in memory."""
    if str(SRC_ROOT) not in sys.path:
        sys.path.insert(0, str(SRC_ROOT))
    from mote.template_loader import assemble_app_html

    tpl_app = assemble_app_html()
    tpl_transcript = (SRC_DIR / "templates" / "transcript.html").read_text(encoding="utf-8")
    tpl_notes = (SRC_DIR / "templates" / "notes.html").read_text(encoding="utf-8")
    tpl_vo_no = (SRC_DIR / "templates" / "voiceover_no.b64").read_text(encoding="utf-8")
    tpl_vo_en = (SRC_DIR / "templates" / "voiceover_en.b64").read_text(encoding="utf-8")

    embedded_runners = {
        name: (SRC_DIR / "runners" / name).read_text(encoding="utf-8")
        for name in RUNNER_NAMES
    }

    bundle_parts = [
        POLYGLOT_HEADER,
        BOOTSTRAP_CODE,
        f"""
# --- EMBEDDED TEMPLATES & RUNNERS ---
import os as _steno_os

_EMBEDDED_TEMPLATES: dict[str, str] = {{
    "app.html": {tpl_app!r},
    "transcript.html": {tpl_transcript!r},
    "notes.html": {tpl_notes!r},
    "voiceover_no.b64": {tpl_vo_no!r},
    "voiceover_en.b64": {tpl_vo_en!r},
}}

_EMBEDDED_RUNNERS: dict[str, str] = {embedded_runners!r}


def load_template(name: str, fallback: str = "") -> str:
    if _steno_os.environ.get("STENO_DEV_TEMPLATES") == "1":
        tpl_file = Path(__file__).resolve().parent / "templates" / name
        if tpl_file.is_file():
            try:
                return tpl_file.read_text(encoding="utf-8")
            except Exception:
                pass
    return _EMBEDDED_TEMPLATES.get(name, fallback)


def load_runner(name: str, fallback: str = "") -> str:
    if _steno_os.environ.get("STENO_DEV_TEMPLATES") == "1":
        runner_file = Path(__file__).resolve().parent / "runners" / name
        if runner_file.is_file():
            try:
                return runner_file.read_text(encoding="utf-8")
            except Exception:
                pass
    return _EMBEDDED_RUNNERS.get(name, fallback)


def assemble_app_html(fallback: str = "") -> str:
    raw = load_template("app.html", fallback)
    if "/* __STENO_APP_CSS__ */" in raw:
        raw = raw.replace("/* __STENO_APP_CSS__ */", load_template("app.css", ""), 1)
    if "/* __STENO_APP_JS__ */" in raw:
        raw = raw.replace("/* __STENO_APP_JS__ */", load_template("app.js", ""), 1)
    return raw
""",
    ]

    for idx, mod_name in enumerate(MODULE_ORDER):
        mod_code = (SRC_DIR / mod_name).read_text(encoding="utf-8")
        cleaned = _strip_module_for_bundle(mod_code, is_last=(idx == len(MODULE_ORDER) - 1))
        bundle_parts.append(f"\n# --- MODULE: {mod_name} ---\n")
        bundle_parts.append(cleaned)

    out_content = "".join(bundle_parts)
    ast.parse(out_content, filename=str(DIST_FILE))
    compile(out_content, str(DIST_FILE), "exec")
    return out_content


def generate_cosmopolitan_ape_binary(py_content: str | None = None) -> bytes:
    """Build a Cosmopolitan APE (MZqFpD) + 64-bit Windows PE32+ + POSIX /bin/sh single binary (steno.com)."""
    if py_content is None:
        py_content = generate_single_file_content()

    # 1. Bytes 0x00..0x3B (60 bytes): Cosmopolitan APE MZqFpD magic with newline on line 1 (no NUL on line 1)
    dos_prefix = b"MZqFpD=''\n# Cosmopolitan APE Polyglot Header for Steno     #"
    assert len(dos_prefix) == 0x3C

    # 2. Bytes 0x3C..0x3F (4 bytes): e_lfanew = 0x0800 (2048) inside the line-2 # comment
    e_lfanew = 0x0800
    dos_e_lfanew = struct.pack("<I", e_lfanew)

    # 3. Bytes 0x40..0x7FF: POSIX /bin/sh & Android Termux self-extractor & runner
    posix_boot = (
        b"\n"
        b'export PATH="${PREFIX:-/data/data/com.termux/files/usr}/bin:$HOME/.local/bin:$HOME/.cargo/bin:$HOME/.local/share/mise/shims:/opt/homebrew/bin:/usr/local/bin:$PATH"\n'
        b'STENO_APP_DIR="${STENO_INSTALL_DIR:-$HOME/.local/share/steno}"\n'
        b'mkdir -p "$STENO_APP_DIR"\n'
        b'STENO_CACHE_PY="$STENO_APP_DIR/steno.py"\n'
        b'LC_ALL=C sed -n "/^# === STENO_PAYLOAD_BEGIN ===$/,\\$p" "$0" > "$STENO_CACHE_PY.$$.tmp" && mv "$STENO_CACHE_PY.$$.tmp" "$STENO_CACHE_PY"\n'
        b'chmod 0755 "$STENO_CACHE_PY"\n'
        b'SH_BIN="/bin/sh"\n'
        b'if [ -n "${PREFIX:-}" ] && [ -x "$PREFIX/bin/sh" ]; then SH_BIN="$PREFIX/bin/sh"\n'
        b'elif [ -x "/data/data/com.termux/files/usr/bin/sh" ]; then SH_BIN="/data/data/com.termux/files/usr/bin/sh"\n'
        b'elif [ ! -x "$SH_BIN" ] && command -v sh >/dev/null 2>&1; then SH_BIN="$(command -v sh)"\n'
        b'elif [ ! -x "$SH_BIN" ] && [ -x "/system/bin/sh" ]; then SH_BIN="/system/bin/sh"; fi\n'
        b'exec "$SH_BIN" "$STENO_CACHE_PY" "$@"\n'
    )
    header_part = dos_prefix + dos_e_lfanew + posix_boot
    assert len(header_part) <= e_lfanew, f"POSIX header too long: {len(header_part)}"
    header_padded = header_part.ljust(e_lfanew, b" ")

    # 4. Bytes 0x800..0xFFF: 64-bit Windows PE32+ (x86_64 / ARM64 Prism) Header + Section Table
    raw_code_size = 0x1000
    pe_sig = b"PE\x00\x00"
    coff_hdr = struct.pack(
        "<HHIIIHH",
        0x8664,  # Machine: IMAGE_FILE_MACHINE_AMD64 (runs natively on amd64 and via Prism on Windows 11 arm64)
        1,       # NumberOfSections: 1 (.text)
        0,       # TimeDateStamp
        0,       # PointerToSymbolTable
        0,       # NumberOfSymbols
        240,     # SizeOfOptionalHeader (PE32+)
        0x0022,  # Characteristics: EXECUTABLE_IMAGE | LARGE_ADDRESS_AWARE
    )
    opt_hdr_fixed = struct.pack(
        "<HBBIIIIIQIIHHHHHHIIIIHHQQQQII",
        0x020B,          # Magic: PE32+ (64-bit)
        14, 0,           # LinkerVersion
        raw_code_size,   # SizeOfCode
        0,               # SizeOfInitializedData
        0,               # SizeOfUninitializedData
        0x1000,          # AddressOfEntryPoint (RVA)
        0x1000,          # BaseOfCode (RVA)
        0x0000000140000000,  # ImageBase
        0x1000,          # SectionAlignment
        0x0200,          # FileAlignment
        6, 0,            # OS Version
        0, 0,            # Image Version
        6, 0,            # Subsystem Version
        0,               # Win32VersionValue
        0x2000,          # SizeOfImage
        0x1000,          # SizeOfHeaders
        0,               # CheckSum
        3,               # Subsystem: WINDOWS_CUI
        0,               # DllCharacteristics
        0x100000,        # SizeOfStackReserve
        0x1000,          # SizeOfStackCommit
        0x100000,        # SizeOfHeapReserve
        0x1000,          # SizeOfHeapCommit
        0,               # LoaderFlags
        16,              # NumberOfRvaAndSizes
    )
    data_dirs_list = [(0, 0)] * 16
    data_dirs_list[1] = (0x1080, 60)   # IMAGE_DIRECTORY_ENTRY_IMPORT (3 descriptors * 20 bytes)
    data_dirs_list[12] = (0x10E0, 64)  # IMAGE_DIRECTORY_ENTRY_IAT
    data_dirs = b"".join(struct.pack("<II", rva, sz) for rva, sz in data_dirs_list)
    opt_hdr = opt_hdr_fixed + data_dirs
    assert len(opt_hdr) == 240

    sec_hdr = struct.pack(
        "<8sIIIIIIHHI",
        b".text\x00\x00\x00",
        raw_code_size,  # VirtualSize
        0x1000,         # VirtualAddress
        raw_code_size,  # SizeOfRawData
        0x1000,         # PointerToRawData (file offset 4096)
        0, 0, 0, 0,
        0xE0000060,     # Characteristics: CODE | INITIALIZED_DATA | EXECUTE | READ | WRITE
    )
    pe_headers_block = (pe_sig + coff_hdr + opt_hdr + sec_hdr).ljust(0x0800, b"\x00")

    # 5. Build x86_64 Windows launcher stub + Import Table at RVA 0x1000..0x1FFF
    # Imports:
    #   KERNEL32.dll: GetModuleFileNameW (IAT 0x10E0), GetCommandLineW (IAT 0x10E8), SetEnvironmentVariableW (IAT 0x10F0)
    #   msvcrt.dll:   system (IAT 0x1110)
    code_buf = bytearray()

    def _emit(ins: bytes) -> None:
        code_buf.extend(ins)

    def _emit_rip_op(prefix: bytes, target_rva: int) -> None:
        next_rva = 0x1000 + len(code_buf) + len(prefix) + 4
        code_buf.extend(prefix)
        code_buf.extend(struct.pack("<i", target_rva - next_rva))

    _emit(b"\x48\x81\xec\x38\x08\x00\x00")      # sub rsp, 0x838 (shadow space + 1024 WCHARs, 16B aligned)
    _emit(b"\x31\xc9")                          # xor ecx, ecx (hModule = NULL)
    _emit(b"\x48\x8d\x54\x24\x20")              # lea rdx, [rsp + 0x20]
    _emit(b"\x41\xb8\x00\x04\x00\x00")          # mov r8d, 1024 (WCHAR count)
    _emit_rip_op(b"\xff\x15", 0x10E0)           # call [rip + GetModuleFileNameW]
    _emit_rip_op(b"\x48\x8d\x0d", 0x11A0)       # lea rcx, [rip + L"STENO_SELF"]
    _emit(b"\x48\x8d\x54\x24\x20")              # lea rdx, [rsp + 0x20]
    _emit_rip_op(b"\xff\x15", 0x10F0)           # call [rip + SetEnvironmentVariableW]
    _emit_rip_op(b"\xff\x15", 0x10E8)           # call [rip + GetCommandLineW]
    _emit_rip_op(b"\x48\x8d\x0d", 0x11C0)       # lea rcx, [rip + L"STENO_CMDLINE"]
    _emit(b"\x48\x89\xc2")                      # mov rdx, rax
    _emit_rip_op(b"\xff\x15", 0x10F0)           # call [rip + SetEnvironmentVariableW]
    _emit_rip_op(b"\x48\x8d\x0d", 0x11E0)       # lea rcx, [rip + win_bootstrap_cmd]
    _emit_rip_op(b"\xff\x15", 0x1110)           # call [rip + msvcrt!system]
    _emit(b"\x48\x81\xc4\x38\x08\x00\x00")      # add rsp, 0x838
    _emit(b"\xc3")                              # ret
    assert len(code_buf) <= 0x80
    code_padded = bytes(code_buf).ljust(0x80, b"\x90")

    imp_dir = (
        struct.pack("<IIIII", 0x10C0, 0, 0, 0x1120, 0x10E0)  # KERNEL32.dll
        + struct.pack("<IIIII", 0x1100, 0, 0, 0x1130, 0x1110)  # msvcrt.dll
        + (b"\x00" * 20)
    ).ljust(0x40, b"\x00")
    k32_ilt = struct.pack("<QQQQ", 0x1140, 0x1158, 0x1170, 0)
    k32_iat = struct.pack("<QQQQ", 0x1140, 0x1158, 0x1170, 0)
    crt_ilt = struct.pack("<QQ", 0x1190, 0)
    crt_iat = struct.pack("<QQ", 0x1190, 0)
    dll_names = (
        b"KERNEL32.dll\x00".ljust(16, b"\x00")
        + b"msvcrt.dll\x00".ljust(16, b"\x00")
    )
    hint_names = (
        b"\x00\x00GetModuleFileNameW\x00".ljust(24, b"\x00")
        + b"\x00\x00GetCommandLineW\x00".ljust(24, b"\x00")
        + b"\x00\x00SetEnvironmentVariableW\x00".ljust(32, b"\x00")
        + b"\x00\x00system\x00".ljust(16, b"\x00")
    )
    env_names = (
        "STENO_SELF\x00".encode("utf-16le").ljust(32, b"\x00")
        + "STENO_CMDLINE\x00".encode("utf-16le").ljust(32, b"\x00")
    )
    ps_bootstrap = (
        "$ErrorActionPreference='Stop';"
        "$d=if($env:STENO_INSTALL_DIR){$env:STENO_INSTALL_DIR}else{Join-Path $env:LOCALAPPDATA 'Steno'};"
        "New-Item -ItemType Directory -Force -Path $d|Out-Null;"
        "$p=Join-Path $d 'steno.py';"
        "$u8=New-Object System.Text.UTF8Encoding($false);"
        "$r=[IO.File]::ReadAllText($env:STENO_SELF,$u8);"
        "$m=\"`n#!/bin/sh`n# === STENO_PAYLOAD_BEGIN ===`n\";"
        "$i=$r.IndexOf($m,[StringComparison]::Ordinal);"
        "if($i -lt 0){throw 'Payload marker not found'};"
        "[IO.File]::WriteAllText($p,$r.Substring($i+$m.Length),$u8);"
        "$env:PATH=\"$env:USERPROFILE\\.local\\bin;$env:LOCALAPPDATA\\uv\\bin;$env:LOCALAPPDATA\\Microsoft\\WinGet\\Links;$env:PATH\";"
        "if(-not(Get-Command uv -ErrorAction SilentlyContinue)){irm https://astral.sh/uv/install.ps1|iex};"
        "$c=[string]$env:STENO_CMDLINE;"
        "$ms=[regex]::Matches($c,'\"((?:\\\\\"|[^\"])*)\"|(\\S+)');"
        "$g=@();for($k=1;$k -lt $ms.Count;$k++){"
        "$v=if($ms[$k].Groups[1].Success){$ms[$k].Groups[1].Value.Replace('\\\"','\"')}else{$ms[$k].Groups[2].Value};"
        "$g+=$v};"
        "& uv run --python 3.12 --script $p @g;"
        "exit $LASTEXITCODE"
    )
    ps_b64 = base64.b64encode(ps_bootstrap.encode("utf-16le")).decode("ascii")
    win_bootstrap_cmd = f"powershell -NoProfile -ExecutionPolicy Bypass -EncodedCommand {ps_b64}\x00".encode(
        "ascii"
    )
    code_section_raw = (
        code_padded
        + imp_dir
        + k32_ilt
        + k32_iat
        + crt_ilt
        + crt_iat
        + dll_names
        + hint_names
        + env_names
        + win_bootstrap_cmd
    )
    assert len(code_section_raw) <= raw_code_size, f"PE code section overflow: {len(code_section_raw)}"
    code_section = code_section_raw.ljust(raw_code_size, b"\x00")

    payload_marker = b"\n#!/bin/sh\n# === STENO_PAYLOAD_BEGIN ===\n"
    payload_bytes = py_content.encode("utf-8")
    return header_padded + pe_headers_block + code_section + payload_marker + payload_bytes


def build() -> int:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    print(f"==> Bygger universell enkeltfil: {DIST_FILE}")
    out_content = generate_single_file_content()
    out_bytes = out_content.encode("utf-8")
    DIST_FILE.write_bytes(out_bytes)
    DIST_FILE.chmod(0o755)

    com_bytes = generate_cosmopolitan_ape_binary(out_content)
    DIST_COM_FILE.write_bytes(com_bytes)
    DIST_COM_FILE.chmod(0o755)

    sha_com = hashlib.sha256(com_bytes).hexdigest()
    sha_py = hashlib.sha256(out_bytes).hexdigest()
    DIST_SHA256_FILE.write_text(
        f"{sha_com}  {DIST_COM_FILE.name}\n{sha_py}  {DIST_FILE.name}\n",
        encoding="utf-8",
        newline="\n",
    )
    print(
        f"==> Ferdig bygget og AST-verifisert! "
        f"steno.py: {DIST_FILE.stat().st_size // 1024} KB, "
        f"steno.com: {DIST_COM_FILE.stat().st_size // 1024} KB"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(build())
