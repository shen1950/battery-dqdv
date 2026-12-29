---
name: battery-dqdv
description: "电池循环数据处理与 dQ/dV 增量容量分析 Skill：读取充放电循环 CSV（单循环/多循环长表、可自定义列名），用纯 Python 标准库计算充放电容量、库伦效率、能量效率、dQ/dV 曲线与峰位（电压、峰高、半峰宽）以及容量衰减斜率、峰位漂移等老化指标，可选按活性物质质量给出克容量（mAh/g）与比能量（Wh/kg），输出 JSON/Markdown/CSV。当用户说“分析电池循环数据”“算库伦效率/能量效率”“做 dQ/dV 或增量容量（IC）分析”“找 dQ/dV 峰位”“看容量衰减和峰位漂移”“算克容量/比容量/比能量”“处理充放电仪导出的循环 CSV”或给出含时间/电压/电流/容量列的电池充放电循环 CSV 时使用。非触发边界：不用于 BMS 控制算法/固件开发、电化学机理或材料失效归因诊断、电池安全认证与寿命质保承诺，不处理不含循环数据的纯理论/文献问答，也不负责通用时间序列预测建模。"
---

# 电池循环数据处理与 dQ/dV 分析（battery-dqdv）

## 目标

把充放电循环 CSV 整理成可复现、可溯源的**容量 / 效率 / 增量容量（dQ/dV） / 老化趋势**结果：

1. 容量、库伦效率、能量效率：按分支（充/放电）分段计算，口径明确；给出 `--active-mass-g` 时换算克容量（mAh/g）与比能量（Wh/kg）；
2. dQ/dV 曲线与峰位：滑动平均 + 电压分箱中心差分，输出峰位电压、峰高、突出度、半峰宽；
3. 老化指标：多循环容量衰减斜率、容量保持率、主峰与参考峰的峰位漂移/高度斜率；
4. 输出：人类可读中文摘要、稳定 JSON（`schema: battery-dqdv.result.v1`）、中文 Markdown 报告、曲线 CSV。

**硬性原则：所有数值只能来自 `scripts/battery_dqdv.py` 的实际输出，不得在回答中估算、改写或编造脚本没有给出的数字；参数或列名不足以计算时先说明缺什么，不硬下结论。**

## 何时使用 / 非触发

使用场景：

- 用户给出含时间、电压、电流（或容量/电量）列的一个或多个电池充放电循环 CSV，要求计算容量、效率、dQ/dV 或老化指标；
- 用户提到“dQ/dV”“dQ/dV 峰”“增量容量”“IC 曲线”“库伦效率”“能量效率”“容量衰减斜率”“峰位漂移”“循环数据整理”并附了数据文件；
- 用户需要把多循环数据对比、生成 JSON 供后续预览/绘图，或生成中文分析报告草稿。

不用于：

- BMS 控制算法、电池管理系统固件或硬件设计；
- 电化学机理/材料失效归因、寿命预测建模或安全认证（本 Skill 只做增量容量数值辅助）；
- 不含循环数据的纯理论、文献综述、参数查询问答；
- 通用时间序列预测、机器学习建模；
- 需要标准试验报告签发或质保承诺的场合。

## 工作流

1. **确认输入与口径**：查看 CSV 表头与单位（时间 s/min/h、电压 V、电流 A、容量 Ah/mAh、循环号列、工步/充放电状态列）；确认电流正方向（默认充电为正）。列名不在自动识别范围内时，用 `--time-col`/`--voltage-col`/`--current-col`/`--cycle-col`/`--capacity-col`/`--mode-col` 显式指定。列名对照见 `references/input_format.md`。
2. **运行脚本**（纯标准库，Python 3.8+ 可用；Windows 用 `py -3`）：

   ```bash
   py -3 scripts/battery_dqdv.py <循环.csv> [<更多.csv> ...] --out-json result.json --out-md report.md --out-csv curve.csv
   ```

   常用变体：

   ```bash
   # 终端直接看中文摘要；需要机器可读时加 --json（只输出 JSON）
   py -3 scripts/battery_dqdv.py data.csv
   py -3 scripts/battery_dqdv.py data.csv --json --quiet
   # 平滑/分箱/峰阈值/正方向/时间单位/容量来源
   py -3 scripts/battery_dqdv.py data.csv --smooth-window 9 --dv 0.02 --peak-min-height 0.2 --positive charge --time-unit min --capacity-source current
   # 指定列名
   py -3 scripts/battery_dqdv.py data.csv --time-col "Test Time(s)" --voltage-col "Voltage(V)" --current-col "Current(A)" --cycle-col "Cycle"
   # 只要峰与统计、不内嵌曲线数组
   py -3 scripts/battery_dqdv.py data.csv --json --curve none
   ```

