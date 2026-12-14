# 研究策略归档目录 (`archive/`)

> **项目约定**：默认所有探索中、研究中的策略、因子实验脚本、回测报告与阶段性产物均存放在 `archive/` 下。
>
> 只有经过充分实证、定版且完全解耦（不依赖其他策略）的策略，才提升至根目录 `runs/` 中运行。

## 子目录说明

- `archive/research/` — 原 `research/` 探索研究脚本（含 V4/V5 审计与消融脚本等）
- `archive/team/` — 历史多智能体研究规范、审计日志与批次结果
- `archive/root_scripts/` — 重构前根目录的各类探索脚本、辅助工具及旧版单文件 HTML
- `archive/docs/` — 历史研究报告、策略说明书与过程文档
- `archive/results/` / `archive/results_supertrend/` / `archive/logs/` / `archive/state/` — 历史回测产物与状态快照
