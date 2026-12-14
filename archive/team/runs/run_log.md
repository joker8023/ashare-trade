# 跑批日志

| 时间 | 批次 | spec 数 | 耗时 | ms/spec | 错误 | Tier | variants | 版本 |
|---|---|---|---|---|---|---|---|---|
| 2026-11-05 21:59:21 | smoke | 3 | 125.6s | 41860.2 | 0 | A=0 A-ann=0 B=0 C=0 | next,same,real,fresh | `e1fbc86d` |
| 2026-11-05 22:13:52 | 001 | 107 | 15.9s | 148.9 | 0 | A=0 A-ann=0 B=0 C=0 | next,same,real,fresh | `e1fbc86d` |
| 2026-11-05 22:25:24 | 001add | 39 | 15.0s | 384.8 | 0 | A=1 A-ann=0 B=2 C=4 | next,same,real,fresh | `e1fbc86d` |
| 2026-11-05 22:29:12 | 001 | 107 | 27.0s | 252.6 | 0 | A=0 A-ann=0 B=0 C=0 | next,same,real,fresh | `d694e235` |
| 2026-11-05 22:29:23 | 001add | 39 | 8.0s | 205.1 | 0 | A=1 A-ann=0 B=3 C=4 | next,same,real,fresh | `d694e235` |
| 2026-11-05 22:29:27 | 001phase | 6 | 2.2s | 366.5 | 0 | A=2 A-ann=0 B=1 C=1 | next,same,real,fresh | `d694e235` |
| 2026-11-05 22:30:58 | 003exp | 80 | 5.9s | 73.8 | 0 | A=43 A-ann=13 B=12 C=8 | next,fresh | `270f8b79` |
| 2026-11-05 22:31:38 | 003 | 56 | 5.0s | 88.7 | 0 | A=24 A-ann=18 B=6 C=7 | next,fresh,real | `7d962a16` |
| 2026-11-05 22:34:01 | 003exp | 80 | 6.0s | 75.5 | 0 | A=43 A-ann=13 B=12 C=8 | next,fresh | `7d962a16` |
| 2026-11-05 22:38:03 | 003 | 57 | 9.5s | 166.0 | 0 | A=25 A-ann=18 B=6 C=7 | next,same,real,fresh | `536f15eb` |
| 2026-11-05 22:38:12 | 004 | 20 | 4.4s | 221.2 | 0 | A=10 A-ann=0 B=1 C=4 | next,same,real,fresh | `536f15eb` |
| 2026-11-05 22:39:31 | 003 | 57 | 12.8s | 224.9 | 0 | A=25 A-ann=18 B=6 C=7 | next,same,real,fresh | `536f15eb` |
| 2026-11-05 22:39:47 | 004 | 20 | 6.3s | 316.0 | 0 | A=10 A-ann=0 B=1 C=4 | next,same,real,fresh | `536f15eb` |
| 2026-11-05 22:45:58 | 001 | 107 | 70.8s | 661.4 | 0 | A=0 A-ann=0 B=0 C=0 | next,same,real,fresh | `75627ee9` |
| 2026-11-05 22:46:30 | 001add | 39 | 25.1s | 644.8 | 0 | A=1 A-ann=0 B=3 C=4 | next,same,real,fresh | `75627ee9` |
| 2026-11-05 22:46:42 | 001phase | 6 | 6.5s | 1076.6 | 0 | A=2 A-ann=0 B=1 C=1 | next,same,real,fresh | `75627ee9` |
| 2026-11-05 22:47:29 | 003 | 57 | 20.4s | 357.7 | 0 | A=25 A-ann=18 B=6 C=7 | next,same,real,fresh | `75627ee9` |
| 2026-11-05 22:47:58 | 004 | 20 | 13.6s | 679.0 | 0 | A=10 A-ann=0 B=1 C=4 | next,same,real,fresh | `75627ee9` |
| 2026-11-05 22:48:19 | 003exp | 80 | 12.6s | 158.1 | 0 | A=42 A-ann=13 B=12 C=9 | next,fresh | `75627ee9` |
| 2026-11-05 22:52:06 | 002 | 89 | 64.1s | 720.2 | 2 | A=0 A-ann=0 B=0 C=0 | next,same,real,fresh | `75627ee9` |
| 2026-11-05 22:57:20 | 005 | 35 | 6.5s | 184.9 | 14 | A=9 A-ann=4 B=0 C=0 | next,same,real,fresh | `3480076d` |
| 2026-11-05 22:58:11 | 005 | 35 | 13.2s | 377.1 | 0 | A=15 A-ann=7 B=1 C=0 | next,same,real,fresh | `48379509` |
| 2026-11-05 23:01:30 | 005 | 35 | 9.9s | 281.6 | 0 | A=15 A-ann=7 B=1 C=0 | next,same,real,fresh | `80dd749e` |
| 2026-11-05 23:20 | 005 fix | 3 | 2s | 667 | 0 | A=2 A-ann=0 B=0 C=0（仅 A7 重跑） | next,same,real,fresh | rank_fill 修复 + staged 解析器修复；其余 32 条沿用 22:5x 结果 |
| 2026-11-05 23:33:39 | 003f | 57 | 6.5s | 114.9 | 0 | A=25 A-ann=18 B=6 C=7 | next,same,real,fresh | `ac5fd7b9` |
| 2026-11-05 23:35:04 | 006 | 89 | 15.0s | 168.8 | 0 | A=19 A-ann=8 B=2 C=17 | next,same,real,fresh | `ac5fd7b9` |
| 2026-11-05 23:36:42 | 006 | 64 | 9.4s | 147.5 | 0 | A=34 A-ann=8 B=2 C=13 | next,same,real,fresh | `ac5fd7b9` |
| 2026-11-05 23:39:43 | 006 | 64 | 7.0s | 108.7 | 0 | A=34 A-ann=8 B=2 C=13 | next,same,real,fresh | `5d26732b` |
| 2026-11-05 23:41:00 | 006 | 64 | 6.6s | 103.5 | 0 | A=34 A-ann=8 B=2 C=13 | next,same,real,fresh | `4487ef4f` |
| 2026-11-05 23:42:34 | 007r | 162 | 15.3s | 94.6 | 0 | A=95 A-ann=25 B=15 C=22 | next,same,real,fresh | `2615bbf4` |
| 2026-11-05 23:44:37 | 007s | 77 | 17.5s | 227.5 | 27 | A=16 A-ann=6 B=2 C=2 | next,same,real,fresh | `2615bbf4` |
| 2026-11-05 23:46:59 | 007s | 77 | 18.8s | 244.2 | 22 | A=21 A-ann=6 B=2 C=2 | next,same,real,fresh | `3f971013` |
| 2026-11-05 23:50:24 | 007f | 185 | 52.6s | 284.3 | 0 | A=5 A-ann=0 B=0 C=1 | next,same,real,fresh | `97362a80` |
| 2026-11-05 23:52:48 | 007g | 185 | 61.3s | 331.5 | 0 | A=5 A-ann=0 B=0 C=1 | next,same,real,fresh | `dd4e0b5e` |
| 2026-11-05 23:5x | 007 合并 | 419 | 82s(三批合计) | 196 | 22 | 见下 | next/same/real/fresh | R60 对拍差异已定位：R40(6 笔 TP)差 0.07pp→主干一致；R60 差 2.9~4.0pp，任何单一成交约定都复现不出 → 台账暂用 auditor 保守值 65.64/81.45，详见 batch_007_R60_reconciliation.md |
| 2026-11-05 23:5x | 007 说明 | — | — | — | 22 | 22 条 UNSUPPORTED：etf_ma 8 / etf_mom 2 / value_* 已补（不再是错） / industry_momentum 2 / amount_spike 2 / gap_event 1 / breakout_event 1 | — | ETF 只有 2026 5 分钟线（无 OOS）、行业为静态快照非 PIT → 按 Lead 指示标 UNSUPPORTED，不硬造 |
| 2026-11-05 23:5x | 007_full | 419 | 82s | 196 | 22 | UNSUPPORTED 22（ETF/行业事件/旧 value id） | next/same/real/fresh | 交付 batch_007_full_{results,summary,pareto}.csv/md；四画像见 pareto.md |
| 2026-11-05 23:57:49 | 006 | 64 | 7.1s | 110.7 | 0 | A=34 A-ann=8 B=2 C=13 | next,same,real,fresh | `1310567e` |
| 2026-11-05 23:58:40 | 007r | 162 | 13.1s | 80.8 | 0 | A=94 A-ann=26 B=15 C=22 | next,same,real,fresh | `1310567e` |
| 2026-11-05 23:59:41 | 007g | 185 | 60.5s | 327.1 | 0 | A=5 A-ann=0 B=0 C=1 | next,same,real,fresh | `1310567e` |
| 2026-11-06 00:1x | 006/007r/007g 重跑 | 411 | 150s | 365 | 0 | R60 修复后：N5 R60 TP50 e90 = 65.64%（auditor 65.64，0.00pp）、e100 = 81.20%（auditor 81.45，-0.25pp） | next/same/real/fresh | 停牌执行 bug 修复（exit.suspend_exec 默认 ffill，符合 PROTOCOL §1） |
| 2026-11-07 13:20:02 | 008 | 54 | 15.5s | 287.0 | 0 | A=2 A-ann=0 B=0 C=0 | next,same,real,fresh | `1310567e` |
| 2026-11-07 17:17:39 | 009 | 62 | 25.4s | 409.9 | 0 | A=19 A-ann=1 B=1 C=8 | next,same,real,fresh | `1310567e` |
| 2026-11-07 17:31:10 | 010 | 37 | 2.7s | 72.7 | 0 | A=20 A-ann=1 B=14 C=1 | next,same,real,fresh | `1310567e` |
| 2026-11-07 17:40:49 | 011 | 13 | 1.8s | 138.0 | 0 | A=12 A-ann=0 B=0 C=0 | next,same,real,fresh | `1310567e` |
| 2026-11-07 17:47:40 | 012 | 16 | 1.5s | 93.8 | 0 | A=2 A-ann=2 B=0 C=1 | next,same,real,fresh | `1310567e` |
| 2026-11-07 18:15:02 | 013 | 12 | 66.9s | — | 0 | hourly | 56b5611d |
| 2026-11-07 21:08:51 | 014 | 16 | 3.1s | 195.8 | 0 | A=2 A-ann=0 B=0 C=0 | next,same,real,fresh | `1310567e` |
| 2026-11-07 21:13:01 | 015 | 10 | 2.9s | 294.1 | 0 | A=10 A-ann=0 B=0 C=0 | next,same,real,fresh | `1310567e` |
| 2026-11-07 22:16:06 | 016 | 24 | 8.9s | 370.7 | 0 | A=0 A-ann=0 B=0 C=0 | next,same,real,fresh | `1310567e` |
| 2026-11-07 22:23:44 | 017 | 18 | 3.2s | 179.7 | 0 | A=0 A-ann=0 B=0 C=0 | next,same,real,fresh | `7cf87fcd` |
| 2026-11-07 22:25:32 | 018 | 14 | 14.8s | 1057.9 | 0 | A=1 A-ann=0 B=0 C=0 | next,same,real,fresh | `7cf87fcd` |
| 2026-11-07 22:27:12 | 019 | 16 | 3.9s | 246.4 | 0 | A=0 A-ann=0 B=0 C=0 | next,same,real,fresh | `7cf87fcd` |
| 2026-11-07 22:28:46 | 020 | 5 | 4.5s | 902.6 | 0 | A=0 A-ann=0 B=0 C=0 | next,same,real,fresh | `7cf87fcd` |
| 2026-11-07 22:30:07 | 021 | 6 | 1.6s | 258.4 | 0 | A=0 A-ann=0 B=0 C=0 | next,same,real,fresh | `7cf87fcd` |
| 2026-11-07 22:36:15 | 022 | 5 | 3.9s | 776.4 | 0 | A=0 A-ann=0 B=0 C=0 | next,same,real,fresh | `7cf87fcd` |
| 2026-11-07 22:37:43 | 023 | 5 | 4.0s | 800.2 | 0 | A=0 A-ann=0 B=0 C=0 | next,same,real,fresh | `7cf87fcd` |
| 2026-11-07 22:39:16 | 024 | 4 | 22.0s | 5500.5 | 0 | A=0 A-ann=0 B=0 C=0 | next,same,real,fresh | `7cf87fcd` |
| 2026-11-07 23:17:03 | 025 | 6 | 1.3s | 219.6 | 0 | A=0 A-ann=0 B=0 C=0 | next,same,real,fresh | `7cf87fcd` |
| 2026-11-09 10:07:21 | satellite | 5 | 2.4s | 479.8 | 0 | A=2 A-ann=0 B=0 C=0 | next,same,real,fresh | `639cbc61` |
| 2026-11-09 10:07:39 | satellite | 8 | 3.7s | 464.8 | 0 | A=2 A-ann=0 B=0 C=0 | next,same,real,fresh | `639cbc61` |
| 2026-11-09 10:08:01 | illiqu_a | 10 | 1.2s | 122.8 | 0 | A=4 A-ann=2 B=2 C=0 | next,same,real,fresh | `639cbc61` |
| 2026-11-09 10:08:23 | illiqu_b | 3 | 0.7s | 236.7 | 0 | A=1 A-ann=0 B=1 C=0 | next,same,real,fresh | `639cbc61` |
| 2026-11-09 10:08:25 | narrowpool | 12 | 0.9s | 77.1 | 0 | A=0 A-ann=0 B=0 C=0 | next,fresh | `639cbc61` |
| 2026-11-09 10:09:48 | illiqu_a | 10 | 1.2s | 115.6 | 0 | A=4 A-ann=2 B=2 C=0 | next,same,real,fresh | `639cbc61` |
| 2026-11-09 10:09:49 | illiqu_b | 3 | 0.7s | 221.1 | 0 | A=1 A-ann=0 B=1 C=0 | next,same,real,fresh | `639cbc61` |
| 2026-11-09 10:24:25 | indneutral | 8 | 1.7s | 211.8 | 0 | A=0 A-ann=0 B=0 C=0 | next,fresh | `639cbc61` |
| 2026-11-09 10:32:52 | timing_switch | 15 | 1.2s | 78.6 | 0 | A=1 A-ann=0 B=0 C=7 | next,same,real,fresh | `639cbc61` |