3. **读结果**：先看 `warnings` 与每循环 `warnings`（空值行跳过、工步未知、负 dQ/dV 占比、容量列非单调、分支缺失、电流方向不一致等），再看 `dqdv.<branch>.status`（`ok`/`no_peaks`/`insufficient_points`/`no_data`）、`stats.n_negative_dqdv` 与 `aging_summary`；单循环时斜率/保持率为 `null` 属正常。
4. **调用内部模块**（可选）：`analyze(opts)`、`load_file(path, opts)`、`find_peaks(points, ...)` 均可在 Python 中直接导入复用；`opts` 字段与命令行参数对应，见 `references/input_format.md` 第 5 节。
5. **生成回答/报告**：引用脚本输出中的数值并注明参数（`smooth_window`、`dv`、`peak_min_prominence`、`positive`）与数据来源；需要解释口径时参考 `references/methods.md`，需要调参或排查误报时参考 `references/tuning.md`；不要超出脚本输出做机理归因。
6. **自检**（修改脚本或交付前）：

   ```bash
   py -3 -B -m unittest discover -s tests -p "test_*.py" -v
   ```

   示例输入见 `references/example_cycle.csv`（2 个合成循环，dQ/dV 主峰约 3.6 V，第二循环容量与峰位略降）。

## 输入约定（摘要）

- CSV 表头 + 数据行，UTF-8（可带 BOM）或 GBK；分隔符逗号/制表符/分号自动检测。
- 必需列：时间、电压；电流列与容量列至少其一；循环号列与工步列可选（无循环号列视为单循环；无工步列按电流方向或容量变化方向判定分支）。
- 常见自动识别列名：`time/time_s/时间`、`voltage/电压`、`current/电流`、`cycle/循环号`、`capacity/容量/充放电电量`、`mode/工步`；完整列表见 `references/input_format.md`。
- 容量列单位 `auto`（列名含 `mah` 判为 mAh，否则 Ah）；时间列默认秒，可用 `--time-unit min/h`。
- 容量来源 `--capacity-source auto`：有容量列用容量列（分支段内累计电量总变差），否则电流梯形积分；`current`/`column` 可强制指定。
- 静置/未识别工步行不参与容量、能量与 dQ/dV；同一循环内时间必须单调不减；每循环至少 3 行有效数据。

## 输出与参数（摘要）

- 通用参数：`--json`（stdout 只输出 JSON）、`--out-json PATH`、`--out-md PATH`、`--out-csv PATH`、`--quiet`、`--version`。
- 计算参数：`--time-col` `--voltage-col` `--current-col` `--cycle-col` `--capacity-col` `--mode-col`、`--delimiter {auto,,,;,tab}`、`--time-unit {s,min,h}`、`--capacity-unit {auto,Ah,mAh}`、`--capacity-source {auto,current,column}`、`--positive {charge,discharge}`、`--current-deadband`（默认 1e-6 A）、`--smooth-window`（奇数，默认 5）、`--dv`（默认 0.01 V，0=逐点差分）、`--peak-min-height`（默认 0）、`--peak-min-prominence`（默认 auto=该分支高度范围 2%；显式 0 关闭）、`--peak-min-distance-v`（默认 0）、`--match-tolerance-v`（默认 0.05 V）、`--curve {embed,none}`、`--active-mass-g`（活性物质质量 g，可选；给出后输出克容量/比能量）。
- JSON 顶层键：`schema`（`battery-dqdv.result.v1`）、`tool`、`inputs`、`units`、`cycles[]`、`aging_summary`、`warnings`、`assumptions`、`not_evaluated`、`disclaimer`。每循环含 `charge`/`discharge` 容量与能量、`coulombic_efficiency`、`energy_efficiency`、`specific`（未给 `--active-mass-g` 时为 `null`）、`dqdv.charge/discharge`（`status`、`peaks[]`、`curve[]`、`stats`）、`warnings`；`aging_summary` 含 `capacity` 序列与斜率/保持率、`peak_drift.<branch>.dominant/tracks`。完整契约与示例见 `references/input_format.md` 第 7 节。
- 退出码：`0` 成功；`2` 参数/输入数据错误（中文错误到 stderr）；`1` 运行期错误（如输出文件写入失败）。

## 算法口径（摘要）

