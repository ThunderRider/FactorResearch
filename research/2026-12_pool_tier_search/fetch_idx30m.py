#!/usr/bin/env python3
"""拉取候选指数的 30m 成交量/收盘（2023-06-01~2026-12-14），用于 mac/min 分池档位搜索。"""
from __future__ import annotations

import time
from pathlib import Path

import pandas as pd
import rqdatac
import yaml

OUT = Path("/home/pl_ubuntu/my_quantproject/FactorResearch/data/curated/rq_pit")
OUT.mkdir(parents=True, exist_ok=True)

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
    vol, cl, bad = {}, {}, []
    for c in CANDS:
        try:
            p = rqdatac.get_price(c, start_date=START, end_date=END, frequency="30m",
                                  fields=["volume", "close"], adjust_type="none")
            if p is None or len(p) == 0:
                bad.append(c); continue
            p = p.reset_index() if "datetime" not in p.columns else p
            p["order_book_id"] = p["order_book_id"].astype(str)
            x = p[p["order_book_id"] == c]
            if len(x) == 0:
                x = p
            x = x.set_index("datetime")
            vol[c] = x["volume"].astype("float64")
            cl[c] = x["close"].astype("float64")
            print(f"  {c}: {len(x)} bars, {x.index.min()} ~ {x.index.max()}", flush=True)
        except Exception as e:
            bad.append(c)
            print(f"  {c}: ERR {repr(e)[:120]}", flush=True)
        time.sleep(0.05)
    V = pd.DataFrame(vol); C = pd.DataFrame(cl)
    V.index.name = "datetime"; C.index.name = "datetime"
    V.to_parquet(OUT / "index_30m_volume.parquet")
    C.to_parquet(OUT / "index_30m_close.parquet")
    print("saved", V.shape, C.shape, "bad:", bad)


if __name__ == "__main__":
    main()
