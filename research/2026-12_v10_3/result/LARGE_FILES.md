# 本目录的大文件：wf_panel.parquet 已用 Git LFS 入库

| 文件 | 体积 | 存放方式 |
|---|---|---|
| `wf_panel.parquet` | 45 MB | **Git LFS**（指针入库） |
| 其余脚本与 CSV | 均 < 20 KB | 普通 Git |

`wf_panel.parquet` = V10.3 walk-forward 的日度派生面板（`date, ticker, pool, v10_w0.25, tilt, skip, mac_on, ret_1445_next_1115`，
787 天 × 全池），供分池档位检验（`research/2026-12_v10_4`）直接复用。
它由 `research/2026-12_v10_3/walkforward.py` 重跑生成（约 2~3 分钟）。

克隆时如需该文件：

```bash
git lfs install && git lfs pull
```

只想拿代码与结果 CSV、不要大文件：

```bash
GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/ThunderRider/FactorResearch.git
```

`.gitattributes` 采用**窄模式**（只跟踪该具体路径），不影响仓库里其它 `*.parquet` 的忽略规则。
