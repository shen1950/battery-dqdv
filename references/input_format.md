# 输入 CSV 约定、命令行与 JSON 契约（battery-dqdv）

## 1. CSV 约定

- 分隔符：逗号（默认）、制表符、分号；`--delimiter auto`（默认）按表头行自动检测。
- 编码：UTF-8（可带 BOM）；解码失败时回退 GBK/GB18030 并输出告警；含 NUL 字节直接报错。
- 第一非空行为表头；列名大小写不敏感，自动识别时忽略空格、下划线、括号。重复列名会自动重命名并告警。
- 支持两种组织方式：
  - **单循环**：一个文件就是一个循环，可无循环号列（视为循环 `1`）；
  - **长表 / 多循环**：同一文件用循环号列区分多个循环（如 `cycle` 列），一个循环内按行顺序包含充电段、静置段、放电段等；
  - 多个文件可以同时传给 CLI，循环按“文件顺序 → 文件内循环号数值升序”排列。
- 缺省值处理：任一必需数值列为空 / `NaN` / `NA` / `-` 的行会被跳过并计数告警；非数字文本（如 `abc`）直接报错（退出码 2，带行号与列名）。
- 时间列：同一循环内必须单调不减，时间回退报错（退出码 2）。
- 每个循环至少 3 行有效数据，否则报错。

## 2. 自动识别的列名（可用显式参数覆盖）

| 角色 | 参数 | 常见列名（忽略大小写/空格/下划线/括号） | 是否必需 |
|---|---|---|---|
| 时间 | `--time-col` | `time`, `time_s`, `time(s)`, `time_min`, `t`, `timestamp`, `test_time`, `total_time`, `时间`, `时间(s)`, `测试时间`, `总时间` | 必需 |
| 电压 | `--voltage-col` | `voltage`, `voltage_v`, `voltage(v)`, `volt`, `v`, `电压`, `电压(v)` | 必需 |
| 电流 | `--current-col` | `current`, `current_a`, `current(a)`, `curr`, `i`, `电流`, `电流(a)` | 与容量列至少其一 |
| 循环号 | `--cycle-col` | `cycle`, `cycle_id`, `cycle_index`, `cycle_no`, `循环`, `循环号`, `循环序号` | 可选 |
| 容量/电量 | `--capacity-col` | `capacity`, `capacity_ah`, `capacity_mah`, `charge_capacity`, `discharge_capacity`, `容量`, `充放电容量`, `充放电电量`, `电量` | 与电流列至少其一 |
| 工步/状态 | `--mode-col` | `mode`, `step`, `step_type`, `state`, `operation`, `工步`, `工步类型`, `状态`, `充放电` | 可选 |

显式参数找不到对应列时报错（退出码 2）并列出可用列名。

## 3. 单位约定

| 量 | 单位 | 说明 |
|---|---|---|
| 时间 | s（默认） | `--time-unit min / h` 可改 |
| 电压 | V | 不做换算 |
| 电流 | A | 不做换算 |
| 容量列 | Ah（默认） | `--capacity-unit auto`：列名含 `mah` 判为 mAh；`--capacity-unit mAh` 强制 mAh |
| 输出容量/能量 | Ah / Wh | 统一换算后的结果 |

## 4. 分支判定

- 有工步列时：值含 `discharge` / `放电` → 放电；含 `charge` / `充电` → 充电；含 `rest` / `静置` / `搁置` / `pause` / `idle` / `ocv` / `休眠` → 静置；含“充放电”或其它无法识别 → 未知（不参与容量/能量/dQ/dV，并告警）。
- 无工步列且有电流列时：`I_chg = I × (+1 或 -1)`；`I_chg > --current-deadband`（默认 1e-6 A）为充电，`< -deadband` 为放电，其余为静置。
- 无工步列且仅有容量列时：按相邻容量变化方向判定；容量不变的行沿用上一行分支，开头的容量不变行视为静置。使用 `--positive discharge` 可反转正方向约定。
- 每个循环内，同分支的连续行构成一个分支段（run）；静置/未知行或分支切换会断开。容量、能量对段求和。

## 5. 命令行参数

```
py -3 scripts/battery_dqdv.py <csv> [<csv> ...] [选项]
```

