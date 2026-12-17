#!/usr/bin/env python3
"""拉取候选指数的 30m 成交额（total_turnover），用于和成交量的档位逻辑对比。"""
from __future__ import annotations

import time
from pathlib import Path

import pandas as pd
import rqdatac
import yaml

OUT = Path("/home/pl_ubuntu/my_quantproject/FactorResearch/data/curated/rq_pit")
CANDS = [
    "000001.XSHG", "000009.XSHG", "000010.XSHG", "000015.XSHG", "000016.XSHG",
    "000300.XSHG", "000688.XSHG", "000852.XSHG", "000903.XSHG", "000905.XSHG",
    "000906.XSHG", "000922.XSHG", "000985.XSHG", "000998.XSHG",
    "399001.XSHE", "399005.XSHE", "399006.XSHE", "399101.XSHE", "399102.XSHE",
    "399106.XSHE", "399303.XSHE", "399311.XSHE", "399312.XSHE", "399317.XSHE",
    "399324.XSHE", "399905.XSHE", "932000.INDX",
]
START, END = "2023-06-01", "2026-12-14"


def main():
    cfg = yaml.safe_load(open("/home/pl_ubuntu/my_quantproject/wpqc_factor/config.yaml"))
    rqdatac.init(username=cfg["rq_api"]["license"], password=cfg["rq_api"]["key"])
    amt, bad = {}, []
    for c in CANDS:
        try:
            p = rqdatac.get_price(c, start_date=START, end_date=END, frequency="30m",
                                  fields=["total_turnover"], adjust_type="none")
            if p is None or len(p) == 0:
                bad.append(c); continue
            p = p.reset_index() if "datetime" not in p.columns else p
            p["order_book_id"] = p["order_book_id"].astype(str)
            x = p[p["order_book_id"] == c]
            if len(x) == 0:
                x = p
            amt[c] = x.set_index("datetime")["total_turnover"].astype("float64")
            print(f"  {c}: {len(x)}", flush=True)
        except Exception as e:
            bad.append(c); print(f"  {c}: ERR {repr(e)[:100]}", flush=True)
    A = pd.DataFrame(amt); A.index.name = "datetime"
    A.to_parquet(OUT / "index_30m_turnover.parquet")
    print("saved", A.shape, "bad:", bad)


if __name__ == "__main__":
    main()
