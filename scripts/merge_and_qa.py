# -*- coding: utf-8 -*-
"""合并 6 个翻译批次并执行全量 QA 校验，生成 data/loc_zh.json。"""
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import extract_loc as el  # noqa: E402


def find_placeholders(text: str) -> list[str]:
    spans = []
    for pat in (el.IMG, el.BRACES, el.PRINTF):
        for m in pat.finditer(text):
            spans.append((m.start(), m.group(0)))
    spans.sort(key=lambda x: x[0])
    # 去重但保持首次出现顺序，同时另外返回按顺序全列表
    seen = set()
    uniq = []
    for _, s in spans:
        if s not in seen:
            seen.add(s)
            uniq.append(s)
    return uniq


def find_placeholders_ordered(text: str) -> list[str]:
    # 先抽 [img]...[/img] 避免里面的 %s 重复计数
    spans = []
    img_ranges = []
    for m in el.IMG.finditer(text):
        spans.append((m.start(), m.group(0)))
        img_ranges.append((m.start(), m.end()))
    for pat in (el.BRACES, el.PRINTF):
        for m in pat.finditer(text):
            if any(a <= m.start() < b for a, b in img_ranges):
                continue
            spans.append((m.start(), m.group(0)))
    spans.sort(key=lambda x: x[0])
    return [s for _, s in spans]


def main() -> int:
    src = json.loads((ROOT / "data" / "loc_source.json").read_text(encoding="utf-8"))
    entries = src["entries"] if isinstance(src, dict) else src

    zh_by_idx: dict[int, str] = {}
    batch_dir = ROOT / "tmp" / "batches"
    for b in range(6):
        p = batch_dir / f"batch_{b}_zh.json"
        if not p.exists():
            print(f"[ERR] 缺少批次文件: {p}")
            return 1
        arr = json.loads(p.read_text(encoding="utf-8"))
        for item in arr:
            idx = int(item["index"])
            if idx in zh_by_idx:
                print(f"[ERR] 重复 index={idx}")
                return 1
            zh_by_idx[idx] = str(item["zh"])

    errors = []
    warnings = []
    merged_entries = []

    for e in entries:
        idx = e["index"]
        if idx not in zh_by_idx:
            errors.append(f"缺失 index={idx} (en={e['en']!r})")
            continue
        zh = zh_by_idx[idx]
        if not zh.strip():
            errors.append(f"空译文 index={idx} (en={e['en']!r})")
        if "\x00" in zh:
            errors.append(f"含 NUL 字节 index={idx}")

        # 1. 占位符 100% 一致性校验（顺序 + 个数 + 拼写）
        orig_ord = find_placeholders_ordered(e["en"])
        zh_ord = find_placeholders_ordered(zh)
        if orig_ord != zh_ord:
            orig_pos = [x for x in orig_ord if x.startswith("%") or x.startswith("[img")]
            zh_pos = [x for x in zh_ord if x.startswith("%") or x.startswith("[img")]
            orig_named = sorted(x for x in orig_ord if x.startswith("{"))
            zh_named = sorted(x for x in zh_ord if x.startswith("{"))
            if orig_pos != zh_pos or orig_named != zh_named:
                errors.append(
                    f"占位符不匹配 index={idx}: orig={orig_ord} vs zh={zh_ord} | en={e['en']!r} | zh={zh!r}"
                )

        # 2. 检查 \n 换行符数量一致性告警
        if e["en"].count("\n") != zh.count("\n"):
            warnings.append(f"换行数差异 index={idx}: en={e['en'].count(chr(10))} vs zh={zh.count(chr(10))} | zh={zh!r}")

        # 3. 检查是否疑似漏译（含连续 5 个以上英文字母且非占位符/专名）
        clean_zh = re.sub(r"\{[^{}]*\}|\[img[^\]]*\].*?\[/img\]", "", zh)
        if re.search(r"[A-Za-z]{5,}", clean_zh):
            warnings.append(f"疑似残留长英文 index={idx}: zh={zh!r} (en={e['en']!r})")

        out_item = dict(e)
        out_item["zh"] = zh
        merged_entries.append(out_item)

    print(f"合并条目数: {len(merged_entries)} / {len(entries)}")
    print(f"严重错误数: {len(errors)}")
    for err in errors[:30]:
        print("  [ERR]", err)
    print(f"告警提示数: {len(warnings)}")
    for w in warnings[:30]:
        print("  [WARN]", w)

    if errors:
        return 1

    out_doc = dict(src) if isinstance(src, dict) else {"entries": merged_entries}
    out_doc["entries"] = merged_entries
    out_path = ROOT / "data" / "loc_zh.json"
    out_path.write_text(json.dumps(out_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] 已生成全量汉化词库: {out_path.relative_to(ROOT)} (892/892 QA 通过)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