| 参数 | 默认 | 说明 |
|---|---|---|
| `csv` | — | 一个或多个循环 CSV 文件 |
| `--time-col` / `--voltage-col` / `--current-col` / `--cycle-col` / `--capacity-col` / `--mode-col` | 自动 | 自定义列名 |
| `--delimiter {auto,,,;,tab}` | `auto` | CSV 分隔符 |
| `--time-unit {s,min,h}` | `s` | 时间列单位 |
| `--capacity-unit {auto,Ah,mAh}` | `auto` | 容量列单位 |
| `--capacity-source {auto,current,column}` | `auto` | 容量来源；`auto` 有容量列用容量列，否则电流积分 |
| `--positive {charge,discharge}` | `charge` | 电流正方向含义 |
| `--current-deadband` | `1e-6` | 电流死区（A） |
| `--smooth-window` | `5` | 滑动平均窗口点数（奇数，≥1；1=不平滑） |
| `--dv` | `0.01` | 电压分箱宽度（V）；`0`=按采样点直接差分 |
| `--peak-min-height` | `0.0` | 峰最小峰高（Ah/V） |
| `--peak-min-prominence` | `auto` | 峰最小突出度（Ah/V）；`auto`=该分支高度范围的 2%；显式 `0` 关闭过滤 |
| `--peak-min-distance-v` | `0.0` | 相邻峰最小电压间隔（V）；0=不抑制 |
| `--match-tolerance-v` | `0.05` | 跨循环峰位匹配容差（V） |
| `--active-mass-g` | — | 活性物质质量（g，正数，可选）；给出后输出克容量（mAh/g）与比能量（Wh/kg） |
| `--curve {embed,none}` | `embed` | JSON 是否内嵌 dQ/dV 曲线数组 |
| `--json` | 关 | 向 stdout 输出完整 JSON（不混入人类摘要） |
| `--out-json PATH` | — | 写 JSON 文件 |
| `--out-md PATH` | — | 写中文 Markdown 报告 |
| `--out-csv PATH` | — | 写 dQ/dV 曲线点长表 CSV |
| `--quiet` | 关 | 不打印人类摘要（不影响 `--json` 与文件输出） |
| `--version` | — | 打印版本 |
| `-h/--help` | — | 帮助 |

## 6. 退出码

| 退出码 | 含义 |
|---|---|
| 0 | 成功（含 `--help`、`--version`） |
| 2 | 参数或输入数据错误：文件不存在/为空、缺列、非数字、时间回退、有效行不足、参数越界、无法识别的命令行参数等（中文错误到 stderr） |
| 1 | 运行期错误：输出文件写入失败、JSON 序列化遇到非有限数值等 |

## 7. JSON 契约（`schema: "battery-dqdv.result.v1"`）

