import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent
src = json.loads((ROOT / "data" / "loc_source.json").read_text(encoding="utf-8"))
entries = src["entries"] if isinstance(src, dict) else src

print(f"Total entries: {len(entries)}")

# 输出所有疑似术语/短名称（<=26 字符且无换行）方便审定术语表
short_terms = [e for e in entries if len(e["en"]) <= 26 and "\n" not in e["en"]]
print(f"Short terms (<=26 chars): {len(short_terms)}")
for e in short_terms:
    mk = e.get("matched_key") or "-"
    if any(w in e["en"].lower() for w in [
        "petrif", "temper", "bone", "fury", "weak", "thorn", "corrupt", "vulnerab",
        "regen", "draw", "crit", "wrath", "clumsi", "maw", "wound", "hive", "bee",
        "block", "armor", "shield", "evasion", "fortitude", "confusion", "domino",
        "tile", "head", "curse", "gold", "attack", "defense", "skill", "power",
        "slot", "bonus", "stage", "act", "shop", "craft", "deck", "hand", "discard",
    ]):
        print(f"  [{e['index']:3d}] {mk:<32} | {e['en']}  ||  {e['ru']}")

# 切分为 6 个批次，每批约 149 条
batch_dir = ROOT / "tmp" / "batches"
batch_dir.mkdir(parents=True, exist_ok=True)
num_batches = 6
chunk_size = (len(entries) + num_batches - 1) // num_batches
for b in range(num_batches):
    part = entries[b * chunk_size : (b + 1) * chunk_size]
    out_p = batch_dir / f"batch_{b}.json"
    out_p.write_text(json.dumps(part, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {out_p.relative_to(ROOT)}: {len(part)} entries (index {part[0]['index']}..{part[-1]['index']})")
