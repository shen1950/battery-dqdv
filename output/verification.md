# 验证记录 — battery-dqdv（2026-12-18）

## 1. 单元测试

命令：`py -3 -B -m unittest discover -s tests -p "test_*.py" -v`（工作副本；原始日志 `_scratch/2026-12-18/unittest.log`，不入库）

结果：**33 项全部通过**（约 5.6 s，退出码 0）。

| 测试组 | 用例 | 覆盖点 |
|---|---|---|
| TestBasicCapacityEfficiency（9） | `test_current_integration_capacity_and_efficiencies` | 充电 2 A×1800 s=1.0 Ah、放电 1.8 A×1800 s=0.9 Ah、CE=0.9、EE=0.9（能量 3.6/3.24 Wh）、JSON 顶层契约键 |
| | `test_capacity_column_mAh_and_no_current` | 容量列 mAh→Ah、库伦效率、无电流时能量/EE 为 null 且 `not_evaluated` 注明 |
| | `test_capacity_column_preferred_over_current_by_default` | auto 优先容量列；`--capacity-source current` 改走电流积分 |
| | `test_time_unit_min` | `--time-unit min` 换算 |
| | `test_positive_discharge_convention` | `--positive discharge` 反转电流约定 |
| | `test_mode_column_with_rest_rows` | 中文工步列（充电/静置/放电/rest），静置行剔除 |
| | `test_charge_only_cycle_has_null_efficiencies` | 缺放电分支时 CE/EE 为 null、放电 dQ/dV `no_data`、告警 |
| | `test_tab_delimiter_and_gbk_fallback` | 制表符自动识别、GBK 回退解码并告警 |
| | `test_multi_file_order_and_aging` | 多文件循环编号、跨文件衰减斜率与保持率 |
| TestDqdvPeakDetection（7） | `test_known_peak_position_height_and_fwhm` | 合成 dQ/dV=1+4·exp(-((V-3.6)/0.05)²)：充/放电峰位 3.6 V（±0.02）、峰高 5.0（±0.15）、半峰宽 ≈0.099 V（±0.03）、突出度>1 |
| | `test_smoothing_and_dv_variants_keep_peak` | `--smooth-window 9 --dv 0.02` 与 `--dv 0` 仍检出峰 |
| | `test_default_prominence_filters_noise_peaks` | 默认 auto 突出度只留主峰；显式 `0` 列出基线小峰 |
| | `test_peak_min_height_filter` | 高阈值过滤后 `no_peaks` |
| | `test_curve_none_keeps_peaks` | `--curve none` 曲线为 null、峰与点数保留 |
| | `test_multi_cycle_fade_and_peak_drift` | 4 循环：放电容量斜率、%/cycle、保持率、主峰 3.60→3.57 V、斜率 -0.01 V/cycle、drift -0.03 V、跟踪记录 |
| | `test_single_cycle_aging_is_null` | 单循环斜率/漂移为 null |
| TestErrorsAndBoundaries（11） | 缺文件、空文件、仅表头、缺电压列、缺电流且缺容量列、非数字（带行号）、时间回退、行数不足、显式列不存在、8 类参数越界/非法（窗口 0/偶数、dv<0、峰高/突出度/峰距/匹配容差/死区为负）、未知工步告警、空值行跳过 | 全部退出码 2 + 中文错误；可继续的输入告警并正常输出 |
| TestOutputsAndExitCodes（6） | `--help`/`--version`、`--out-json/md/csv` + `--quiet`、`--json` 单行 JSON、写文件失败退出码 1、项目外 cwd 运行 | 文件格式、CSV 表头、MD 含 dQ/dV/老化指标/免责声明、JSON 无 NaN/Infinity |

## 2. scix-skill-lint 体检

| 对象 | 结果 | 说明 |
|---|---|---|
| 干净上云暂存包 `_scratch/2026-12-18/cloud-stage/battery-dqdv`（9 文件） | **PASS，error 0 / warn 0 / info 1**（`--fail-on warn --run-tests`，退出码 0） | 唯一 info 为 TEST001（发现测试文件，已实际运行通过）；报告 `_scratch/2026-12-18/lint-reports/battery-dqdv.lint.md` |
| 工作项目目录 | **PASS，error 0 / warn 2 / info 1**（`--fail-on error --run-tests`，退出码 0） | 2 条 warn 均为 CLOUD003（`output/`、`_scratch/` 是工作区规定目录，打包时不进云端包）；脚本编译/--help 均 ok；frontmatter 仅 `name`+单行 `description`；正文 114 行 |

