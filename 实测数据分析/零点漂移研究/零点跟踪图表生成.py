# -*- coding: utf-8 -*-
"""从冻结版 CSV 与原始数据重新生成全部图表。

依赖：零点跟踪能力回放.py（提供 load / replay / fixed_replay / DATASETS）
输入：零点跟踪能力回放指标.csv
输出：零点跟踪参数总览.png、跟踪对照_<段名>.png

端到端复现顺序：
  python 零点跟踪能力回放.py
  python 零点跟踪图表生成.py
  python -m unittest discover -s . -p test_zero_compensation.py
"""
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

import importlib.util

HERE = Path(__file__).resolve().parent
plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei"]
plt.rcParams["axes.unicode_minus"] = False

spec = importlib.util.spec_from_file_location("replay_mod", HERE / "零点跟踪能力回放.py")
z = importlib.util.module_from_spec(spec)
spec.loader.exec_module(z)


def overview():
    recs = list(csv.DictReader((HERE / "零点跟踪能力回放指标.csv").open(
        encoding="utf-8-sig", newline="")))
    names = [d[0] for d in z.DATASETS]
    fig, ax = plt.subplots(1, 2, figsize=(12, 5))
    for j, (key, title) in enumerate([
        ("slope_reduction_pct_same_window", "同窗口漂移削减率 %"),
        ("resid_std", "残差标准差 mV"),
    ]):
        combos = [(2.0, 0.1, "#ff9800"), (5.0, 0.1, "#f9a825"),
                  (15.0, 0.1, "#cddc39"), (2.0, 1.0, "#d32f2f"),
                  (5.0, 1.0, "#1976d2"), (15.0, 1.0, "#3f51b5")]
        w = 0.12
        for gi, (tau, rate, color) in enumerate(combos):
            vals = [float(next(x for x in recs if x["dataset"] == name
                               and x["tau"] == str(tau) and x["rate"] == str(rate))[key])
                    for name in names]
            ax[j].bar([i + (gi - 2.5) * w for i in range(len(names))], vals,
                      width=w, label="t%.0f r%.1f" % (tau, rate), color=color)
        ax[j].set_xticks(range(len(names)))
        ax[j].set_xticklabels(names, rotation=18, ha="right", fontsize=8)
        ax[j].set_title(title, fontsize=11, fontweight="bold")
        ax[j].legend(fontsize=7, ncol=3)
        ax[j].grid(axis="y", alpha=0.3)
    fig.suptitle("零点跟踪参数网格总览（同窗口口径 · 冻结版）", fontsize=12, fontweight="bold")
    plt.tight_layout()
    plt.savefig(HERE / "零点跟踪参数总览.png", dpi=140)
    plt.close()


def per_dataset():
    for name, fname, fitw in z.DATASETS:
        rows, init = z.load(fname)
        fx, init_time = z.fixed_replay(rows, init)
        tr, init_time = z.replay(rows, init, 5.0, 1.0)
        t0 = rows[0]["t"]
        tf = [o["t"] - t0 for o in fx]
        fig, ax = plt.subplots(2, 1, figsize=(9, 5.5), sharex=True,
                               gridspec_kw={"height_ratios": [1, 1]})
        ax[0].plot(tf, [r["input"] for r in rows[-len(tf):]],
                   color="#bbb", lw=0.6, label="原始 input")
        ax[0].plot(tf, [o["zero"] for o in fx],
                   color="#888", ls=":", lw=1.2, label="固定零点")
        ax[0].plot(tf, [o["zero"] for o in tr],
                   color="#d32f2f", lw=1.3, label="动态零点 tau5 rate1")
        ax[0].axvline(init_time - t0, color="#1976d2", ls="--", lw=1,
                      label="初始化结束")
        ax[0].set_ylabel("mV")
        ax[0].legend(fontsize=8)
        ax[0].grid(alpha=0.3)
        ax[0].set_title("零点跟踪对照 - %s" % name, fontsize=11, fontweight="bold")
        ax[1].plot(tf, [o["resid"] for o in fx], color="#bbb", lw=0.6, label="固定残差")
        ax[1].plot(tf, [o["resid"] for o in tr], color="#1976d2", lw=1, label="动态残差")
        ax[1].axhline(0, color="#333", lw=0.8)
        ax[1].set_ylabel("残差 mV")
        ax[1].set_xlabel("时间 s")
        ax[1].legend(fontsize=8)
        ax[1].grid(alpha=0.3)
        plt.tight_layout()
        plt.savefig(HERE / ("跟踪对照_%s.png" % name), dpi=130)
        plt.close()


def main():
    overview()
    per_dataset()
    print("图表已从 CSV 与原始数据重新生成")


if __name__ == "__main__":
    main()
