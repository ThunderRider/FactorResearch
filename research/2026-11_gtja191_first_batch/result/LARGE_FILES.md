# 本目录里哪些文件**不在** Git 里，以及怎么重算

> 2026-11-30 说明。本目录的脚本与结果 CSV 已全部入库；
> 只有下面两个 parquet 因为超过 GitHub 单文件 100MB 硬限制而留在本地。

| 文件 | 体积 | 为什么不在 Git 里 |
|---|---|---|
| `extra_factors.parquet` | **582 MB** | 超 GitHub 100MB 硬限制 5.8 倍 |
| `panel.parquet` | **293 MB** | 超 GitHub 100MB 硬限制 2.9 倍 |

（`picks.csv` 12.6 MB，在限额内，已入库。）

## 怎么重算

两个 parquet 都是**完全可重算**的中间产物，不依赖任何外部黑箱：

```bash
# 1) 研究面板（依赖 data/curated/ 下的 PIT 成分与 30m 行情）
python research/2026-11_gtja191_first_batch/build_panel.py

# 2) 第二批 12 个候选因子
python research/2026-11_gtja191_first_batch/build_extra.py
```

前置数据（`data/curated/cn_index_pit_universe_*.parquet`、`cn_stock_30m_post_*.parquet`）
按 `data/README.md` 备好即可。数据本身不入库是仓库的既定规则（可由 `raw/` + 代码重建）。

## 想强制把它们放进 Git 的唯一办法

GitHub 对大文件只支持 **Git LFS**：

```bash
git lfs install
git lfs track "research/2026-11_gtja191_first_batch/result/*.parquet"
git add -f research/2026-11_gtja191_first_batch/result/*.parquet
git commit -m "用 LFS 存放 GTJA191 面板与因子中间件"
git push
```

**注意**：两个文件合计 **875 MB**，会占用 LFS 免费额度（1 GB 存储 / 1 GB 月流量）
的绝大部分，且首次推送较慢。建议先确认额度再执行。
