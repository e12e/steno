"""Unit, doctest, Gherkin BDD, and CI integration tests for mote.core, mote.gui, and transcribe CLI."""

from __future__ import annotations

import contextlib
import doctest
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import struct
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from typing import Any
from unittest import mock

# Add src/ to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import transcribe
from mote import core as mote_core
from mote import gui as mote_gui

FEATURE_FILE = Path(__file__).resolve().parent / "features" / "cli_and_pipeline.feature"


def setUpModule() -> None:
    from scripts import build_single_file

    with contextlib.redirect_stdout(io.StringIO()):
        build_single_file.build()


def parse_gherkin_feature(feature_path: Path) -> list[dict[str, Any]]:
    """Minimal zero-dependency Gherkin .feature parser returning a list of scenarios with steps."""
    scenarios: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for raw_line in feature_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("Scenario:"):
            if current is not None:
                scenarios.append(current)
            current = {"name": line[len("Scenario:") :].strip(), "steps": []}
        elif current is not None and line.startswith(("Given ", "When ", "Then ", "And ")):
            steps = current["steps"]
            assert isinstance(steps, list)
            steps.append(line)
    if current is not None:
        scenarios.append(current)
    return scenarios


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, ignore: str | None
) -> unittest.TestSuite:
    """Register doctests from mote.core, mote.gui, and transcribe into standard unittest discovery."""
    tests.addTests(doctest.DocTestSuite(mote_core))
    tests.addTests(doctest.DocTestSuite(mote_gui))
    tests.addTests(doctest.DocTestSuite(transcribe))
    return tests


class TestDoctestsExplicit(unittest.TestCase):
    def test_mote_core_doctests(self) -> None:
        res = doctest.testmod(mote_core, verbose=False)
        self.assertEqual(res.failed, 0, f"mote.core doctests failed: {res}")
        self.assertGreater(res.attempted, 0)

    def test_mote_gui_doctests(self) -> None:
        res = doctest.testmod(mote_gui, verbose=False)
        self.assertEqual(res.failed, 0, f"mote.gui doctests failed: {res}")
        self.assertGreater(res.attempted, 0)

    def test_transcribe_doctests(self) -> None:
        res = doctest.testmod(transcribe, verbose=False)
        self.assertEqual(res.failed, 0, f"transcribe doctests failed: {res}")