- 容量：电流积分 `Q = ∫|I_chg| dt / 3600`（梯形法，分支段内积分，段间不跨静置补齐）；或容量列分支段内总变差。
- 能量：`E = ∫ V·I_chg dt / 3600`（需电流列）；`CE = Q_dis/Q_chg`，`EE = E_dis/E_chg`；无电流列为 `null` 并在 `not_evaluated` 说明。
- 克容量/比能量（可选）：给出 `--active-mass-g m` 时，`mAh/g = Q_ah × 1000 / m`，`Wh/kg = E_wh × 1000 / m`；分别写入每循环 `specific` 与 `aging_summary.capacity` 的比容量序列/斜率。质量必须由用户按电极涂覆活性物质质量给出，脚本不推断。
- dQ/dV：对分支内带符号累计电荷 `q` 与电压 `V` 先做居中滑动平均（`--smooth-window`），再按电压分箱（`--dv`）取箱内均值后做中心差分（首尾单侧差分），`|ΔV|` 过小的点记 `null`；`--dv 0` 时在采样点上直接差分。充/放电分支分开计算，`q` 带方向符号，使两分支正常情况都给出正峰，保留电流正方向约定；负值点占比 >5% 会告警。
- 峰检测：严格局部极大 + `height ≥ --peak-min-height` + `prominence ≥ --peak-min-prominence`（默认 auto=该分支高度范围 2%）；`--peak-min-distance-v` 抑制近邻低峰；半峰宽在 `height/2` 处线性插值，到边缘未闭合则为 `null`。
- 老化：按“输入文件顺序 → 文件内循环号升序”编号做普通最小二乘斜率；主峰取每循环峰高最大者；参考峰跟踪按最近电压且不超过 `--match-tolerance-v` 匹配，匹配 ≥2 个循环才输出。
- 峰位归属与物理解读只作常见文献区间参考（见 `references/methods.md` 第 7 节），因材料体系、温度、倍率与截止电压而异，**以具体体系文献和实验设计为准**。

## 假设与限制

- 时间列按 `--time-unit` 换算为秒；电压 V、电流 A 不换算；容量列按 `--capacity-unit` 换算为 Ah；所有输出保留 6 位小数，JSON 不含 `NaN`/`Infinity`。
- 容量列口径（每工步累计 / 整循环累计 / 带符号）无法自动推断，脚本按“分支段内总变差”处理并在非单调时告警；有疑问时用 `--capacity-source current` 对照。
- 多文件/多循环只做顺序编号，不解析循环间的温度、倍率、静置时长差异，也不做温度、SOC、自放电、内阻修正。
- 克容量/比能量按用户提供的活性物质质量折算，不区分活性物质占比、极片面积或扣式电池/软包口径；未给 `--active-mass-g` 时不计算并在 `not_evaluated` 说明。
- 平滑窗口、分箱宽度与峰阈值会改变峰高、半峰宽与峰位；跨循环/跨样品比较必须使用同一套参数，并在结论中注明。
- 输入数据质量（采样间隔、电压分辨率、工步切换尖峰、静置段混入、列名差异）直接影响结果，先看 `warnings` 与 `stats.n_negative_dqdv`。
- `not_evaluated` 中固定注明未评估项：温度修正、内阻/自放电、SOC 窗口、倍率影响、电化学机理归属。

## 免责声明

本 Skill 是**增量容量（dQ/dV）分析辅助工具**，用于数据整理、趋势对比与峰位初筛，**不替代电化学诊断、电池寿命评估、BMS 标定或安全认证**。峰位、峰高与老化斜率受材料体系、测试制度与算法参数影响，任何机理或寿命结论须由使用者结合实验设计、对照样品与文献自行判断并负责。

## 参考文件

- `references/methods.md`：符号、公式、容量/能量/dQ/dV/峰/老化口径、峰位归属常见参考（非诊断结论）、局限。
- `references/input_format.md`：CSV 约定、自动列名表、命令行参数、退出码、JSON 契约与曲线 CSV 格式。
- `references/tuning.md`：参数选择建议、常见误报与处理、数据质量建议。
- `references/example_cycle.csv`：2 循环合成示例输入（充电/放电各一段，含循环号与工步列）。
- `scripts/battery_dqdv.py`：统一 CLI 与可导入模块（纯标准库）。
- `tests/test_battery_dqdv.py`：标准库 unittest 自测（合成已知容量/效率、已知 dQ/dV 峰位、多循环衰减与峰漂移、畸形 CSV、参数边界、输出与退出码）。