暂存 ZIP：`_scratch/2026-12-18/battery-dqdv.zip`，51,049 字节，sha256 `79317a24133b656288b3eb8dec271c3a0bc6d5467b96b2dea7145b6b89ad041b`，zip 内顶层目录 `battery-dqdv/`（含 SKILL.md、README.md、LICENSE、scripts/、references/、tests/）。

## 3. 示例输出（output/）

`py -3 -B scripts/battery_dqdv.py references/example_cycle.csv --out-json output/example_result.json --out-md output/example_result.md --out-csv output/example_curve.csv` → 退出码 0，告警 0：

- 循环 1：Q_chg=1.5545 Ah，Q_dis=1.5545 Ah，CE=1.0000，EE=1.0000，充/放电主峰 3.6039 V（峰高 4.8978 Ah/V，半峰宽 0.1014 V）；
- 循环 2：Q_chg=1.5305 Ah，Q_dis=1.5305 Ah，CE=1.0000，主峰 3.5840 V（峰高 4.8789 Ah/V）；
- 老化：放电容量斜率 -0.024000 Ah/cycle（-1.5439 %/cycle），保持率 98.456 %，主峰 ΔV=-0.0200 V（斜率 -0.019951 V/cycle）。

## 4. 本机安装（玻尔客户端技能目录）

- `~/.bohrium` 经 `os.lstat` 检查 `st_file_attributes=0x10`、`ReparsePoint=False`：是 C 盘真实目录（非 Junction，既有事实）；本次只新建 `skills/battery-dqdv/`，未改动其他 Skill 或目录。
- 安装 9 个文件（SKILL.md、README.md、LICENSE、scripts/、references/、tests/，排除 `.git`、`_scratch`、`output`、`__pycache__`），逐文件 sha256 与工作副本一致：

| 文件 | sha256 前 16 位 | 字节 |
|---|---|---|
| SKILL.md | 584f9c3787d97506 | 11520 |
| README.md | d8d36b578eef30ad | 8207 |
| LICENSE | 33657aff573f5194 | 1082 |
| scripts/battery_dqdv.py | a5da41ccf33ce06c | 50515 |
| references/methods.md | 1362f0059766b735 | 8831 |
| references/input_format.md | 6d7343ddb9283a94 | 10577 |
| references/tuning.md | e66b6357603a546f | 5580 |
| references/example_cycle.csv | ed86a77a811702fb | 24576 |
| tests/test_battery_dqdv.py | 20a6c8a391f59636 | 26176 |

- 从项目外工作目录（`_scratch/2026-12-18`）运行安装副本脚本分析安装副本示例 CSV → 退出码 0，`schema=battery-dqdv.result.v1`，2 循环，首峰 3.603912 V；
- 安装副本测试：`py -3 -B -m unittest discover -s <user-home>/.bohrium/skills/battery-dqdv/tests` → 33 tests OK。

## 5. 玻尔云端发布

见 `output/cloud_publish_receipt.md` 与 `output/cloud_publish_receipt.json`，原始回执在 `output/bohrium/`。

- 查重：`bohr skills search --query battery-dqdv` 0 条；`--query "dQ/dV"` 0 条；`bohr skills list` 共 773 项无 battery-dqdv / dqdv / dQ/dV / 增量容量 命中（仅两条与锂电池材料库/其它无关库相关，不撞名）。
- 链路：`preflight` → `commit --action create --yes` → skillId **2587**，draftRevision 1 → `draft get`（8 个附件）→ `publish-check`（publishable=true，5 项检查全 passed，issues=[]，checksum `6fb6689bed914c94f9e5b00a2e9153ac3bb4ed77f38dfc15db11108b04614854`，147064 字节）→ `draft publish`（versionId `skillver_Ynmtip3cxbJi7xUd87mQRlca`，版本 1.0.0，发布时间 `2026-12-17T19:01:41.507Z`）→ `visibility private` ok → `visibility public` ok。
- `detail`：`scixVisible=false`、`certified=false`、`currentPublishedVersionId=skillver_Ynmtip3cxbJi7xUd87mQRlca`；`versions list` 共 1 条。

## 6. GitHub

- 公开仓库：<https://github.com/shen1950/battery-dqdv>（public，默认分支 `main`，远端 `git@github.com:shen1950/battery-dqdv.git`）。
- 用本机 git 凭据经 GitHub API `POST /user/repos` 创建（单次成功，token 未打印）；SSH 推送 main 一次成功（未用 HTTPS，避免已知的连接重置）。
- 初始提交 `0ae8c263e960427f240102eda27348531813ae81`：`feat: add battery-dqdv skill with cycle capacity and dQ/dV analysis`。本 `STATUS.md`、`output/verification.md` 与 `.wsbaseline.json` 在后续 `docs:` 提交入库。
