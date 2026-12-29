# battery-dqdv

电池循环数据处理与 dQ/dV（增量容量）分析 Skill：输入充放电循环 CSV，输出容量、库伦效率、能量效率、dQ/dV 曲线与峰位、多循环容量衰减与峰位漂移等老化指标，可选按活性物质质量换算克容量（mAh/g）与比能量（Wh/kg）。**纯 Python 3 标准库**，无第三方依赖，可作为 CLI 使用，也可作为玻尔（Bohrium）Skill 安装给 Agent 调用。

> 定位：确定性的数值整理与增量容量辅助分析，**不替代电化学诊断、寿命评估、BMS 标定或安全认证**。

## 功能

- 输入：一个或多个循环 CSV（单循环或含循环号的多循环长表；逗号/制表符/分号；UTF-8/BOM 或 GBK），自动识别常见中英文列名，也可用 `--time-col` `--voltage-col` `--current-col` `--cycle-col` `--capacity-col` `--mode-col` 自定义。
- 容量与效率：
  - 充/放电容量（Ah）：电流梯形积分，或容量列（`mAh`/`Ah`）按分支段内累计电量总变差；
  - 库伦效率 `CE = Q_dis / Q_chg`；能量效率 `EE = E_dis / E_chg`（需电流列，按 `∫V·I dt` 梯形积分；无电流列时明确标注未计算）。
- dQ/dV 增量容量：
  - 充/放电分支分开处理，分支内带符号累计电荷 `q` 对电压 `V` 求导；
  - 先居中滑动平均（`--smooth-window`，默认 5），再按电压分箱（`--dv`，默认 0.01 V）取箱内均值后做中心差分（首尾单侧差分），避免逐点相除在电压平台/除零处的尖刺；`--dv 0` 可直接按采样点差分；
  - 峰位检测：峰位电压、峰高、突出度、半峰宽（可选/可空）；支持 `--peak-min-height`、`--peak-min-prominence`（默认 auto=高度范围 2%）、`--peak-min-distance-v`；
  - 输出曲线数组（JSON）与长表 CSV。
- 老化指标：多循环容量衰减斜率（Ah/cycle、%/cycle）、容量保持率、库伦效率斜率；主峰峰位/峰高漂移与参考峰跟踪（`--match-tolerance-v`，默认 0.05 V）。
- 克容量与比能量（可选）：给出 `--active-mass-g` 后，按 `mAh/g = Q_ah × 1000 / m`、`Wh/kg = E_wh × 1000 / m` 输出每循环充/放电比容量与比能量，并在 `aging_summary.capacity` 增加比容量序列与斜率；未给出时不计算并在 `not_evaluated` 说明。
- 输出：中文终端摘要、稳定 JSON（`schema: battery-dqdv.result.v1`）、中文 Markdown 报告、曲线 CSV；中文错误提示与明确退出码。

## 安装与运行

无需安装依赖，只需要 Python 3（建议 3.8+；本机 Windows 用 `py -3`）。

```bash
# 直接运行（在 Skill 目录内）
py -3 scripts/battery_dqdv.py references/example_cycle.csv --out-json output/example_result.json --out-md output/example_result.md --out-csv output/example_curve.csv

# 只输出 JSON
py -3 scripts/battery_dqdv.py data.csv --json --quiet

# 作为玻尔本地 Skill 使用：把整个目录复制到玻尔客户端本地 skills 目录后，在新会话中按 description 触发
```

## 快速开始

```bash
# 1) 默认参数看摘要
py -3 scripts/battery_dqdv.py data.csv

# 2) 常用参数
py -3 scripts/battery_dqdv.py data.csv \
  --smooth-window 7 --dv 0.02 --peak-min-height 0.1 --peak-min-prominence 0.05 \
  --positive charge --time-unit s --capacity-source auto \
  --out-json result.json --out-md report.md --out-csv curve.csv

# 3) 指定列名（列名不在自动识别表内时）
py -3 scripts/battery_dqdv.py data.csv \
  --time-col "Test Time(s)" --voltage-col "Voltage(V)" --current-col "Current(A)" --cycle-col "Cycle" --mode-col "Step Type"

# 4) 自测
py -3 -B -m unittest discover -s tests -p "test_*.py" -v
```

## 参数一览

