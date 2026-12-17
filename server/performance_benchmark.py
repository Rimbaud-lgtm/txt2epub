"""Generate local TXT workloads and record performance/memory baselines.

Run from the server directory:
    python performance_benchmark.py --output performance/baseline.json
"""
import argparse
import ctypes
from ctypes import wintypes
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time


SERVER_ROOT = Path(__file__).resolve().parent
PROFILES = (
    ("small_64KiB", 64 * 1024, 10),
    ("about_10MiB_700_chapters", 10 * 1024 * 1024, 700),
    ("near_30MiB_2000_chapters", 29 * 1024 * 1024, 2000),
)
import random

SUBJECTS = (
    "旅人", "守城的将军", "年轻的药师", "远行的商人", "山村里的少年",
    "旧书店老板", "巡夜的侍卫", "刚入门的弟子", "渡口的船夫", "归来的猎人",
)
ACTIONS = (
    "推开了", "仔细打量", "悄悄走近", "重新翻看", "沿着小路追寻",
    "停下脚步望向", "把消息交给", "在雨中寻找", "想起了", "穿过",
)
OBJECTS = (
    "城门边的旧告示", "山谷深处的灯火", "石桥下缓缓流过的河水",
    "旅店里那封没有署名的信", "远处被云雾遮住的山峰", "院墙后的竹林",
    "一张边角已经磨损的地图", "落在门前的几片梧桐叶", "尚未熄灭的烛台",
    "通往北方的最后一段山路",
)
SCENES = (
    "夜色渐深，街巷里只剩下风声", "雨停以后，远山露出了清晰的轮廓",
    "屋檐下的灯光映在青石板上", "远处传来几声悠长的钟响",
    "他没有回答，只把那件旧事记在心里", "天边的云层慢慢散开",
    "街口的人群已经各自回家", "院中落叶被晚风卷到了墙角",
)


def make_paragraph(rng, byte_count):
    output = bytearray()
    while True:
        sentence = (
            rng.choice(SUBJECTS)
            + rng.choice(ACTIONS)
            + rng.choice(OBJECTS)
            + "，"
            + rng.choice(SCENES)
            + "。"
        ).encode("utf-8")
        if len(output) + len(sentence) > byte_count:
            break
        output.extend(sentence)
    remaining = byte_count - len(output)
    if remaining:
        output.extend(b"x" * remaining)
    return output


def generate_txt(path, target_bytes, chapter_count):
    headings = [
        "第{}章 性能样本".format(index).encode("utf-8")
        for index in range(1, chapter_count + 1)
    ]
    paragraph_count = max(chapter_count, target_bytes // 256)
    fixed_bytes = sum(len(heading) + 1 for heading in headings) + paragraph_count
    body_bytes = target_bytes - fixed_bytes
    if body_bytes < paragraph_count * 64:
        raise ValueError("target input size is too small for the paragraph profile")

    paragraphs_per_chapter, extra_paragraphs = divmod(
        paragraph_count, chapter_count
    )
    bytes_per_paragraph, extra_bytes = divmod(body_bytes, paragraph_count)
    paragraph_index = 0

    with Path(path).open("wb") as output:
        for chapter_index, heading in enumerate(headings):
            output.write(heading)
            output.write(b"\n")
            count = paragraphs_per_chapter + (
                1 if chapter_index < extra_paragraphs else 0
            )
            rng = random.Random(20260928 + chapter_index)
            for _ in range(count):
                line_bytes = bytes_per_paragraph + (
                    1 if paragraph_index < extra_bytes else 0
                )
                output.write(make_paragraph(rng, line_bytes))
                output.write(b"\n")
                paragraph_index += 1

    actual = Path(path).stat().st_size
    if actual != target_bytes:
        raise RuntimeError(
            "generated {} bytes, expected {}".format(actual, target_bytes)
        )
    return actual

def peak_process_memory_bytes():
    if os.name == "nt":
        class ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.GetCurrentProcess.argtypes = []
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        get_memory_info = psapi.GetProcessMemoryInfo
        get_memory_info.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(ProcessMemoryCounters),
            wintypes.DWORD,
        ]
        get_memory_info.restype = wintypes.BOOL
        succeeded = get_memory_info(
            kernel32.GetCurrentProcess(),
            ctypes.byref(counters),
            counters.cb,
        )
        if not succeeded:
            raise ctypes.WinError(ctypes.get_last_error())
        return int(counters.PeakWorkingSetSize)

    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if sys.platform == "darwin":
        return int(peak)
    return int(peak * 1024)