class TestGherkinBDDScenarios(unittest.TestCase):
    def test_all_gherkin_scenarios_in_feature_file(self) -> None:
        self.assertTrue(FEATURE_FILE.is_file(), f"Missing Gherkin feature file: {FEATURE_FILE}")
        scenarios = parse_gherkin_feature(FEATURE_FILE)
        self.assertEqual(len(scenarios), 14)

        for sc in scenarios:
            name = str(sc["name"])
            steps = list(sc["steps"])  # type: ignore[arg-type]
            with self.subTest(scenario=name):
                self._execute_scenario(name, steps)

    def _execute_scenario(self, name: str, steps: list[str]) -> None:
        ctx: dict[str, Any] = {}
        for step in steps:
            if step.startswith('Given the unified app entrypoint receives "'):
                arg_str = step.split('"', 2)[1]
                ctx["argv"] = shlex.split(arg_str)
            elif step == "When entrypoint dispatches the arguments":
                buf = io.StringIO()
                with mock.patch.object(mote_gui, "main") as mock_gui_main, contextlib.redirect_stdout(buf):
                    rc = mote_gui.entrypoint(list(ctx["argv"]))  # type: ignore[arg-type]
                ctx["rc"] = rc
                ctx["stdout"] = buf.getvalue()
                ctx["gui_called"] = mock_gui_main.called
            elif step == "Then it executes cli_main without opening the GUI window":
                self.assertFalse(ctx["gui_called"], "GUI main() should NOT be called for CLI flags")
                self.assertEqual(ctx["rc"], 0)
            elif step == 'And stdout contains JSON keys "hardware" and "resource_fit"':
                payload = json.loads(str(ctx["stdout"]))
                self.assertIn("hardware", payload)
                self.assertIn("resource_fit", payload)
            elif step == "Then it launches the GUI main function":
                self.assertTrue(ctx["gui_called"], "GUI main() should be called when only -psn_* is passed")
                self.assertEqual(ctx["rc"], 0)
            elif step == 'Then it returns exit code 0 and prints "SELF_TEST_OK"':
                self.assertFalse(ctx["gui_called"])
                self.assertEqual(ctx["rc"], 0)
                self.assertIn("SELF_TEST_OK", str(ctx["stdout"]))
            elif step.startswith('Given speaker_names_hint is "'):
                ctx["speaker_names_hint"] = step.split('"', 2)[1]
            elif step == "And min_speakers and max_speakers are empty":
                ctx["min_speakers"] = None
                ctx["max_speakers"] = None
            elif step == "When speaker bounds are resolved via resolve_speaker_bounds":
                min_s, max_s = mote_core.resolve_speaker_bounds(
                    ctx["min_speakers"],  # type: ignore[arg-type]
                    ctx["max_speakers"],  # type: ignore[arg-type]
                    str(ctx["speaker_names_hint"]),
                )
                ctx["resolved_min"] = min_s
                ctx["resolved_max"] = max_s
            elif step == "Then min_speakers is 3 and max_speakers is 3":
                self.assertEqual(ctx["resolved_min"], 3)
                self.assertEqual(ctx["resolved_max"], 3)
            elif step == "Given a generated transcript HTML file for a 2-speaker meeting":
                with tempfile.TemporaryDirectory() as tmp:
                    html_path = Path(tmp) / "mote_transkripsjon.html"
                    turns: list[mote_core.TurnDict] = [
                        {"speaker": "SPEAKER_00", "start": 0.0, "end": 2.0, "text": "Hei"},
                        {"speaker": "SPEAKER_01", "start": 2.5, "end": 4.0, "text": "Hallo"},
                    ]
                    mote_core.build_transcript_html_and_text(
                        turns, {"SPEAKER_00": "Kari", "SPEAKER_01": "Ola"}, html_path, "Test"
                    )
                    ctx["html_content"] = html_path.read_text(encoding="utf-8")
            elif step == "When inspecting the generated transcript HTML content":
                self.assertTrue(bool(ctx.get("html_content")))
            elif step == 'Then it contains the "saveUpdatedHtml()" export function and "Lagre HTML" button':
                html_content = str(ctx["html_content"])
                self.assertIn("saveUpdatedHtml()", html_content)
                self.assertIn("Lagre HTML", html_content)
            elif step == "Given the desktop GUI template app.html is loaded":
                ctx["app_html"] = mote_gui._load_app_html()
            elif step == "When inspecting the app.html layout structure":
                self.assertTrue(bool(ctx.get("app_html")))
            elif step == "Then advanced settings and context textareas are placed in collapsible details drawers with a live summary pill":
                app_html = str(ctx["app_html"])
                self.assertIn('id="advanced_settings_drawer"', app_html)
                self.assertIn('id="context_notes_drawer"', app_html)
                self.assertIn('id="settings_summary_pill"', app_html)
                self.assertIn("updateSettingsSummary()", app_html)
            elif step == "And a 3-tab utilitarian layout with a dual-mode vintage oscilloscope is used":
                app_html = str(ctx["app_html"])
                for tab_id in (
                    "tab_record",
                    "tab_transcribe",
                    "tab_settings",
                    "panel_record",
                    "panel_transcribe",
                    "panel_settings",
                    "scope_canvas",
                    "color_scheme_select",
                ):
                    self.assertIn(f'id="{tab_id}"', app_html, f"Missing id='{tab_id}' in app.html")
                self.assertIn("#efe7d5", app_html)
                self.assertIn("#08120c", app_html)
                self.assertIn("#6ee7b7", app_html)
            elif step == "And all required pywebview DOM element IDs are preserved":
                app_html = str(ctx["app_html"])
                required_ids = [
                    "dropzone",
                    "selected-file",
                    "rec_btn",
                    "rec_timer",
                    "live_level_badge",
                    "auto_speak_guide",
                    "live_transcribe_chk",
                    "prompt_banner",
                    "live_check_panel",
                    "meeting_title",
                    "speaker_names_hint",
                    "agenda_text",
                    "manual_notes_text",
                    "min_speakers",
                    "max_speakers",
                    "note_mode",
                    "out_dir",
                    "html_name",
                    "notes_name",
                    "notes_html_name",
                    "model_profile",
                    "whisper_model",
                    "ollama_model",
                    "language",
                    "hf_token",
                    "hw_resource_banner",
                    "hw_resource_text",
                    "apply_rec_btn",
                    "ckpt_bar",
                    "ckpt_s1",
                    "ckpt_s2",
                    "ckpt_s3",
                    "ckpt_s4",
                    "ckpt_s5",
                    "task_mode",
                    "conflict-msg",
                    "check_audio_btn",
                    "stop_btn",
                    "run_btn",
                    "progress_label",
                    "progress_val",
                    "progress_bar",
                    "log",
                ]
                for dom_id in required_ids:
                    self.assertIn(f'id="{dom_id}"', app_html, f"Missing required DOM id='{dom_id}' in app.html")
            elif step == 'Given the CLI parser is built with ui_lang "en" and "no"':
                ctx["parser_en"] = mote_core.build_cli_parser(ui_lang="en")  # type: ignore[call-arg]
                ctx["parser_no"] = mote_core.build_cli_parser(ui_lang="no")  # type: ignore[call-arg]
            elif step == "When formatting CLI help output for both languages":
                ctx["help_en"] = ctx["parser_en"].format_help()  # type: ignore[attr-defined]
                ctx["help_no"] = ctx["parser_no"].format_help()  # type: ignore[attr-defined]
            elif step == 'Then the English help text contains "Steno - a modern annalist for your meetings - an automaton stenographer" and "100% local meeting transcription" and "--ui-lang"':
                self.assertIn("Steno - a modern annalist for your meetings - an automaton stenographer", str(ctx["help_en"]))
                self.assertIn("100% local meeting transcription", str(ctx["help_en"]))
                self.assertIn("--ui-lang", str(ctx["help_en"]))
            elif step == 'And the Norwegian help text contains "Steno - a modern annalist for your meetings - an automaton stenographer" and "100% lokal møtetranskripsjon" and "--ui-lang"':
                self.assertIn("Steno - a modern annalist for your meetings - an automaton stenographer", str(ctx["help_no"]))
                self.assertIn("100% lokal møtetranskripsjon", str(ctx["help_no"]))
                self.assertIn("--ui-lang", str(ctx["help_no"]))
            elif step == 'And app.html contains the English and Norwegian UI localization toggle "setUiLanguage"':
                app_html = mote_gui._load_app_html()
                self.assertIn("setUiLanguage", app_html)
                self.assertIn('id="ui_lang_select"', app_html)
            elif step == "Given cross-platform ffmpeg microphone commands are generated for darwin, win32, and linux":
                fn = getattr(mote_core, "build_ffmpeg_mic_record_cmd", None)
                self.assertIsNotNone(fn, "build_ffmpeg_mic_record_cmd missing in mote.core")
                assert callable(fn)
                ctx["cmd_darwin"] = fn("ffmpeg", Path("/tmp/rec.wav"), platform_str="darwin", os_name="posix")
                ctx["cmd_win32"] = fn("ffmpeg.exe", Path("C:/tmp/rec.wav"), platform_str="win32", os_name="nt")
                ctx["cmd_linux"] = fn("ffmpeg", Path("/tmp/rec.wav"), platform_str="linux", os_name="posix")
            elif step == "When inspecting the generated ffmpeg arguments and the www/rec release folder":
                root_dir = Path(__file__).resolve().parent.parent
                ctx["www_rec_index"] = root_dir / "www" / "rec" / "index.html"
                ctx["www_rec_dir"] = root_dir / "www" / "rec"
            elif step == 'Then darwin uses "avfoundation", win32 uses "dshow", and linux uses "pulse" or "alsa"':
                self.assertIn("avfoundation", list(ctx["cmd_darwin"]))  # type: ignore[arg-type]
                self.assertIn("dshow", list(ctx["cmd_win32"]))  # type: ignore[arg-type]
                cmd_linux = list(ctx["cmd_linux"])  # type: ignore[arg-type]
                self.assertTrue("pulse" in cmd_linux or "alsa" in cmd_linux)
            elif step == "And www/rec/index.html links to the latest GitHub Release in The Chronicle broadsheet style without bundling binaries in www/rec":
                idx_path = ctx["www_rec_index"]
                www_rec_dir = ctx["www_rec_dir"]
                assert isinstance(idx_path, Path) and isinstance(www_rec_dir, Path)
                self.assertTrue(idx_path.is_file(), f"Missing {idx_path}")
                self.assertFalse((www_rec_dir / "steno.py").exists(), "www/rec/steno.py must not be bundled in git")
                self.assertFalse((www_rec_dir / "steno.com").exists(), "www/rec/steno.com must not be bundled in git")
                idx_html = idx_path.read_text(encoding="utf-8")
                self.assertIn("The Chronicle", idx_html)
                self.assertIn("broadsheet-grid", idx_html)
                self.assertIn("https://github.com/e12e/steno/releases/latest/download/steno.com", idx_html)
                self.assertIn("https://github.com/e12e/steno/releases/latest/download/SHA256SUMS.txt", idx_html)
                self.assertIn("a modern annalist for your meetings", idx_html.lower())
                self.assertIn("an automaton stenographer", idx_html.lower())
                self.assertIn("macOS", idx_html)
                self.assertIn("Windows", idx_html)
                self.assertIn("Linux", idx_html)
            elif step == "Given a target machine without python3 pre-installed":
                root_dir = Path(__file__).resolve().parent.parent
                ctx["root_dir"] = root_dir
                ctx["dist_steno"] = root_dir / "dist" / "steno.py"
                ctx["www_rec_dir"] = root_dir / "www" / "rec"
            elif step == "When inspecting the polyglot header of dist/steno.py and the universal installers in www/rec":
                dist_steno = ctx["dist_steno"]
                assert isinstance(dist_steno, Path)
                ctx["steno_head"] = "\n".join(dist_steno.read_text(encoding="utf-8").splitlines()[:35])
            elif step == 'Then dist/steno.py uses "# 2>nul & goto :windows_boot" so both /bin/sh and cmd.exe boot without python3':
                head = str(ctx["steno_head"])
                self.assertIn("#!/bin/sh", head)
                self.assertIn("# 2>nul & goto :windows_boot", head)
                self.assertNotIn("goto :windows_boot >/dev/null", head)
                self.assertIn("wget -qO- https://astral.sh/uv/install.sh", head)
                self.assertIn("/etc/alpine-release", head)
            elif step == "And www/rec/install.sh installs the steno launcher into a custom prefix using /bin/sh":
                import subprocess

                www_rec_dir = ctx["www_rec_dir"]
                dist_steno = ctx["dist_steno"]
                assert isinstance(www_rec_dir, Path) and isinstance(dist_steno, Path)
                install_sh = www_rec_dir / "install.sh"
                self.assertTrue(install_sh.is_file(), f"Missing {install_sh}")
                self.assertIn(
                    "https://github.com/e12e/steno/releases/latest/download/steno.py",
                    install_sh.read_text(encoding="utf-8"),
                )
                if os.name == "posix":
                    with tempfile.TemporaryDirectory() as tmp:
                        env = os.environ.copy()
                        env["STENO_INSTALL_DIR"] = str(Path(tmp) / "share" / "steno")
                        env["STENO_BIN_DIR"] = str(Path(tmp) / "bin")
                        env["STENO_SOURCE_FILE"] = str(dist_steno)
                        env["STENO_SKIP_UV_WARMUP"] = "1"
                        proc = subprocess.run(
                            ["/bin/sh", str(install_sh)],
                            env=env,
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        self.assertEqual(proc.returncode, 0, msg=f"install.sh failed: {proc.stderr}\n{proc.stdout}")
                        installed_bin = Path(tmp) / "bin" / "steno"
                        installed_script = Path(tmp) / "share" / "steno" / "steno.py"
                        self.assertTrue(installed_bin.is_file(), "install.sh did not create bin/steno wrapper")
                        self.assertTrue(installed_script.is_file(), "install.sh did not copy steno.py")
            elif step == "And www/rec/install.ps1 and www/rec/steno.cmd provide zero-Python Windows installation and double-click launch":
                www_rec_dir = ctx["www_rec_dir"]
                assert isinstance(www_rec_dir, Path)
                install_ps1 = www_rec_dir / "install.ps1"
                steno_cmd = www_rec_dir / "steno.cmd"
                idx_html = (www_rec_dir / "index.html").read_text(encoding="utf-8")
                self.assertTrue(install_ps1.is_file(), f"Missing {install_ps1}")
                self.assertTrue(steno_cmd.is_file(), f"Missing {steno_cmd}")
                ps1_text = install_ps1.read_text(encoding="utf-8")
                cmd_text = steno_cmd.read_text(encoding="utf-8")
                self.assertIn("astral.sh/uv/install.ps1", ps1_text)
                self.assertIn("https://github.com/e12e/steno/releases/latest/download/steno.py", ps1_text)
                self.assertIn("https://github.com/e12e/steno/releases/latest/download/SHA256SUMS.txt", ps1_text)
                self.assertIn("https://github.com/e12e/steno/releases/latest/download/steno.py", cmd_text)
                self.assertIn("uv run --python 3.12", cmd_text)
                self.assertIn('href="https://github.com/e12e/steno/releases/latest/download/steno.com"', idx_html)
                self.assertNotIn('download="install.sh"', idx_html)
                self.assertNotIn('download="install.ps1"', idx_html)
                self.assertNotIn('download="steno.cmd"', idx_html)
                self.assertNotIn('download="steno.py"', idx_html)
            elif step == "Given the Cosmopolitan APE binary dist/steno.com and dist/SHA256SUMS.txt":
                root_dir = Path(__file__).resolve().parent.parent
                ctx["dist_com"] = root_dir / "dist" / "steno.com"
                ctx["dist_py"] = root_dir / "dist" / "steno.py"
                ctx["dist_sums"] = root_dir / "dist" / "SHA256SUMS.txt"
                ctx["www_idx"] = root_dir / "www" / "rec" / "index.html"
            elif step == "When running install_steno_app and uninstall_steno_app in an isolated prefix and inspecting the GUI File menu":
                install_fn = getattr(mote_core, "install_steno_app", None)
                uninstall_fn = getattr(mote_core, "uninstall_steno_app", None)
                self.assertTrue(callable(install_fn), "mote.core.install_steno_app is missing")
                self.assertTrue(callable(uninstall_fn), "mote.core.uninstall_steno_app is missing")
                ctx["install_fn"] = install_fn
                ctx["uninstall_fn"] = uninstall_fn
                ctx["gui_html"] = mote_gui.HTML
            elif step == "Then dist/steno.com has a valid MZqFpD APE + 64-bit PE32+ header and embeds the steno.py payload":
                import struct

                dist_com = ctx["dist_com"]
                dist_py = ctx["dist_py"]
                dist_sums = ctx["dist_sums"]
                www_idx = ctx["www_idx"]
                assert (
                    isinstance(dist_com, Path)
                    and isinstance(dist_py, Path)
                    and isinstance(dist_sums, Path)
                    and isinstance(www_idx, Path)
                )
                self.assertTrue(dist_com.is_file(), f"Missing {dist_com}")
                self.assertTrue(dist_py.is_file(), f"Missing {dist_py}")
                self.assertTrue(dist_sums.is_file(), f"Missing {dist_sums}")
                com_bytes = dist_com.read_bytes()
                sha_com = hashlib.sha256(com_bytes).hexdigest()
                sha_py = hashlib.sha256(dist_py.read_bytes()).hexdigest()
                sums_text = dist_sums.read_text(encoding="utf-8")
                self.assertIn(f"{sha_com}  steno.com", sums_text)
                self.assertIn(f"{sha_py}  steno.py", sums_text)
                self.assertTrue(com_bytes.startswith(b"MZqFpD="), "steno.com must start with Cosmopolitan APE MZqFpD= magic")
                e_lfanew = struct.unpack_from("<I", com_bytes, 0x3C)[0]
                self.assertEqual(com_bytes[e_lfanew : e_lfanew + 4], b"PE\x00\x00", "Invalid PE signature at e_lfanew")
                machine = struct.unpack_from("<H", com_bytes, e_lfanew + 4)[0]
                self.assertEqual(machine, 0x8664, "PE header must target x86_64 (0x8664)")
                opt_magic = struct.unpack_from("<H", com_bytes, e_lfanew + 24)[0]
                self.assertEqual(opt_magic, 0x020B, "PE optional header must be PE32+ (0x020B)")
                self.assertIn(b"# === STENO_PAYLOAD_BEGIN ===", com_bytes)
                self.assertIn("https://github.com/e12e/steno/releases/latest/download/steno.com", www_idx.read_text(encoding="utf-8"))
            elif step == "And install_steno_app creates the cached app directory, CLI launcher, and desktop entry, and uninstall_steno_app removes them cleanly":
                install_fn = ctx["install_fn"]
                uninstall_fn = ctx["uninstall_fn"]
                assert callable(install_fn) and callable(uninstall_fn)
                with tempfile.TemporaryDirectory() as tmp:
                    tmp_root = Path(tmp)
                    res_inst = install_fn(target_root=tmp_root, platform_str="darwin")
                    self.assertTrue(res_inst["ok"])
                    app_dir = Path(res_inst["app_dir"])
                    launcher = Path(res_inst["launcher_path"])
                    desktop_entry = Path(res_inst["desktop_entry"])
                    mote_cache = tmp_root / ".local" / "share" / "mote_transcribe"
                    mote_cache.mkdir(parents=True, exist_ok=True)
                    (mote_cache / "dummy_model.bin").write_bytes(b"1234")
                    self.assertTrue(app_dir.is_dir())
                    self.assertTrue(launcher.is_file())
                    self.assertTrue(desktop_entry.exists())
                    res_uninst = uninstall_fn(target_root=tmp_root, platform_str="darwin")
                    self.assertTrue(res_uninst["ok"])
                    self.assertFalse(app_dir.exists(), "app_dir should be removed on uninstall")
                    self.assertFalse(mote_cache.exists(), "mote_transcribe cache should be removed on uninstall")
                    self.assertFalse(launcher.exists(), "CLI launcher should be removed on uninstall")
                    self.assertFalse(desktop_entry.exists(), "Desktop entry should be removed on uninstall")
            elif step == "And the desktop GUI includes a File menu with an Uninstall option and a Yes/No confirmation modal connected to MoteApi.uninstall_app":
                gui_html = str(ctx["gui_html"])
                self.assertNotIn("file_menu_btn", gui_html)
                self.assertIn("menu_install_btn", gui_html)
                self.assertIn("menu_uninstall_btn", gui_html)
                self.assertIn("uninstall_modal", gui_html)
                self.assertIn("confirm_uninstall_yes_btn", gui_html)
                self.assertIn("confirm_uninstall_no_btn", gui_html)
                self.assertTrue(callable(getattr(mote_gui, "build_native_app_menu", None)))
                api = mote_gui.MoteApi()
                self.assertTrue(hasattr(api, "uninstall_app"), "MoteApi.uninstall_app is missing")
                self.assertTrue(hasattr(api, "install_app"), "MoteApi.install_app is missing")
                parser = mote_core.build_cli_parser("en", ["--help"])
                help_en = parser.format_help()
                self.assertIn("--install", help_en)
                self.assertIn("--uninstall", help_en)
            elif step == "Given target environments for Android Termux (aarch64-linux-android), Linux (arm64 and amd64), and Windows 11 (arm64 and amd64)":
                root_dir = Path(__file__).resolve().parent.parent
                ctx["root_dir"] = root_dir
                ctx["dist_com"] = root_dir / "dist" / "steno.com"
                ctx["dist_py"] = root_dir / "dist" / "steno.py"
            elif step == "When resolving CPU architecture, POSIX shell paths, Termux package bootstrap, and PE32+ import tables in steno.com":
                dist_com = ctx["dist_com"]
                dist_py = ctx["dist_py"]
                assert isinstance(dist_com, Path) and isinstance(dist_py, Path)
                ctx["com_bytes"] = dist_com.read_bytes()
                ctx["py_text"] = dist_py.read_text(encoding="utf-8")
            elif step == "Then detect_cpu_arch normalizes arm64 and amd64 across Linux, macOS, Termux, and Windows WOW64":
                self.assertEqual(mote_core.detect_cpu_arch("aarch64", {}), "arm64")
                self.assertEqual(mote_core.detect_cpu_arch("arm64", {}), "arm64")
                self.assertEqual(mote_core.detect_cpu_arch("armv8l", {}), "arm64")
                self.assertEqual(mote_core.detect_cpu_arch("x86_64", {}), "amd64")
                self.assertEqual(mote_core.detect_cpu_arch("AMD64", {}), "amd64")
                self.assertEqual(
                    mote_core.detect_cpu_arch("AMD64", {"PROCESSOR_ARCHITEW6432": "ARM64"}),
                    "arm64",
                )
                py_text = str(ctx["py_text"])
                self.assertIn("platform_machine == 'x86_64'", py_text)
                self.assertIn("platform_machine == 'AMD64'", py_text)
            elif step == "And Termux (aarch64-linux-android) resolves $PREFIX/bin/sh, uses pulse audio capture, and executes steno.com without /bin/sh or uv wheels":
                import subprocess

                self.assertTrue(mote_core.is_termux({"TERMUX_VERSION": "0.118.1"}, prefix_dir=Path("/nonexistent")))
                self.assertTrue(
                    mote_core.is_termux({"PREFIX": "/data/data/com.termux/files/usr"}, prefix_dir=Path("/nonexistent"))
                )
                self.assertFalse(mote_core.is_termux({}, prefix_dir=Path("/nonexistent")))
                cmd_tmx = mote_core.build_ffmpeg_mic_record_cmd(
                    "ffmpeg",
                    Path("/tmp/tmx.wav"),
                    platform_str="linux-android",
                    os_name="posix",
                    env={"TERMUX_VERSION": "0.118.1"},
                )
                self.assertEqual(cmd_tmx[:6], ["ffmpeg", "-y", "-f", "pulse", "-i", "default"])
                with tempfile.TemporaryDirectory() as tmp:
                    tmp_path = Path(tmp)
                    fake_prefix = tmp_path / "data" / "data" / "com.termux" / "files" / "usr"
                    (fake_prefix / "bin").mkdir(parents=True, exist_ok=True)
                    fake_sh = fake_prefix / "bin" / "sh"
                    fake_sh.write_text('#!/bin/sh\nexec /bin/sh "$@"\n', encoding="utf-8")
                    fake_sh.chmod(0o755)
                    self.assertEqual(
                        mote_core.resolve_posix_shell({"PREFIX": str(fake_prefix)}),
                        str(fake_sh),
                    )
                    res_tmx = mote_core.install_steno_app(target_root=tmp_path, platform_str="linux-android")
                    self.assertTrue(res_tmx["ok"])
                    self.assertTrue(Path(res_tmx["launcher_path"]).is_file())
                    self.assertTrue(Path(res_tmx["desktop_entry"]).is_file())

                    # Execute steno.com under simulated Termux environment (--self-test) on POSIX
                    if os.name == "posix":
                        env_tmx = os.environ.copy()
                        env_tmx["HOME"] = str(tmp_path)
                        env_tmx["TERMUX_VERSION"] = "0.118.1"
                        env_tmx["PREFIX"] = str(fake_prefix)
                        env_tmx["PATH"] = f"{fake_prefix / 'bin'}:/usr/bin:/bin"
                        env_tmx["STENO_INSTALL_DIR"] = str(tmp_path / "steno_app")
                        proc = subprocess.run(
                            [str(fake_sh), str(ctx["dist_com"]), "--self-test"],
                            env=env_tmx,
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        self.assertEqual(proc.returncode, 0, msg=f"Termux steno.com failed: {proc.stderr}\n{proc.stdout}")
                        self.assertIn("SELF_TEST_OK", proc.stdout)
            elif step == "And the Windows PE32+ code section in steno.com imports KERNEL32.dll and msvcrt.dll to extract and launch steno.py on amd64 and arm64":
                import ast
                import base64
                import re
                import struct

                com_bytes = ctx["com_bytes"]
                py_text = str(ctx["py_text"])
                assert isinstance(com_bytes, bytes)
                e_lfanew = struct.unpack_from("<I", com_bytes, 0x3C)[0]
                # DataDirectory[1] (Import Table RVA & Size) is at optional header offset 112 + 8 = 120
                imp_rva, imp_size = struct.unpack_from("<II", com_bytes, e_lfanew + 24 + 120)
                self.assertEqual(imp_rva, 0x1080)
                self.assertGreaterEqual(imp_size, 60)
                self.assertIn(b"KERNEL32.dll\x00", com_bytes)
                self.assertIn(b"msvcrt.dll\x00", com_bytes)
                self.assertIn(b"GetModuleFileNameW\x00", com_bytes)
                self.assertIn(b"GetCommandLineW\x00", com_bytes)
                self.assertIn(b"SetEnvironmentVariableW\x00", com_bytes)
                self.assertIn("STENO_SELF\x00".encode("utf-16le"), com_bytes)
                self.assertIn("STENO_CMDLINE\x00".encode("utf-16le"), com_bytes)
                m_enc = re.search(rb"-EncodedCommand\s+([A-Za-z0-9+/=]+)\x00", com_bytes)
                self.assertIsNotNone(m_enc, "Windows launcher must use PowerShell -EncodedCommand")
                assert m_enc is not None
                ps_script = base64.b64decode(m_enc.group(1)).decode("utf-16le")
                self.assertIn("& uv run --python 3.12 --script $p @g", ps_script)
                self.assertNotIn('iex "uv run', ps_script)

                # Verify the PowerShell marker extracts the exact steno.py payload (not the POSIX sed header)
                m_marker = re.search(r'\$m="([^"]+)";', ps_script)
                self.assertIsNotNone(m_marker, "PowerShell launcher must define payload marker $m")
                assert m_marker is not None
                ps_marker = m_marker.group(1).replace("`n", "\n")
                decoded_com = com_bytes.decode("utf-8", errors="replace")
                idx = decoded_com.find(ps_marker)
                self.assertGreater(idx, e_lfanew, "Payload marker matched inside POSIX header before PE section")
                extracted_py = decoded_com[idx + len(ps_marker) :]
                self.assertEqual(extracted_py, py_text)
                ast.parse(extracted_py)

                if sys.platform == "win32":
                    import subprocess

                    with tempfile.TemporaryDirectory() as win_tmp:
                        env_win = os.environ.copy()
                        env_win["STENO_INSTALL_DIR"] = win_tmp
                        proc_win = subprocess.run(
                            [str(ctx["dist_com"]), "--self-test"],
                            env=env_win,
                            capture_output=True,
                            text=True,
                            check=False,
                        )
                        self.assertEqual(
                            proc_win.returncode,
                            0,
                            msg=f"Windows steno.com failed: {proc_win.stderr}\n{proc_win.stdout}",
                        )
                        self.assertIn("SELF_TEST_OK", proc_win.stdout)
                        extracted_path = Path(win_tmp) / "steno.py"
                        self.assertTrue(extracted_path.is_file())
                        dist_py = ctx["dist_py"]
                        assert isinstance(dist_py, Path)
                        self.assertEqual(extracted_path.read_bytes(), dist_py.read_bytes())
            elif step == "Given a ChromeOS Crostini or Linux environment where neither gi (GTK) nor qtpy (Qt) is installed":
                has_fn = getattr(mote_gui, "has_native_webview_backend", None)
                self.assertTrue(callable(has_fn), "mote.gui.has_native_webview_backend is missing")
                assert callable(has_fn)
                self.assertFalse(
                    has_fn(platform_str="linux", find_spec_fn=lambda _name: None),
                    "Should return False on Linux when neither gi nor qtpy is installed",
                )
            elif step == "When starting the local browser GUI bridge server for Steno":
                create_srv = getattr(mote_gui, "create_browser_gui_server", None)
                self.assertTrue(callable(create_srv), "mote.gui.create_browser_gui_server is missing")
                assert callable(create_srv)
                api = mote_gui.MoteApi()
                srv, bridge, url = create_srv(api, mote_gui.HTML, port=0)
                if srv is not None:
                    srv.server_close()
                ctx["browser_srv"] = srv
                ctx["browser_bridge"] = bridge
                ctx["browser_url"] = url
                ctx["browser_api"] = api
            elif step == "Then GET / serves the app HTML with the window.pywebview.api browser bridge injected":
                bridge = ctx["browser_bridge"]
                status, _ctype, body = bridge.handle_http_request("GET", "/")
                self.assertEqual(status, 200)
                page_html = body.decode("utf-8")
                self.assertIn("steno-browser-bridge", page_html)
                self.assertIn("window.pywebview", page_html)
                self.assertIn("pywebviewready", page_html)
            elif step == "And POST /api/get_defaults and GET /api/_events and POST /api/_upload_file bridge MoteApi calls without GTK or Qt":
                bridge = ctx["browser_bridge"]
                tok = bridge.auth_token
                self.assertTrue(len(tok) >= 16)

                # Reject missing token, DNS rebinding Host, CSRF Origin, and non-JSON Content-Type
                st_unauth, _, _ = bridge.handle_http_request(
                    "POST", "/api/get_defaults", {"Content-Type": "application/json"}, b'{"args": []}'
                )
                self.assertEqual(st_unauth, 403)
                st_host, _, _ = bridge.handle_http_request(
                    "POST",
                    "/api/get_defaults",
                    {"Host": "evil.example:8080", "Content-Type": "application/json", "X-Steno-Token": tok},
                    b'{"args": []}',
                )
                self.assertEqual(st_host, 403)
                st_origin, _, _ = bridge.handle_http_request(
                    "POST",
                    "/api/get_defaults",
                    {"Origin": "https://evil.example", "Content-Type": "application/json", "X-Steno-Token": tok},
                    b'{"args": []}',
                )
                self.assertEqual(st_origin, 403)
                st_ctype, _, _ = bridge.handle_http_request(
                    "POST",
                    "/api/get_defaults",
                    {"Content-Type": "text/plain", "X-Steno-Token": tok},
                    b'{"args": []}',
                )
                self.assertEqual(st_ctype, 415)

                status, _ctype, body = bridge.handle_http_request(
                    "POST",
                    "/api/get_defaults",
                    {"Host": "127.0.0.1:8080", "Content-Type": "application/json", "X-Steno-Token": tok},
                    b'{"args": []}',
                )
                self.assertEqual(status, 200)
                data = json.loads(body.decode("utf-8"))
                self.assertTrue(data["ok"])
                self.assertIn("default_out_dir", data["result"])
                self.assertEqual(data["result"]["hf_token"], "", "Bridge must not expose raw HF token")

                bridge.evaluate_js("updateProgress(42, 'Testing ChromeOS')")
                status_ev, _ctype_ev, ev_body = bridge.handle_http_request(
                    "GET", "/api/_events", {"X-Steno-Token": tok}
                )
                self.assertEqual(status_ev, 200)
                ev_data = json.loads(ev_body.decode("utf-8"))
                self.assertIn("updateProgress(42, 'Testing ChromeOS')", ev_data["events"])

                wav_bytes = mote_core.build_wav_bytes_from_pcm16(b"\x00\x00" * 800, 16000)
                status_up, _ctype_up, up_body = bridge.handle_http_request(
                    "POST",
                    "/api/_upload_file",
                    {
                        "Content-Type": "application/octet-stream",
                        "X-Steno-Token": tok,
                        "X-Steno-Filename": "chromeos_test.wav",
                        "X-Steno-Kind": "audio",
                    },
                    wav_bytes,
                )
                self.assertEqual(status_up, 200)
                up_data = json.loads(up_body.decode("utf-8"))
                self.assertTrue(up_data["ok"])
                self.assertTrue(Path(up_data["result"]["audio_path"]).is_file())
                Path(up_data["result"]["audio_path"]).unlink(missing_ok=True)
            elif step == "Given a remote audio, video stream, or podcast URL":
                ctx["audio_url"] = "https://hypertekst.net/steno/test_meeting.opus"
                ctx["stream_url"] = "https://example.com/live/press_conference.m3u8"
            elif step == "When downloading and extracting audio from the media URL via download_media_url_audio":
                self.assertTrue(mote_core.is_media_url(str(ctx["audio_url"])))
                self.assertTrue(mote_core.is_media_url(str(ctx["stream_url"])))
                self.assertFalse(mote_core.is_media_url("/local/path/recording.wav"))
                self.assertFalse(mote_core.is_media_url(Path("meeting.m4a")))
            elif step == "Then ffmpeg extracts 16kHz mono audio without downloading video tracks":
                with tempfile.TemporaryDirectory() as tmp:
                    tmp_dir = Path(tmp)
                    logs: list[str] = []
                    with mock.patch("subprocess.run") as mock_run:
                        mock_run.return_value = mock.Mock(returncode=0)
                        out_wav = mote_core.download_media_url_audio(
                            str(ctx["audio_url"]),
                            out_dir=tmp_dir,
                            log_fn=logs.append,
                            ffmpeg_bin="ffmpeg",
                        )
                        self.assertEqual(out_wav.suffix, ".wav")
                        self.assertTrue(mock_run.called)
                        cmd = mock_run.call_args[0][0]
                        self.assertIn("-vn", cmd, "Must disable video decoding with -vn")
                        self.assertIn("16000", cmd)
                        self.assertIn("pcm_s16le", cmd)
                        self.assertIn(str(ctx["audio_url"]), cmd)
            elif step == "And the CLI dispatches direct URLs to audio download and downstream pipeline":
                with tempfile.TemporaryDirectory() as tmp:
                    fake_wav = Path(tmp) / "downloaded.wav"
                    fake_wav.write_bytes(b"RIFF....WAVE")
                    with mock.patch.object(mote_core, "download_media_url_audio", return_value=fake_wav) as mock_dl:
                        with mock.patch.object(mote_core, "get_checkpoint_status_dict", return_value={"ok": True}):
                            rc = mote_core.cli_main(["https://hypertekst.net/steno/test_meeting.opus", "--status"])
                            self.assertEqual(rc, 0)
                            mock_dl.assert_called_once()
                            call_url = mock_dl.call_args.kwargs.get("url") or (mock_dl.call_args[0][0] if mock_dl.call_args[0] else None)
                            self.assertEqual(call_url, "https://hypertekst.net/steno/test_meeting.opus")
            elif step == "And the GUI provides fetch_media_url to load remote audio streams into the meeting workflow":
                api = mote_gui.MoteApi()
                self.assertTrue(hasattr(api, "fetch_media_url"))
                with tempfile.TemporaryDirectory() as tmp:
                    fake_wav = Path(tmp) / "stream.wav"
                    fake_wav.write_bytes(b"RIFF....WAVE")
                    with mock.patch.object(mote_gui, "download_media_url_audio", return_value=fake_wav):
                        res = api.fetch_media_url("https://example.com/stream.m3u8", out_dir=tmp)
                        self.assertIsNotNone(res)
                        self.assertEqual(res["audio_path"], str(fake_wav))
                        self.assertIn("html_name", res)
            elif step == "Given the local UX state machine in app.html and MoteApi":
                ctx["app_html"] = mote_gui._load_app_html()
                ctx["api"] = mote_gui.MoteApi()
            elif step == "When inspecting voiceover configuration, microphone controls, and state machine transitions":
                self.assertTrue(bool(ctx.get("app_html")))
                self.assertIsNotNone(ctx.get("api"))
            elif step == "Then voiceover does not autoplay by default and uses pre-generated high-quality audio files":
                app_html = str(ctx["app_html"])
                import inspect

                # 1. Voiceover checkbox must NOT be checked by default in app.html
                self.assertNotRegex(
                    app_html,
                    r'<input[^>]*id="auto_speak_guide"[^>]*checked',
                    "auto_speak_guide must not be checked (autoplay) by default",
                )
                # 2. start_recording must default speak_guide to False
                sig = inspect.signature(mote_gui.MoteApi.start_recording)
                self.assertEqual(
                    sig.parameters["speak_guide"].default,
                    False,
                    "MoteApi.start_recording must default speak_guide=False so voiceover never autoplays",
                )
                # 3. Pre-generated high-quality neural voiceover audio must be available for both 'no' and 'en'
                ensure_vo = getattr(mote_core, "ensure_pregenerated_voiceover", None)
                self.assertTrue(callable(ensure_vo), "mote.core.ensure_pregenerated_voiceover is missing")
                assert callable(ensure_vo)
                with tempfile.TemporaryDirectory() as tmp:
                    vo_no = ensure_vo("no", cache_dir=Path(tmp))
                    vo_en = ensure_vo("en", cache_dir=Path(tmp))
                    self.assertIsNotNone(vo_no)
                    self.assertIsNotNone(vo_en)
                    assert isinstance(vo_no, Path) and isinstance(vo_en, Path)
                    self.assertTrue(vo_no.is_file() and vo_no.stat().st_size > 4000)
                    self.assertTrue(vo_en.is_file() and vo_en.stat().st_size > 4000)
            elif step == "And MoteApi lists available audio input devices, system volume, and supports microphone selection and dB gain boost":
                api = ctx["api"]
                self.assertTrue(hasattr(api, "get_audio_input_status"), "MoteApi.get_audio_input_status missing")
                self.assertTrue(hasattr(api, "set_mic_volume"), "MoteApi.set_mic_volume missing")
                self.assertTrue(hasattr(api, "open_sound_settings"), "MoteApi.open_sound_settings missing")
                self.assertTrue(hasattr(api, "test_microphone"), "MoteApi.test_microphone missing")
                devs = mote_core.list_audio_input_devices(platform_str="darwin")
                self.assertIsInstance(devs, list)
                self.assertGreaterEqual(len(devs), 1)
                self.assertIn("id", devs[0])
                self.assertIn("name", devs[0])
                cmd_gain = mote_core.build_ffmpeg_mic_record_cmd(
                    "ffmpeg",
                    Path("/tmp/gain.wav"),
                    platform_str="darwin",
                    os_name="posix",
                    mic_device=":0",
                    gain_db=12.0,
                    auto_gain=True,
                )
                self.assertIn(":0", cmd_gain)
                self.assertIn("-af", cmd_gain)
                af_val = cmd_gain[cmd_gain.index("-af") + 1]
                self.assertIn("12.0dB", af_val)
                self.assertIn("dynaudnorm", af_val)
                self.assertIn("afftdn", af_val)
                self.assertTrue(hasattr(mote_core, "start_mic_record_process"), "start_mic_record_process missing")
                self.assertTrue(hasattr(api, "toggle_play_audio"), "MoteApi.toggle_play_audio missing")
                self.assertTrue(hasattr(api, "open_file_in_os"), "MoteApi.open_file_in_os missing")
            elif step == "And the UX state machine supports Record (meeting or lecture), Existing File, Stream/URL, Context via File or Link, and Resume Transcription":
                app_html = str(ctx["app_html"])
                api = ctx["api"]
                for required_token in (
                    "UX_STATE_MACHINE",
                    "setUxIntent",
                    "setSessionFormat",
                    "setContextAvailability",
                    "setUxStep",
                    "mic_device_select",
                    "mic_gain_select",
                    "sys_mic_vol",
                    "fetchContextFromLink",
                    "refreshResumableSessions",
                    "play_audio_btn",
                    "togglePlaySelectedAudio",
                    "open_transcript_btn",
                    "open_notes_html_btn",
                    "openGeneratedFile",
                    "updateMicTestState",
                    "toggleLogDrawer",
                ):
                    self.assertIn(required_token, app_html, f"Missing '{required_token}' in app.html UX state machine")
                self.assertTrue(hasattr(api, "fetch_context_url"), "MoteApi.fetch_context_url missing")
                self.assertTrue(hasattr(api, "list_resumable_sessions"), "MoteApi.list_resumable_sessions missing")
            else:
                self.fail(f"Unrecognized Gherkin step in '{name}': {step}")


class TestAARImprovements(unittest.TestCase):
    def test_dist_single_file_is_in_sync_with_sources(self) -> None:
        from scripts import build_single_file

        self.assertEqual(build_single_file.DIST_FILE.name, "steno.py")
        expected = build_single_file.generate_single_file_content()
        actual = build_single_file.DIST_FILE.read_text(encoding="utf-8")
        self.assertEqual(
            actual,
            expected,
            "dist/steno.py is out of sync with src/mote/* — run scripts/build_single_file.py",
        )
        self.assertTrue(build_single_file.DIST_COM_FILE.is_file(), "dist/steno.com is missing")
        self.assertTrue(build_single_file.DIST_SHA256_FILE.is_file(), "dist/SHA256SUMS.txt is missing")
        sums_text = build_single_file.DIST_SHA256_FILE.read_text(encoding="utf-8")
        sha_com = hashlib.sha256(build_single_file.DIST_COM_FILE.read_bytes()).hexdigest()
        sha_py = hashlib.sha256(expected.encode("utf-8")).hexdigest()
        self.assertIn(f"{sha_com}  steno.com", sums_text)
        self.assertIn(f"{sha_py}  steno.py", sums_text)

    def test_fallback_templates_are_compact_and_not_duplicated_bloat(self) -> None:
        self.assertLessEqual(
            len(mote_core._FALLBACK_TRANSCRIPT_TPL.splitlines()),
            35,
            "_FALLBACK_TRANSCRIPT_TPL in core.py should be a compact fallback, not 500+ lines of duplicated HTML",
        )
        self.assertLessEqual(
            len(mote_core._FALLBACK_NOTES_TPL.splitlines()),
            35,
            "_FALLBACK_NOTES_TPL in core.py should be a compact fallback, not 270+ lines of duplicated HTML",
        )

    def test_gui_worker_delegates_to_run_pipeline(self) -> None:
        api = mote_gui.MoteApi()
        with tempfile.TemporaryDirectory() as tmp:
            audio_file = Path(tmp) / "test.wav"
            audio_file.write_bytes(mote_core.build_wav_bytes_from_pcm16(b"\x00\x00" * 1600, 16000))
            with mock.patch.object(mote_gui, "run_pipeline") as mock_run_pipeline:
                mock_run_pipeline.return_value = {
                    "ok": True,
                    "input_path": audio_file,
                    "out_dir": Path(tmp),
                    "ckpt_dir": Path(tmp) / ".mote_checkpoints" / "test",
                    "html_path": Path(tmp) / "test_transkripsjon.html",
                    "notes_path": Path(tmp) / "test_referat.md",
                    "notes_html_path": Path(tmp) / "test_referat.html",
                    "executed_stages": ["1_asr"],
                    "effective_mode": "mote",
                    "speaker_map": {},
                    "turn_count": 1,
                }
                api._worker(
                    audio_path_str=str(audio_file),
                    out_dir_str=str(tmp),
                    html_name_str="test_transkripsjon.html",
                    notes_name_str="test_referat.md",
                    notes_html_name_str="test_referat.html",
                    whisper_model="NbAiLab/nb-whisper-small",
                    ollama_model="gemma4:e4b",
                    language="no",
                    hf_token="",
                    min_speakers_str="",
                    max_speakers_str="",
                    speaker_names_hint="Kari Nordmann, Ola Hansen",
                    meeting_title="Testmøte",
                    agenda_text="Sak 1",
                    note_mode="auto",
                    task_mode="only_1_asr",
                    manual_notes_text="Manuelle notater",
                )
                self.assertTrue(
                    mock_run_pipeline.called,
                    "MoteApi._worker should delegate pipeline execution to run_pipeline (DRY)",
                )

    def test_determine_stages_to_run_gui_task_modes_with_existing_checkpoints(self) -> None:
        self.assertEqual(
            mote_core.determine_stages_to_run("full", False, True, True, True, True, True),
            (True, True, True, True, True),
        )
        self.assertEqual(
            mote_core.determine_stages_to_run("from_3_diarize", False, True, True, True, True, True),
            (False, False, True, True, True),
        )
        self.assertEqual(
            mote_core.determine_stages_to_run("names_and_notes", False, True, True, True, True, True),
            (False, False, False, True, True),
        )
        self.assertEqual(
            mote_core.determine_stages_to_run("notes_only", False, True, True, True, True, True),
            (False, False, False, False, True),
        )
        self.assertEqual(
            mote_core.determine_stages_to_run("transcribe_only", False, True, True, True, True, True),
            (False, False, False, True, False),
        )
        self.assertEqual(
            mote_core.determine_stages_to_run("transcribe_s2", False, True, True, True, True, True),
            (False, True, False, False, False),
        )

    def test_native_app_menu_evaluate_js_functions_exist_in_html(self) -> None:
        import types

        class _FakeMenu:
            def __init__(self, title: str, items: list[object]) -> None:
                self.title = title
                self.items = items

        class _FakeAction:
            def __init__(self, title: str, func: object) -> None:
                self.title = title
                self.func = func

        class _FakeSep:
            pass

        class _FakeWindow:
            def __init__(self) -> None:
                self.calls: list[str] = []

            def evaluate_js(self, code: str) -> None:
                self.calls.append(code)

        fake_menu_mod = types.ModuleType("webview.menu")
        fake_menu_mod.Menu = _FakeMenu  # type: ignore[attr-defined]
        fake_menu_mod.MenuAction = _FakeAction  # type: ignore[attr-defined]
        fake_menu_mod.MenuSeparator = _FakeSep  # type: ignore[attr-defined]
        fake_wv = types.ModuleType("webview")
        fake_wv.menu = fake_menu_mod  # type: ignore[attr-defined]

        win = _FakeWindow()
        with mock.patch.dict(sys.modules, {"webview": fake_wv, "webview.menu": fake_menu_mod}):
            menus = mote_gui.build_native_app_menu(win, ui_lang="no")
        self.assertIsNotNone(menus)
        assert menus is not None
        for menu in menus:
            for item in menu.items:
                if hasattr(item, "func") and callable(item.func):
                    item.func()

        self.assertGreaterEqual(len(win.calls), 10)
        app_html = mote_gui._load_app_html()
        for js_snippet in win.calls:
            fn_names = re.findall(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(", js_snippet)
            self.assertGreater(len(fn_names), 0, f"Expected function call in {js_snippet}")
            for fn_name in fn_names:
                self.assertIn(
                    f"function {fn_name}(",
                    app_html,
                    f"Menu item calls '{fn_name}' via evaluate_js, which is missing from app.html",
                )

    def test_markdown_to_html_sanitizes_xss_and_javascript_links(self) -> None:
        evil_md = (
            "# Meeting Notes\n\n"
            "<script>alert('xss')</script>\n\n"
            '<img src=x onerror="alert(1)">\n\n'
            "[Bad link](javascript:alert(2)) and [Good link](https://hypertekst.net/steno/)\n\n"
            "| Owner | Task |\n| --- | --- |\n| Alice | **Review** |"
        )
        rendered = mote_core._render_markdown_to_html(evil_md)
        self.assertNotIn("<script", rendered.lower())
        self.assertNotIn("<img", rendered.lower())
        self.assertNotIn("javascript:", rendered.lower())
        self.assertIn("Bad link", rendered)
        self.assertIn('href="https://hypertekst.net/steno/"', rendered)
        self.assertIn("<strong>Review</strong>", rendered)
        self.assertIn("<table>", rendered)

        sanitized_raw = mote_core._sanitize_rendered_html(
            '<p>Safe</p><script>alert(1)</script><img src=x onerror="alert(1)">'
            '<a href="javascript:alert(2)">bad</a><a href="https://example.com">ok</a>'
        )
        self.assertNotIn("<script", sanitized_raw.lower())
        self.assertNotIn("<img", sanitized_raw.lower())
        self.assertNotIn("onerror", sanitized_raw.lower())
        self.assertNotIn("javascript:", sanitized_raw.lower())
        self.assertIn('href="https://example.com"', sanitized_raw)

    def test_fetch_context_from_url_ssrf_and_max_bytes_guards(self) -> None:
        for blocked in (
            "http://127.0.0.1:8080/secret",
            "http://169.254.169.254/latest/meta-data/",
            "http://localhost:11434/api/tags",
            "file:///etc/passwd",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {blocked}"):
                mote_core.fetch_context_from_url(blocked)

        class _BigResp:
            headers = {"Content-Type": "text/plain"}

            def read(self, n: int = -1) -> bytes:
                return b"A" * (1025 if n < 0 else n)

            def __enter__(self) -> _BigResp:
                return self

            def __exit__(self, *_a: object) -> None:
                pass

        with mock.patch.object(mote_core, "_validate_public_http_url"):
            with mock.patch("urllib.request.OpenerDirector.open", return_value=_BigResp()):
                with self.assertRaises(ValueError):
                    mote_core.fetch_context_from_url("https://example.com/huge.txt", max_bytes=1024)

    def test_uninstall_steno_app_removes_whisperx_and_steno_hf_models_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mote_core.install_steno_app(target_root=root, platform_str="linux")
            uv_wx = root / ".local" / "share" / "uv" / "tools" / "whisperx"
            uv_wx.mkdir(parents=True)
            (uv_wx / "marker").write_text("wx", encoding="utf-8")
            xdg_cache = root / ".cache" / "mote_transcribe"
            xdg_cache.mkdir(parents=True)
            (xdg_cache / "hf_token").write_text("hf_secret", encoding="utf-8")
            hf_hub = root / ".cache" / "huggingface" / "hub"
            steno_hf = hf_hub / "models--NbAiLab--nb-whisper-small"
            unrelated_hf = hf_hub / "models--someone--unrelated-model"
            steno_hf.mkdir(parents=True)
            unrelated_hf.mkdir(parents=True)

            out = mote_core.uninstall_steno_app(target_root=root, platform_str="linux")
            self.assertTrue(out["ok"])
            self.assertFalse(uv_wx.exists())
            self.assertFalse(xdg_cache.exists())
            self.assertFalse(steno_hf.exists())
            self.assertTrue(unrelated_hf.exists(), "Unrelated HuggingFace models must not be removed")

    def test_release_workflows_githooks_and_checkout_install(self) -> None:
        root_dir = Path(__file__).resolve().parent.parent
        ci_yml = root_dir / ".github" / "workflows" / "ci.yml"
        rel_yml = root_dir / ".github" / "workflows" / "release.yml"
        pre_push = root_dir / ".githooks" / "pre-push"
        gitignore = (root_dir / ".gitignore").read_text(encoding="utf-8")

        self.assertTrue(ci_yml.is_file(), "Missing .github/workflows/ci.yml")
        self.assertTrue(rel_yml.is_file(), "Missing .github/workflows/release.yml")
        rel_text = rel_yml.read_text(encoding="utf-8")
        self.assertIn('"v*"', rel_text)
        self.assertIn("dist/steno.com", rel_text)
        self.assertIn("dist/steno.py", rel_text)
        self.assertIn("dist/SHA256SUMS.txt", rel_text)
        self.assertIn("gh release delete", rel_text)
        self.assertIn("--cleanup-tag", rel_text)

        self.assertTrue(pre_push.is_file(), "Missing .githooks/pre-push")
        self.assertTrue(os.access(pre_push, os.X_OK), ".githooks/pre-push must be executable")
        for ignored_entry in ("dist/", "www/rec/steno.py", "www/rec/steno.com"):
            self.assertIn(ignored_entry, gitignore)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sim_repo = tmp_path / "repo"
            shutil.copytree(root_dir / "src" / "mote", sim_repo / "src" / "mote")
            (sim_repo / "scripts").mkdir(parents=True)
            shutil.copyfile(
                root_dir / "scripts" / "build_single_file.py",
                sim_repo / "scripts" / "build_single_file.py",
            )
            install_root = tmp_path / "home"
            with mock.patch.object(
                mote_core, "__file__", str(sim_repo / "src" / "mote" / "core.py")
            ):
                res = mote_core.install_steno_app(target_root=install_root, platform_str="linux")
            self.assertTrue(res["ok"])
            installed_py = Path(res["app_dir"]) / "steno.py"
            self.assertTrue(installed_py.is_file())
            installed_text = installed_py.read_text(encoding="utf-8")
            self.assertIn("def entrypoint(", installed_text)
            self.assertNotIn("from mote.gui import entrypoint", installed_text)


class TestContextAndTranscriptExtraction(unittest.TestCase):
    def test_extract_context_from_pptx_and_docx(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # Create synthetic .pptx with slide text and speaker notes
            pptx_path = tmp_path / "presentasjon.pptx"
            with zipfile.ZipFile(pptx_path, "w") as zf:
                zf.writestr(
                    "ppt/slides/slide1.xml",
                    '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                    "<a:p><a:r><a:t>Sikkerhetsarkitektur 2026</a:t></a:r></a:p>"
                    "<a:p><a:r><a:t>OAuth2 og Zero Trust</a:t></a:r></a:p>"
                    "</p:sld>",
                )
                zf.writestr(
                    "ppt/notesSlides/notesSlide1.xml",
                    '<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                    "<a:p><a:r><a:t>Husk å nevne fristen 15. november.</a:t></a:r></a:p>"
                    "</p:notes>",
                )

            pptx_text = mote_core.extract_context_from_file(pptx_path)
            self.assertIn("[Lysbilde 1]", pptx_text)
            self.assertIn("Sikkerhetsarkitektur 2026", pptx_text)
            self.assertIn("OAuth2 og Zero Trust", pptx_text)
            self.assertIn("Foredragsnotat: Husk å nevne fristen 15. november.", pptx_text)

            # Create synthetic .docx
            docx_path = tmp_path / "agenda.docx"
            with zipfile.ZipFile(docx_path, "w") as zf:
                zf.writestr(
                    "word/document.xml",
                    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    "<w:body><w:p><w:r><w:t>Agenda punkt 1: Budsjett</w:t></w:r></w:p></w:body>"
                    "</w:document>",
                )
            docx_text = mote_core.extract_context_from_file(docx_path)
            self.assertIn("Agenda punkt 1: Budsjett", docx_text)

    def test_html_transcript_roundtrip_and_checkpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp)
            html_path = out_dir / "mote_transkripsjon.html"
            turns: list[mote_core.TurnDict] = [
                {"speaker": "SPEAKER_00", "start": 0.0, "end": 4.2, "text": "Hei, jeg heter Kari Nordmann."},
                {"speaker": "SPEAKER_01", "start": 4.5, "end": 9.0, "text": "Hei Kari, jeg er Ola Hansen."},
            ]
            speaker_map = {
                "SPEAKER_00": "Kari Nordmann, Prosjektleder (SPEAKER_00)",
                "SPEAKER_01": "Ola Hansen, Utvikler (SPEAKER_01)",
            }

            llm_txt = mote_core.build_transcript_html_and_text(
                turns, speaker_map, html_path, "Testmøte"
            )
            self.assertTrue(html_path.is_file())
            self.assertIn("Kari Nordmann", llm_txt)

            parsed_turns, parsed_map = mote_core.load_turns_from_transcript_file(html_path)
            self.assertEqual(len(parsed_turns), 2)
            self.assertEqual(parsed_turns[0]["speaker"], "SPEAKER_00")
            self.assertEqual(parsed_turns[1]["text"], "Hei Kari, jeg er Ola Hansen.")
            self.assertEqual(parsed_map["SPEAKER_00"], speaker_map["SPEAKER_00"])

            # Verify CLI --status on transcript input
            st = mote_core.get_checkpoint_status_dict(out_dir, html_path)
            self.assertTrue(st["is_transcript_input"])
            self.assertTrue(st["s1_asr"])
            self.assertTrue(st["s2_align"])
            self.assertTrue(st["s3_diarize"])
            self.assertTrue(st["s4_names"])
            self.assertFalse(st["s5_notes"])

    def test_live_audio_monitor_wav_tailing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "growing.wav"
            # Write 2.5 seconds of -18.3 dBFS 16kHz mono PCM
            pcm_2_5s = struct.pack("<h", 4000) * (16000 * 2 + 8000)
            wav_path.write_bytes(mote_core.build_wav_bytes_from_pcm16(pcm_2_5s, 16000))

            levels: list[dict[str, object]] = []
            chunks: list[str] = []
            mon = mote_core.LiveAudioMonitor(
                wav_path=wav_path,
                chunk_seconds=2.0,
                enable_asr=False,
                on_level=lambda lvl: levels.append(lvl),
                on_chunk=lambda line, _lvl, _txt: chunks.append(line),
            )
            mon.start()
            try:
                for _ in range(15):
                    if levels and chunks:
                        break
                    time.sleep(0.15)
            finally:
                mon.stop()

            self.assertGreaterEqual(len(levels), 1)
            self.assertEqual(levels[0]["status"], "godt")
            self.assertGreaterEqual(len(chunks), 1)
            self.assertIn("00:00–00:02 | -18 dBFS (godt)", chunks[0])


class TestLanguageDetectionAndPreferences(unittest.TestCase):
    def test_audio_language_normalization_and_model_recommendations(self) -> None:
        self.assertEqual(mote_core.normalize_audio_language("nb-NO"), "no")
        self.assertTrue(mote_core.is_norwegian_language("nn"))
        self.assertEqual(mote_core.normalize_audio_language("en-US"), "en")
        self.assertEqual(mote_core.normalize_audio_language("auto"), "auto")
        self.assertEqual(mote_core.normalize_audio_language("de"), "de")

        rec_no = mote_core.recommend_models_for_language("no", profile="standard", ram_gb=16.0)
        self.assertEqual(rec_no["default_whisper"], "NbAiLab/nb-whisper-medium")
        self.assertTrue(any("nb-whisper" in m for m in rec_no["whisper_choices"]))

        rec_en = mote_core.recommend_models_for_language("en", profile="recommended", ram_gb=16.0)
        self.assertEqual(rec_en["default_whisper"], "large-v3-turbo")
        self.assertNotIn("NbAiLab/nb-whisper-medium", rec_en["whisper_choices"])

        rec_de = mote_core.recommend_models_for_language("de", profile="light", ram_gb=8.0)
        self.assertEqual(rec_de["default_whisper"], "small")

        # Verify evaluate_model_resource_fit warns if nb-whisper is paired with English audio
        hw = {
            "ram_gb": 16.0,
            "disk_free_gb": 50.0,
            "gpu_type": "mps",
            "gpu_label": "Apple Silicon (MPS)",
            "recommended_whisper": "large-v3-turbo",
            "recommended_ollama": "gemma4:e4b",
        }
        fit_mismatch = mote_core.evaluate_model_resource_fit(
            "NbAiLab/nb-whisper-medium", "gemma4:e4b", hw, language="en"
        )
        self.assertEqual(fit_mismatch["status"], "warning")
        self.assertEqual(fit_mismatch["recommended_whisper"], "large-v3-turbo")

    def test_user_preferences_decouple_ui_locale_and_audio_language(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prefs_file = Path(tmp) / "user_prefs.json"
            saved = mote_core.save_user_preferences(
                {
                    "ui_lang": "no",
                    "audio_language": "en",
                    "language_models": {
                        "en": {"whisper_model": "large-v3-turbo", "ollama_model": "gemma4:e4b"},
                        "no": {"whisper_model": "NbAiLab/nb-whisper-large", "ollama_model": "gemma4:e4b"},
                    },
                },
                prefs_path=prefs_file,
            )
            self.assertEqual(saved["ui_lang"], "no")
            self.assertEqual(saved["audio_language"], "en")
            loaded = mote_core.load_user_preferences(prefs_path=prefs_file)
            self.assertEqual(loaded["ui_lang"], "no")
            self.assertEqual(loaded["audio_language"], "en")
            self.assertEqual(
                loaded["language_models"]["en"]["whisper_model"],
                "large-v3-turbo",
            )
            self.assertEqual(
                loaded["language_models"]["no"]["whisper_model"],
                "NbAiLab/nb-whisper-large",
            )

    def test_detect_text_language_and_gui_confirmation_elements(self) -> None:
        det_no = mote_core.detect_text_language(
            "Velkommen til styremøtet. Jeg heter Kari Nordmann og vi skal gjennomgå budsjettet for i år."
        )
        self.assertEqual(det_no["detected_language"], "no")
        self.assertGreater(det_no["confidence"], 0.7)

        det_en = mote_core.detect_text_language(
            "Welcome to the board meeting. My name is John Smith and we will review the budget with the team today."
        )
        self.assertEqual(det_en["detected_language"], "en")
        self.assertGreater(det_en["confidence"], 0.7)

        html = mote_gui._load_app_html()
        self.assertIn('id="audio_lang_select"', html)
        self.assertIn('id="detect_lang_btn"', html)
        self.assertIn('id="lang_confirm_banner"', html)
        self.assertIn("function setAudioLanguage(", html)
        self.assertIn("function onLanguageDetected(", html)
        self.assertIn("function confirmDetectedLanguageChange(", html)


class TestModularArchitectureAndUtilitarianUX(unittest.TestCase):
    def test_modular_code_layout_and_runners_compile(self) -> None:
        root_dir = Path(__file__).resolve().parent.parent
        src_mote = root_dir / "src" / "mote"
        core_lines = (src_mote / "core.py").read_text(encoding="utf-8").splitlines()
        gui_lines = (src_mote / "gui.py").read_text(encoding="utf-8").splitlines()
        self.assertLess(len(core_lines), 800, f"core.py should stay compact (<800L), got {len(core_lines)}")
        self.assertLess(len(gui_lines), 1500, f"gui.py should stay compact (<1500L), got {len(gui_lines)}")

        runners_dir = src_mote / "runners"
        for runner_name in (
            "macos_coreaudio_record.py",
            "whisperx_stage_runner.py",
            "live_chunk_worker.py",
        ):
            runner_path = runners_dir / runner_name
            self.assertTrue(runner_path.is_file(), f"Missing runner script {runner_path}")
            compile(runner_path.read_text(encoding="utf-8"), runner_name, "exec")

        tpl_dir = src_mote / "templates"
        self.assertTrue((tpl_dir / "app.css").is_file(), "app.css missing")
        self.assertTrue((tpl_dir / "app.js").is_file(), "app.js missing")
        assembled = mote_gui._load_app_html()
        self.assertNotIn("/* __STENO_APP_CSS__ */", assembled)
        self.assertNotIn("/* __STENO_APP_JS__ */", assembled)

    def test_waveform_downsampling_and_live_monitor_emission(self) -> None:
        self.assertEqual(mote_core.downsample_pcm16_waveform(b"", bins=8), [0.0] * 8)
        self.assertEqual(mote_core.downsample_pcm16_waveform(b"\x01", bins=4), [0.0] * 4)
        pcm = struct.pack("<hhhh", 16384, -16384, 8192, -32768)
        down = mote_core.downsample_pcm16_waveform(pcm, bins=4)
        self.assertEqual(len(down), 4)
        self.assertAlmostEqual(down[0], 16384 / 32768.0, places=3)
        self.assertAlmostEqual(down[1], -16384 / 32768.0, places=3)
        self.assertAlmostEqual(down[3], -1.0, places=3)

        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "wave.wav"
            samples = struct.pack("<" + "h" * 1600, *([4000, -4000] * 800))
            wav_path.write_bytes(mote_core.build_wav_bytes_from_pcm16(samples, 16000))
            captured: list[list[float]] = []
            mon = mote_core.LiveAudioMonitor(
                wav_path=wav_path,
                chunk_seconds=5.0,
                enable_asr=False,
                on_waveform=lambda pts, _lvl: captured.append(pts),
                poll_interval=0.05,
            )
            mon.start()
            try:
                for _ in range(20):
                    if captured:
                        break
                    time.sleep(0.05)
            finally:
                mon.stop()
            self.assertGreaterEqual(len(captured), 1)
            self.assertEqual(len(captured[0]), 72)

    def test_root_steno_bootstrap_parity(self) -> None:
        root_py = (Path(__file__).resolve().parent.parent / "steno.py").read_text(encoding="utf-8")
        self.assertIn("--install", root_py)
        self.assertIn("--uninstall", root_py)
        self.assertIn("STENO_TERMUX", root_py)
        self.assertIn("static-ffmpeg>=2.7; sys_platform == 'darwin'", root_py)
        self.assertIn("platform_machine == 'AMD64'", root_py)

    def test_browser_bridge_zero_eval_and_ui_events(self) -> None:
        from mote import gui_bridge

        self.assertNotIn("eval(", gui_bridge._BROWSER_BRIDGE_SCRIPT)
        assembled = mote_gui._load_app_html()
        self.assertNotIn("eval(", assembled)

        api = mote_gui.MoteApi()
        srv, bridge, _url = gui_bridge.create_browser_gui_server(api, assembled, port=0)
        if srv is not None:
            srv.server_close()
        bridge.emit_event("waveform", {"samples": [0.1, -0.2], "level": {"rms_dbfs": -20.0}})
        status, _ctype, body = bridge.handle_http_request(
            "GET",
            "/api/_events",
            {"X-Steno-Token": bridge.auth_token},
        )
        self.assertEqual(status, 200)
        payload = json.loads(body.decode("utf-8"))
        self.assertIn("ui_events", payload)
        self.assertEqual(payload["ui_events"][0]["type"], "waveform")
        self.assertEqual(payload["ui_events"][0]["payload"]["samples"], [0.1, -0.2])

    def test_utilitarian_tabs_oscilloscope_palettes_dialog_and_i18n(self) -> None:
        root_dir = Path(__file__).resolve().parent.parent
        css_text = (root_dir / "src" / "mote" / "templates" / "app.css").read_text(encoding="utf-8")
        js_text = (root_dir / "src" / "mote" / "templates" / "app.js").read_text(encoding="utf-8")
        html_text = mote_gui._load_app_html()

        self.assertIn("#efe7d5", css_text)
        self.assertIn("#08120c", css_text)
        self.assertIn("#6ee7b7", js_text)
        self.assertIn('id="uninstall_modal"', html_text)
        self.assertIn("<dialog id=\"uninstall_modal\"", html_text)
        dlg_tag = re.search(r'<dialog[^>]*id="uninstall_modal"[^>]*>', html_text)
        self.assertIsNotNone(dlg_tag)
        assert dlg_tag is not None
        self.assertNotIn('role="dialog"', dlg_tag.group(0))
        self.assertNotIn("aria-modal", dlg_tag.group(0))
        self.assertIn('hidden="until-found"', html_text)

        no_block = js_text.split("no: {", 1)[1].split("  en: {", 1)[0]
        en_block = js_text.split("  en: {", 1)[1].split("function t(key)", 1)[0]
        i18n_keys = set(re.findall(r'data-i18n(?:-placeholder)?="([^"]+)"', html_text))
        self.assertGreater(len(i18n_keys), 20)
        for key in i18n_keys:
            self.assertIn(f"{key}:", no_block, f"Missing Norwegian translation key: {key}")
            self.assertIn(f"{key}:", en_block, f"Missing English translation key: {key}")


class TestAARv030SecurityAndReliabilityFixes(unittest.TestCase):
    def test_transcript_speaker_filter_no_onclick_xss(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            html_path = Path(td) / "out.html"
            payload_spk = "O'Brien');alert(1);//"
            turns = [{"speaker": payload_spk, "start": 0.0, "end": 1.5, "text": "Hei"}]
            mote_core.build_transcript_html_and_text(
                turns=turns,
                speaker_map={payload_spk: payload_spk},
                html_path=html_path,
                title="Test",
            )
            rendered = html_path.read_text(encoding="utf-8")
            self.assertIn('onclick="filterBySpeaker(this.dataset.spk)"', rendered)
            self.assertNotIn("filterBySpeaker('O", rendered)
            self.assertNotIn("filterBySpeaker(&#x27;", rendered)

    def test_ssrf_cgnat_and_media_url_blocked(self) -> None:
        self.assertTrue(mote_core._is_disallowed_ip("100.64.0.1"))
        self.assertTrue(mote_core._is_disallowed_ip("127.0.0.1"))
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                mote_core.download_media_url_audio("http://127.0.0.1:11434/api/tags", Path(td))

    def test_heavy_profile_recommendation_reachable(self) -> None:
        rec_no = mote_core.recommend_models_for_language("no", ram_gb=16.0, profile="heavy")
        self.assertEqual(rec_no["profile"], "heavy")
        self.assertEqual(rec_no["whisper_model"], "NbAiLab/nb-whisper-large")
        rec_en = mote_core.recommend_models_for_language("en", ram_gb=16.0, profile="heavy")
        self.assertEqual(rec_en["profile"], "heavy")
        self.assertEqual(rec_en["whisper_model"], "large-v3")

    def test_list_resumable_sessions_checkpoint_fallback_preserves_stem(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            ckpt_dir = out_dir / ".mote_checkpoints" / "styremote_2026"
            ckpt_dir.mkdir(parents=True)
            (ckpt_dir / "1_asr.json").write_text('{"segments": []}', encoding="utf-8")
            sessions = mote_core.list_resumable_sessions(out_dir=out_dir, base_dir=out_dir)
            self.assertEqual(len(sessions), 1)
            self.assertEqual(sessions[0]["stem"], "styremote_2026")
            self.assertTrue(sessions[0]["checkpoints"]["s1_asr"])
            self.assertGreaterEqual(sessions[0]["completed_count"], 1)

    def test_mote_api_concurrency_guards_and_context_url_error_handling(self) -> None:
        api = mote_gui.MoteApi()
        api._job_running = True
        res_job = api.start_job({"audio_path": "/tmp/nonexistent.wav"})
        self.assertFalse(res_job["ok"])
        api._job_running = False

        api._mic_test_running = True
        res_mic = api.test_microphone("default")
        self.assertFalse(res_mic["ok"])
        api._mic_test_running = False

        res_url = api.fetch_context_url("http://127.0.0.1/private")
        self.assertFalse(res_url["ok"])
        self.assertIn("error", res_url)

    def test_bundled_loader_gates_cwd_sibling_override_and_has_static_ffmpeg(self) -> None:
        root_dir = Path(__file__).resolve().parent.parent
        dist_py = (root_dir / "dist" / "steno.py").read_text(encoding="utf-8")
        self.assertIn("STENO_DEV_TEMPLATES", dist_py)
        self.assertIn("import static_ffmpeg", dist_py)

    def test_has_native_webview_backend_disables_native_gui_on_ssh_and_headless_windows(self) -> None:
        fake_webview = mock.MagicMock()
        with mock.patch.dict(sys.modules, {"webview": fake_webview}):
            # Windows SSH or non-interactive WindowStation (e.g. OpenSSH / Session 0) must fall back to browser UI
            self.assertFalse(
                mote_gui.has_native_webview_backend(
                    platform_str="win32",
                    env={"SSH_CONNECTION": "10.0.0.2 54321 10.0.0.1 22"},
                    interactive_desktop=True,
                )
            )
            self.assertFalse(
                mote_gui.has_native_webview_backend(
                    platform_str="win32",
                    env={},
                    interactive_desktop=False,
                )
            )
            self.assertTrue(
                mote_gui.has_native_webview_backend(
                    platform_str="win32",
                    env={},
                    interactive_desktop=True,
                )
            )
            # macOS SSH must also fall back to browser UI
            self.assertFalse(
                mote_gui.has_native_webview_backend(
                    platform_str="darwin",
                    env={"SSH_CLIENT": "10.0.0.2 54321 22"},
                )
            )
            self.assertTrue(
                mote_gui.has_native_webview_backend(
                    platform_str="darwin",
                    env={},
                )
            )
            # Explicit linux platform_str must not be overridden by Windows host os.name
            self.assertFalse(
                mote_gui.has_native_webview_backend(
                    platform_str="linux",
                    find_spec_fn=lambda _name: None,
                    env={},
                )
            )


class TestSyntheticE2E(unittest.TestCase):
    @unittest.skipUnless(
        os.environ.get("RUN_E2E") == "1",
        "Sett RUN_E2E=1 for å kjøre full WhisperX + Ollama ende-til-ende-test på syntetisk møte.",
    )
    def test_synthetic_4_speaker_meeting_e2e(self) -> None:
        base_dir = Path(__file__).resolve().parent.parent
        m_dir = base_dir / "synthetic_test" / "meetings" / "mote_1_sikkerhet"
        opus_path = m_dir / "mote_1_sikkerhet.opus"
        agenda_path = m_dir / "fasit_agenda.md"
        self.assertTrue(opus_path.is_file(), f"Mangler {opus_path}")

        res = mote_core.run_pipeline(
            input_path=opus_path,
            out_dir=opus_path.parent,
            min_speakers=4,
            max_speakers=4,
            speaker_names_hint=(
                "Kari Nordmann (Prosjektleder), Ola Hansen (Systemutvikler), "
                "Ingrid Berg (Sikkerhetsarkitekt), Per Johansen (Økonomiansvarlig)"
            ),
            meeting_title="Statusmøte Sikkerhetsplattform 2026",
            context_files=[agenda_path],
            note_mode="mote",
            task_mode="auto_resume",
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["html_path"].is_file())
        self.assertTrue(res["notes_path"].is_file())
        self.assertTrue(res["notes_html_path"].is_file())


if __name__ == "__main__":
    unittest.main()