| 参数 | 默认 | 说明 |
|---|---|---|
| `--time-col` / `--voltage-col` / `--current-col` / `--cycle-col` / `--capacity-col` / `--mode-col` | 自动识别 | 自定义列名 |
| `--delimiter {auto,,,;,tab}` | `auto` | CSV 分隔符 |
| `--time-unit {s,min,h}` | `s` | 时间单位 |
| `--capacity-unit {auto,Ah,mAh}` | `auto` | 容量列单位（列名含 `mah` 判为 mAh） |
| `--capacity-source {auto,current,column}` | `auto` | 容量来源；`auto` 有容量列用容量列，否则电流积分 |
| `--positive {charge,discharge}` | `charge` | 电流正方向含义 |
| `--current-deadband` | `1e-6` | 判断静置的电流死区（A） |
| `--smooth-window` | `5` | dQ/dV 滑动平均窗口（奇数，≥1；1=不平滑） |
| `--dv` | `0.01` | 电压分箱宽度（V）；`0`=按采样点直接差分 |
| `--peak-min-height` | `0.0` | 峰最小峰高（Ah/V） |
| `--peak-min-prominence` | `auto` | 峰最小突出度（Ah/V）；`auto`=该分支高度范围的 2%；显式 `0` 关闭过滤 |
| `--peak-min-distance-v` | `0.0` | 相邻峰最小电压间隔（V） |
| `--match-tolerance-v` | `0.05` | 跨循环峰位匹配容差（V） |
| `--active-mass-g` | — | 活性物质质量（g，正数）；给出后输出克容量（mAh/g）与比能量（Wh/kg） |
| `--curve {embed,none}` | `embed` | JSON 是否内嵌曲线数组 |
| `--json` | 关 | stdout 只输出 JSON |
| `--out-json` / `--out-md` / `--out-csv PATH` | — | 写 JSON / Markdown / 曲线 CSV 文件 |
| `--quiet` | 关 | 不打印人类摘要 |
| `--version` | — | 版本 |

退出码：`0` 成功；`2` 参数或输入数据错误（文件不存在/为空、缺列、非数字、时间回退、有效数据不足、参数越界等，中文错误到 stderr）；`1` 运行期错误（输出写入失败等）。

## JSON 契约（`schema: battery-dqdv.result.v1`）

顶层：`schema`、`tool`、`inputs`（`files`、`columns`、`options`）、`units`、`cycles[]`、`aging_summary`、`warnings`、`assumptions`、`not_evaluated`、`disclaimer`。

- `cycles[i]`：`id`、`source`、`cycle`、`order_index`、`specific`（未给 `--active-mass-g` 时为 `null`）、`charge`、`discharge`、`coulombic_efficiency`、`energy_efficiency`、`dqdv`（`charge`/`discharge` 各含 `status`、`peaks[]`、`curve[]`、`stats`）、`warnings`。
- `aging_summary`：`cycle_count`、`cycle_ids`、`capacity`（各指标序列、斜率、保持率）、`peak_drift.<branch>.dominant/tracks`。
- 浮点数统一 6 位小数；不可计算为 `null`；JSON 不含 `NaN`/`Infinity`。

完整字段说明与示例见 `references/input_format.md`。

## 目录结构

```
battery-dqdv/
├── SKILL.md                      # 玻尔 Skill 入口（frontmatter：name + 单行 description）
├── README.md / LICENSE / .gitignore
├── scripts/battery_dqdv.py       # 统一 CLI 与可导入函数（纯标准库）
├── references/
│   ├── methods.md                # 公式、dQ/dV 算法口径、峰位归属常见参考（非诊断结论）
│   ├── input_format.md           # CSV 约定、自动列名、参数、退出码、JSON 契约
│   ├── tuning.md                 # 参数调优与误报风险
│   └── example_cycle.csv         # 2 循环合成示例输入
├── tests/test_battery_dqdv.py    # 37 项 unittest
└── output/                       # 示例输出（example_result.json/md、example_curve.csv）
```

## 方法口径要点

- **容量**：分支段（连续同分支行）内电流梯形积分 `Q = |∫I_chg dt| / 3600`，或容量列总变差；循环容量为各段之和。
- **效率**：`CE = Q_dis/Q_chg`；`EE = E_dis/E_chg`，`E = |∫V·I_chg dt| / 3600`（仅在存在电流列时计算）。
- **dQ/dV**：平滑 `V`、`q` → 按电压分箱取均值 → 箱间中心差分（首尾单侧）；`|ΔV|` 过小记 `null`；充/放电分支分别计算，方向符号保留，负值点占比 >5% 告警。
- **峰**：严格局部极大 + 高度阈值 + 突出度阈值（默认 auto 2%），可选最小峰间距；半峰宽在 `height/2` 处线性插值，边缘未闭合为 `null`。
- **老化**：按“文件顺序 → 循环号数值升序”做 OLS 斜率；参考峰按最近电压容差匹配，≥2 个循环才输出跟踪。

详细口径见 `references/methods.md`。

## 限制与免责声明

- 容量列口径（每工步累计 / 整循环累计 / 带符号）由数据提供方决定，脚本按分支段内总变差处理，不推断口径；可用 `--capacity-source current` 对照。
- 不做温度、SOC 窗口、自放电、内阻修正，不解析循环间的温度/倍率/静置差异。
- 平滑窗口、分箱宽度、峰阈值与数据质量会显著影响峰位、峰高和半峰宽；跨样品比较须使用同一参数并注明。
- 峰位归属只给出常见文献区间参考，具体体系以文献与实验为准；本工具是**增量容量分析辅助**，不替代电化学诊断、寿命评估、BMS 标定或安全认证。

## 许可

MIT License，见 `LICENSE`。
