# 本目录的大文件：已用 Git LFS 入库

> 2026-11-30 更新。此前这份说明写的是"两个 parquet 不在 Git 里"，
> 现已改用 Git LFS 推送成功，内容如下。

## 现状

| 文件 | 体积 | 存放方式 |
|---|---|---|
| `panel.parquet` | 293 MB | **Git LFS**（指针入库） |
| `extra_factors.parquet` | 582 MB | **Git LFS**（指针入库） |
| `picks.csv` | 12.6 MB | 普通 Git |
| 其余脚本与 CSV | 均 <0.2 MB | 普通 Git |

两个 parquet 超过了 GitHub 普通仓库单文件 100MB 的硬限制，因此走 LFS。
`.gitattributes` 只跟踪这两个具体路径（窄模式），不影响仓库里其它 `*.parquet` 的忽略规则。

## 克隆时要注意

LFS 对象不会随普通 Git 操作自动全部下载，拿到仓库后如需完整数据：

```bash
git lfs install
git lfs pull
```

若只想要代码与结果 CSV、不要 875 MB 的中间件：

```bash
GIT_LFS_SKIP_SMUDGE=1 git clone https://github.com/ThunderRider/FactorResearch.git
```

## 两者都可以重算，不必依赖 LFS

```bash
python research/2026-11_gtja191_first_batch/build_panel.py    # → panel.parquet
python research/2026-11_gtja191_first_batch/build_extra.py    # → extra_factors.parquet
```

前置数据按 `data/README.md` 备好即可。**若 LFS 额度紧张，优先用重算，而不是拉 LFS。**

## 推送踩过的坑（供以后参考）

第一次直接 `git push` 时，两个对象合计 875 MB 经本地代理（127.0.0.1:7897）上传，
传了约 1.3 GB 流量后停滞在 0 KB/s，且远端一个对象都没收到——全部耗在重试上。

解决办法（已写入本仓库 git config）：

```bash
git config lfs.concurrenttransfers 1     # 串行，避免并发连接被代理掐
git config lfs.activitytimeout 900       # 默认 30s 太短
git lfs push --object-id origin <oid>    # 逐个对象推，失败不回滚已完成的部分
```

改成串行 + 逐个推之后：panel 11 秒、extra 8 分 44 秒（1.2 MB/s），一次成功。