```json
{
  "schema": "battery-dqdv.result.v1",
  "tool": {"name": "battery-dqdv", "version": "1.1.0"},
  "inputs": {
    "files": [
      {"file": "a.csv", "columns": {"time": "time_s", "voltage": "voltage_v", "current": "current_a",
       "cycle": null, "capacity": null, "mode": null},
       "has_current": true, "has_capacity": false, "capacity_source": "current",
       "skipped_rows": 0, "cycle_count": 1}
    ],
    "columns": {"time": "time_s", "voltage": "voltage_v", "current": "current_a",
                "cycle": null, "capacity": null, "mode": null},
    "options": {"time_unit": "s", "capacity_unit": "auto", "capacity_source": "auto",
                "positive": "charge", "current_deadband_a": 1e-06, "smooth_window": 5,
                "dv": 0.01, "peak_min_height": 0.0, "peak_min_prominence": null,
                "peak_min_distance_v": 0.0, "match_tolerance_v": 0.05, "curve": "embed",
                "active_mass_g": null}
  },
  "units": {"time": "s", "voltage": "V", "current": "A", "capacity": "Ah", "energy": "Wh",
            "efficiency": "1", "dqdv": "Ah/V", "peak_height": "Ah/V", "prominence": "Ah/V",
            "fwhm": "V", "capacity_slope": "Ah/cycle", "capacity_slope_pct": "%/cycle",
            "peak_slope": "V/cycle", "peak_height_slope": "(Ah/V)/cycle",
            "capacity_retention": "%", "specific_capacity": "mAh/g",
            "specific_energy": "Wh/kg", "specific_capacity_slope": "(mAh/g)/cycle"},
  "cycles": [
    {
      "id": "a.csv#1", "source": "a.csv", "cycle": "1", "order_index": 0,
      "specific": {"active_mass_g": 0.01, "charge_capacity_mah_per_g": 100000.0,
                   "discharge_capacity_mah_per_g": 90000.0,
                   "charge_energy_wh_per_kg": 360000.0, "discharge_energy_wh_per_kg": 324000.0},
      "charge": {"capacity_ah": 1.0, "energy_wh": 3.6, "n_points": 61, "n_runs": 1,
                 "voltage_min": 3.0, "voltage_max": 4.2},
      "discharge": {"capacity_ah": 0.9, "energy_wh": 3.24, "n_points": 61, "n_runs": 1,
                    "voltage_min": 3.0, "voltage_max": 4.2},
      "coulombic_efficiency": 0.9,
      "energy_efficiency": 0.9,
      "dqdv": {
        "charge": {
          "status": "ok",
          "peaks": [{"v": 3.6, "height": 4.9, "prominence": 3.9, "fwhm_v": 0.1, "index": 60}],
          "curve": [{"v": 3.01, "dqdv": 1.0, "q": 0.01, "n": 2}],
          "stats": {"n_points": 61, "n_runs": 1, "n_curve_points": 121,
                    "n_negative_dqdv": 0, "voltage_min": 3.0, "voltage_max": 4.2,
                    "capacity_ah": 1.0, "energy_wh": 3.6,
                    "peak_min_prominence_used": 0.08, "peak_min_prominence_mode": "auto"}
        },
        "discharge": {"status": "ok", "peaks": [], "curve": [], "stats": {}}
      },
      "warnings": []
    }
  ],
  "aging_summary": {
    "cycle_count": 2,
    "cycle_ids": ["a.csv#1", "a.csv#2"],
    "capacity": {
      "charge_ah": [1.0, 0.98],
      "discharge_ah": [0.9, 0.88],
      "coulombic_efficiency": [0.9, 0.898],
      "energy_efficiency": [0.9, 0.895],
      "charge_capacity_slope_ah_per_cycle": -0.02,
      "discharge_capacity_slope_ah_per_cycle": -0.02,
      "discharge_capacity_slope_pct_per_cycle": -2.22,
      "coulombic_efficiency_slope_per_cycle": -0.002,
      "capacity_retention_pct": 97.78
    },
    "peak_drift": {
      "charge": {
        "dominant": {"points": [{"order_index": 0, "cycle_id": "a.csv#1", "cycle": "1",
                                 "v": 3.6, "height": 4.9}],
                     "drift_v": null, "slope_v_per_cycle": null, "slope_height_per_cycle": null},
        "tracks": [{"ref_v": 3.6, "matched_cycles": 2, "points": [],
                    "drift_v": -0.02, "slope_v_per_cycle": -0.02,
                    "slope_height_per_cycle": -0.1}]
      },
      "discharge": {"dominant": {}, "tracks": []}
    }
  },
  "warnings": [],
  "assumptions": ["..."],
  "not_evaluated": ["..."],
  "disclaimer": "..."
}
```

字段说明：

- 所有浮点数四舍五入到 6 位小数；`null` 表示不可计算（如缺分支、单循环斜率）。JSON 用 `allow_nan=False` 输出，不会出现 `NaN`/`Infinity`。
- `dqdv.<branch>.status` 取值：`ok`（有峰）、`no_peaks`（有曲线无峰）、`insufficient_points`（有效曲线点 < 3）、`no_data`（该分支无数据）。
- `curve`：当 `--curve none` 时为 `null`，否则只包含 `dqdv != null` 的点，按电压升序；`q` 为带符号累计电荷（Ah），`n` 为分箱内采样点数（`--dv 0` 时为 1）。
- 峰对象：`v`（V）、`height`（Ah/V）、`prominence`（Ah/V）、`fwhm_v`（V，可为 null）、`index`（在曲线数组中的索引）。
- `aging_summary.capacity` 各序列按 `cycles` 顺序与 `cycles` 一一对应（不可计算的效率为 `null`）。
- `peak_drift.<branch>.dominant.points` 只列出检出峰的循环；`tracks` 只列出匹配到 ≥2 个循环的参考峰。
- `warnings` 是文件级/全局告警；每个循环的告警在 `cycles[i].warnings`。
- `specific`：仅当给出 `--active-mass-g` 时为对象，否则为 `null`；字段为 `active_mass_g`（g）、`charge_capacity_mah_per_g`、`discharge_capacity_mah_per_g`、`charge_energy_wh_per_kg`、`discharge_energy_wh_per_kg`（无电流列时能量相关字段为 `null`）。此时 `aging_summary.capacity` 另含 `active_mass_g`、`specific_discharge_capacity_series_mah_per_g` 与 `specific_discharge_capacity_slope_mah_per_g_per_cycle`。

## 8. 曲线 CSV（`--out-csv`）

列：`source,cycle_id,cycle,branch,v,dqdv_ah_per_v,q_ah,bin_count`；每行一个有效 dQ/dV 曲线点，UTF-8，`dqdv_ah_per_v` 为空表示该点导数为 `null`（被剔除的点不会出现）。
