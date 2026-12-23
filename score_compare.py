#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对比记录表汇总脚本（纯标准库）

读 `对比记录表.csv`，输出：校验 → 四维均分 → 饱和检查 → 分歧最大的题 →（两家时）配对差区间。
结果写到 `对比结果.md`，同时打印到终端。

用法:
    python score_compare.py              # 完整校验 + 出表
    python score_compare.py --strict     # 有任何校验问题即退出码 1（给自动化用）
    python score_compare.py --in x.csv --out y.md

设计说明（为什么这么写）:
1. 模型与题号从表里自动识别，不写死在脚本里——换数据不用改代码。
2. null 不按 0 分算，也不按 3 分补：不适用就退出统计、单独计数。
3. 饱和检查是主检查：5 分占比过高时，任何"模型差异"结论都不成立。
4. 两家时补一个配对 bootstrap：差异是否超出抽样噪声。三家以上不比，避免多重比较。
"""

import argparse
import csv
import os
import random
import statistics
import sys
from collections import OrderedDict

DIMS = ["准确度", "格式合规", "指令遵循", "表达"]
NULL_TOKENS = {"", "null", "none", "na", "n/a", "-", "—"}
BASE = os.path.dirname(os.path.abspath(__file__))


def parse_score(raw):
    """返回 (值, 是否为 null, 是否非法)。合法值只有 1-5 的整数。"""
    s = (raw or "").strip()
    if s.lower() in NULL_TOKENS:
        return None, True, False
    try:
        v = float(s)
    except ValueError:
        return None, False, True
    if v != int(v) or not (1 <= v <= 5):
        return None, False, True
    return int(v), False, False


def load_scores(path):
    rows, errors, blanks = [], [], []
    with open(path, encoding="utf-8-sig", newline="") as f:
        rd = csv.DictReader(f)
        need = {"task_id", "model"} | set(DIMS)
        if not need.issubset(rd.fieldnames or []):
            sys.exit("表头不对，应为: task_id,model,%s,备注" % ",".join(DIMS))
        for i, r in enumerate(rd, start=2):
            task = (r["task_id"] or "").strip()
            model = (r["model"] or "").strip()
            if not task and not model:
                continue
            if not task or not model:
                errors.append("第 %d 行: task_id/model 不能为空" % i)
                continue
            vals = {}
            for d in DIMS:
                v, is_blank, bad = parse_score(r.get(d))
                if bad:
                    errors.append("第 %d 行 %s/%s: 分数 %r 非法（只能 1-5 整数或 null）"
                                  % (i, task, d, r.get(d)))
                elif is_blank:
                    blanks.append((task, model, d))
                vals[d] = v
            rows.append({"task": task, "model": model, "v": vals,
                         "note": (r.get("备注") or "").strip()})
    return rows, errors, blanks


def row_total(r):
    vs = [x for x in r["v"].values() if x is not None]
    return statistics.mean(vs) if vs else None


def paired_diff_ci(a, b, n_boot=5000, alpha=0.05, seed=42):
    pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
    if len(pairs) < 2:
        return None
    diffs = [x - y for x, y in pairs]
    rnd = random.Random(seed)
    k = len(diffs)
    boot = sorted(statistics.mean([diffs[rnd.randrange(k)] for _ in range(k)])
                  for _ in range(n_boot))
    lo, hi = boot[int(n_boot * alpha / 2)], boot[min(n_boot - 1, int(n_boot * (1 - alpha / 2)))]
    m = statistics.mean(diffs)
    p = 2 * sum(1 for v in boot if (v <= 0 if m >= 0 else v >= 0)) / n_boot
    return {"n": len(pairs), "mean": m, "lo": lo, "hi": hi, "p": min(1.0, p)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", default=os.path.join(BASE, "对比记录表.csv"))
    ap.add_argument("--out", dest="out", default=os.path.join(BASE, "对比结果.md"))
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()

    rows, errors, blanks = load_scores(args.inp)
    models = list(OrderedDict.fromkeys(r["model"] for r in rows))
    tasks = list(OrderedDict.fromkeys(r["task"] for r in rows))
    have = {(r["task"], r["model"]) for r in rows}
    missing = [t + "/" + m for t in tasks for m in models if (t, m) not in have]
    filled = [r for r in rows if any(x is not None for x in r["v"].values())]

    L = []
    add = L.append
    add("# 对比结果")
    add("")
    add("> 由 `score_compare.py` 自动生成，勿手改；改分请改 `%s` 后重跑。"
        % os.path.basename(args.inp))
    add("")

    add("## 0. 校验")
    add("")
    add("| 检查项 | 结果 |")
    add("|---|---|")
    add("| 题数 × 模型数 | %d × %d = %d 格 |" % (len(tasks), len(models), len(tasks) * len(models)))
    add("| 模型 | %s |" % "、".join(models))
    add("| 已记录行 | %d |" % len(rows))
    add("| 有分数的行 | %d |" % len(filled))
    add("| 缺行（某题缺某模型） | %s |" % ("无" if not missing else "、".join(missing)))
    add("| 非法分数 | %s |" % ("无" if not errors else "%d 处" % len(errors)))
    add("| null 格（不适用/不可判） | %d / %d |" % (len(blanks), len(rows) * len(DIMS)))
    add("")
    if errors:
        add("**必须修掉：**")
        add("")
        for e in errors[:20]:
            add("- " + e)
        add("")
    if not filled:
        add("**还没有分数。**")
        write(L, args.out)
        return 1 if (args.strict and (errors or missing)) else 0
    if missing:
        add("> 缺行说明这不是一份完整的同题对比；缺的格不能靠均分补，只能补跑。")
        add("")

    # ---- 均分 ----
    add("## 1. 四维均分")
    add("")
    add("| 模型 | " + " | ".join(DIMS) + " | 综合 | 有效格 | null | 低分格(≤3) |")
    add("|---" * (len(DIMS) + 5) + "|")
    per_model = {}
    for m in models:
        rs = [r for r in filled if r["model"] == m]
        if not rs:
            continue
        cells, n, low = [], 0, 0
        for d in DIMS:
            vs = [r["v"][d] for r in rs if r["v"][d] is not None]
            n += len(vs)
            low += sum(1 for v in vs if v <= 3)
            cells.append("%.2f" % statistics.mean(vs) if vs else "—")
        nulls = sum(1 for r in rs for d in DIMS if r["v"][d] is None)
        totals = [t for t in (row_total(r) for r in rs) if t is not None]
        per_model[m] = {"total": statistics.mean(totals) if totals else None,
                        "rows": {r["task"]: row_total(r) for r in rs}, "n": n}
        add("| %s | %s | %.3f | %d | %d | %d |"
            % (m, " | ".join(cells), per_model[m]["total"] or 0, n, nulls, low))
    add("")
    ts = [v["total"] for v in per_model.values() if v["total"] is not None]
    if len(ts) >= 2:
        add("> 综合分极差 %.3f。差距小于 0.15 时不要写\"谁更强\"——这个量级小于单条判分的宽严误差。"
            % (max(ts) - min(ts)))
        add("")

    # ---- 饱和 ----
    add("## 2. 饱和检查（比均分更重要）")
    add("")
    add("| 模型 | 5 分格 | 有效格 | 5 分占比 | 判定 |")
    add("|---|---|---|---|---|")
    af, av = 0, 0
    for m in models:
        vs = [r["v"][d] for r in filled if r["model"] == m for d in DIMS if r["v"][d] is not None]
        if not vs:
            continue
        full = sum(1 for v in vs if v == 5)
        af += full
        av += len(vs)
        p = full / len(vs)
        add("| %s | %d | %d | %.1f%% | %s |"
            % (m, full, len(vs), p * 100,
               "饱和：题太简单" if p > 0.70 else ("偏松" if p > 0.55 else "有区分度")))
    add("")
    if av:
        add("**整体 5 分占比 %.1f%%。**" % (af / av * 100))
        if af / av > 0.70:
            add("")
            add("> 超过 70%：这套题区分不出模型，结论应写成\"本套题饱和，未观察到差异\"，")
            add("> 而不是\"两家水平一致\"。差异只在个别格子上，要逐格讲，不要拿均分讲。")
        add("")

    # ---- 分歧题 ----
    add("## 3. 分歧最大的题")
    add("")
    add("| 题号 | " + " | ".join(models) + " | 极差 | 主因维度 |")
    add("|---" * (len(models) + 2) + "|")
    per_task = []
    for t in tasks:
        rs = {r["model"]: r for r in filled if r["task"] == t}
        if len(rs) < 2:
            continue
        totals = {m: row_total(r) for m, r in rs.items()}
        vals = [v for v in totals.values() if v is not None]
        if len(vals) < 2:
            continue
        dim_sp = {}
        for d in DIMS:
            dv = [rs[m]["v"][d] for m in rs if rs[m]["v"][d] is not None]
            dim_sp[d] = (max(dv) - min(dv)) if len(dv) >= 2 else 0
        md = max(dim_sp, key=dim_sp.get)
        if dim_sp[md] == 0:
            md = "无（差值来自 null 格）"
        per_task.append((max(vals) - min(vals), t, totals, md, dim_sp.get(md, 0)))
    per_task.sort(reverse=True)
    for sp, t, totals, md, ds in per_task[:3]:
        cells = ["%.2f" % totals[m] if totals.get(m) is not None else "—" for m in models]
        if isinstance(ds, (int, float)) and ds:
            add("| %s | %s | %.2f | %s（差 %g 分） |" % (t, " | ".join(cells), sp, md, ds))
        else:
            add("| %s | %s | %.2f | %s |" % (t, " | ".join(cells), sp, md))
    add("")
    if not per_task or per_task[0][0] == 0:
        add("> 所有题三家/两家总分完全一致——这不是\"模型一样强\"，是这套题没测到差异。")
        add("")

    # ---- 配对差（两家：单对；三家：所有两两组合） ----
    add("## 4. 差异是不是噪声（同题配对 bootstrap）")
    add("")
    add("| 对比 | 配对题数 | 均差 | 95% CI | 双尾 p | 判定 |")
    add("|---|---|---|---|---|---|")
    pairs_done = 0
    for i, a in enumerate(models):
        for b in models[i + 1:]:
            ta = [per_model[a]["rows"].get(t) for t in tasks]
            tb = [per_model[b]["rows"].get(t) for t in tasks]
            d = paired_diff_ci(ta, tb)
            if d is None:
                add("| %s − %s | 不足 | — | — | — | 无法估计 |" % (a, b))
                continue
            pairs_done += 1
            verdict = "区间跨 0，不可区分" if d["lo"] <= 0 <= d["hi"] else "超出噪声"
            add("| %s − %s | %d | %+.4f | [%+.4f, %+.4f] | %.3f | %s |"
                % (a, b, d["n"], d["mean"], d["lo"], d["hi"], d["p"], verdict))
    add("")
    if pairs_done:
        if len(models) > 2:
            add("> 三家共 %d 对比较，**未做多重比较校正**：α 仍是 0.05，"
                "真实同时比较时区间应更宽。这里只用来判断\"差异是否大于噪声\"，不做排名。" % pairs_done)
        else:
            add("> 区间跨 0 ＝ 这点差距不能与抽样噪声区分。可以说\"这套题下未观察到差异\"，"
                "不能说\"某家更好\"。")
        add("> 区间不跨 0 也不等于模型有差异：先排除评分宽严（同一人打的）与采集缺陷。")
        add("")

    # ---- 备注 ----
    notes = [r for r in filled if r["note"]]
    if notes:
        add("## 5. 逐条备注（%d 条）" % len(notes))
        add("")
        for r in notes:
            add("- **%s / %s**：%s" % (r["task"], r["model"], r["note"]))
        add("")

    write(L, args.out)
    if args.strict and (errors or missing):
        print("校验未通过：%d 处非法分数，%d 行缺失" % (len(errors), len(missing)))
        return 1
    return 0


def write(lines, path):
    text = "\n".join(lines) + "\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    print(text)
    print("已写入: %s" % path)


if __name__ == "__main__":
    sys.exit(main())