def run_worker(source, output):
    from app.config import Settings
    from app.core_runtime import prepare_core_import_path, require_installed_chardet

    settings = Settings.from_env()
    project_root = prepare_core_import_path()
    chardet = require_installed_chardet(project_root)
    from core import ConvertOptions, analyze_txt, convert_txt_to_epub, validate_epub

    source_size = Path(source).stat().st_size
    if source_size > settings.max_txt_bytes:
        raise RuntimeError("benchmark input exceeds configured TXT limit")

    started = time.perf_counter()
    analyzed = analyze_txt(source, max_preview_chapters=100)
    analyze_seconds = time.perf_counter() - started
    chapter_count = analyzed.chapter_count
    del analyzed

    convert_started = time.perf_counter()
    preflight_started = time.perf_counter()
    preflight = analyze_txt(source, max_preview_chapters=0)
    preflight_seconds = time.perf_counter() - preflight_started
    if preflight.chapter_count > settings.max_chapters:
        raise RuntimeError("benchmark input exceeds configured chapter limit")
    del preflight

    core_started = time.perf_counter()
    converted = convert_txt_to_epub(
        txt_path=source,
        output_path=output,
        options=ConvertOptions(),
    )
    core_convert_seconds = time.perf_counter() - core_started
    if converted.chapter_count != chapter_count:
        raise RuntimeError("analysis and conversion chapter counts differ")

    validation_started = time.perf_counter()
    validate_epub(converted.output_path)
    validation_seconds = time.perf_counter() - validation_started
    convert_seconds = time.perf_counter() - convert_started

    peak_bytes = peak_process_memory_bytes()
    record = {
        "input_file_bytes": source_size,
        "chapter_count": chapter_count,
        "analyze_seconds": round(analyze_seconds, 3),
        "convert_seconds": round(convert_seconds, 3),
        "convert_preflight_seconds": round(preflight_seconds, 3),
        "core_convert_seconds": round(core_convert_seconds, 3),
        "service_validate_seconds": round(validation_seconds, 3),
        "epub_bytes": Path(converted.output_path).stat().st_size,
        "process_peak_memory_bytes": peak_bytes,
        "process_peak_memory_mib": round(peak_bytes / (1024 * 1024), 2),
        "python_version": platform.python_version(),
        "chardet_version": chardet.__version__,
    }
    print(json.dumps(record, ensure_ascii=False))
    return 0

def run_benchmarks(output_path):
    from app.config import Settings

    settings = Settings.from_env()
    if sys.version_info[:2] != (3, 11):
        raise SystemExit(
            "Run with Python 3.11; current interpreter is {}".format(
                platform.python_version()
            )
        )

    cases = []
    with tempfile.TemporaryDirectory(prefix="txt2epub-bench-") as temp:
        temp_dir = Path(temp)
        for name, target_bytes, chapter_count in PROFILES:
            source = temp_dir / (name + ".txt")
            epub = temp_dir / (name + ".epub")
            generated_size = generate_txt(source, target_bytes, chapter_count)
            completed = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "--worker",
                    str(source),
                    str(epub),
                ],
                cwd=str(SERVER_ROOT),
                capture_output=True,
                text=True,
                check=False,
                timeout=1800,
            )
            if completed.returncode != 0:
                raise RuntimeError(
                    "{} benchmark failed (exit {}): {}".format(
                        name, completed.returncode, completed.stderr[-4000:]
                    )
                )
            record = json.loads(completed.stdout.strip().splitlines()[-1])
            record["case"] = name
            record["input_file_bytes"] = generated_size
            cases.append(record)

    result = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "measurement_scope": (
            "Standalone analyze_txt plus convert endpoint computation (chapter preflight, core.convert_txt_to_epub, and explicit validate_epub); "
            "multipart transfer and HTTP round-trip are excluded."
        ),
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "limits": {
            "txt_bytes": settings.max_txt_bytes,
            "cover_bytes": settings.max_cover_bytes,
            "chapters": settings.max_chapters,
            "epub_bytes": settings.max_epub_bytes,
        },
        "cases": cases,
    }
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print("| Case | File | Chapters | Analyze | Convert | EPUB | Peak RSS |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    for case in cases:
        print(
            "| {case} | {input_file_bytes} B | {chapter_count} | "
            "{analyze_seconds}s | {convert_seconds}s | {epub_bytes} B | "
            "{process_peak_memory_mib} MiB |".format(**case)
        )
    print("Wrote {}".format(output.resolve()))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="performance/baseline.json")
    parser.add_argument("--worker", nargs=2, metavar=("TXT_PATH", "EPUB_PATH"))
    args = parser.parse_args()
    if args.worker:
        return run_worker(*args.worker)
    run_benchmarks(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())