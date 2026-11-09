"""脱敏工具：清除仓库中的本机路径、密钥等可识别信息。

用法：
    python tools/scrub_secrets.py --check      # 只报告，不修改
    python tools/scrub_secrets.py --apply      # 执行通用替换

本文件只包含**通用**规则，不含任何具体项目的域名或人名——
具体目标用本地文件 `tools/scrub.local.json` 补充（已被 .gitignore 排除）：

    {"rules": [["真实域名", "占位符"], ["真实IP", "198.51.100.10"]]}
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL_RULES = ROOT / "tools" / "scrub.local.json"

SKIP_SUFFIX = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".webp",
    ".zip", ".exe", ".bin", ".dll", ".pyc", ".woff", ".woff2",
}

# 通用规则：(正则, 替换)。顺序敏感，长的先替。
GENERIC_RULES: list[tuple[str, str]] = [
    # Windows 用户目录 -> 环境变量（正斜杠与反斜杠两种写法）
    (r"[A-Za-z]:\\Users\\[^\\\s`'\"]+", "%USERPROFILE%"),
    (r"[A-Za-z]:/Users/[^/\s`'\"]+", "%USERPROFILE%"),
    (r"/home/[a-z_][a-z0-9_-]*", "~"),
    # 本机开发目录结构（会暴露盘的布局和私有项目名）
    (r"[A-Za-z]:\\Projects\\[^\s`'\"|]+", "<workspace>"),
    (r"[A-Za-z]:/Projects/[^\s`'\"|]+", "<workspace>"),
]

# 检查探针：只描述"长什么样"，不写具体值
PROBES: list[tuple[str, str]] = [
    (r"[A-Za-z]:\\Users\\[^\\\s`'\"]+", "Windows 用户目录"),
    (r"[A-Za-z]:/Users/[^/\s`'\"]+", "Windows 用户目录(posix)"),
    (r"[A-Za-z]:\\(?:Projects|Work|Code|Dev|src)\\", "本机开发目录"),
    (r"ghp_[A-Za-z0-9]{20,}", "GitHub PAT"),
    (r"github_pat_[A-Za-z0-9_]{20,}", "GitHub fine-grained PAT"),
    (r"\bgh[ousr]_[A-Za-z0-9]{20,}", "GitHub 其它 token"),
    (r"\bsk-[A-Za-z0-9_-]{20,}\b", "OpenAI/Anthropic 风格 key"),
    (r"\bAKIA[0-9A-Z]{16}\b", "AWS Access Key"),
    (r"\bAIza[0-9A-Za-z_\-]{30,}\b", "Google API Key"),
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----", "私钥"),
    (r"\bxox[baprs]-[A-Za-z0-9-]{10,}", "Slack token"),
    (r"\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.", "JWT"),
]


def load_local_rules() -> list[tuple[str, str]]:
    if not LOCAL_RULES.is_file():
        return []
    try:
        obj = json.loads(LOCAL_RULES.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"[!] 读取 {LOCAL_RULES.name} 失败：{e}")
        return []
    out = []
    for item in obj.get("rules", []):
        if isinstance(item, list) and len(item) == 2:
            out.append((re.escape(item[0]), item[1]))
    return out


def iter_text_files():
    for p in ROOT.rglob("*"):
        if not p.is_file() or ".git" in p.parts:
            continue
        if p.suffix.lower() in SKIP_SUFFIX:
            continue
        # 本工具自身与本地规则文件不参与扫描/替换
        if p in (Path(__file__).resolve(), LOCAL_RULES):
            continue
        try:
            yield p, p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue


def scan() -> list[tuple[str, int, str, str]]:
    hits = []
    compiled = [(re.compile(rx), name) for rx, name in PROBES]
    for rx, rep in load_local_rules():
        compiled.append((re.compile(rx), "项目特定占位符未替换"))
    for path, text in iter_text_files():
        for lineno, line in enumerate(text.splitlines(), 1):
            for rx, name in compiled:
                for m in rx.finditer(line):
                    hits.append((str(path.relative_to(ROOT)), lineno, name,
                                 m.group(0)[:60]))
    return hits


def scrub() -> list[str]:
    changed = []
    compiled = [(re.compile(rx), rep) for rx, rep in GENERIC_RULES]
    compiled += [(re.compile(rx), rep) for rx, rep in load_local_rules()]
    for path, text in iter_text_files():
        original = text
        for rx, rep in compiled:
            text = rx.sub(rep, text)
        if text != original:
            path.write_text(text, encoding="utf-8", newline="")
            changed.append(str(path.relative_to(ROOT)))
    return changed


def main() -> int:
    ap = argparse.ArgumentParser(description="仓库脱敏（通用规则 + 本地规则）")
    ap.add_argument("--apply", action="store_true", help="执行替换")
    ap.add_argument("--check", action="store_true", help="只检查")
    args = ap.parse_args()

    if args.apply:
        changed = scrub()
        print(f"已修改 {len(changed)} 个文件：")
        for name in changed:
            print("  ", name)
        print()

    hits = scan()
    if not hits:
        print("[OK] 未发现可识别信息或密钥特征")
        return 0

    print(f"[!] 命中 {len(hits)} 处：")
    cur = None
    for f, ln, kind, frag in hits:
        if f != cur:
            print(f"\n  {f}")
            cur = f
        print(f"    L{ln:<5} {kind:26} {frag}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
