# STATUS — battery-dqdv

## 目标

开发并发布「电池循环数据处理与 dQ/dV 分析」Skill（规范名 `battery-dqdv`）：读取充放电循环 CSV，用纯 Python 标准库计算容量、库伦效率、能量效率、dQ/dV 曲线与峰位、多循环老化指标；交付本机安装、公开 GitHub 仓库与玻尔云端 Skill。

## 当前状态（2026-12-18）

**已完成：本地 33 项测试全绿、lint 通过、本机安装并逐文件 sha256 校验、GitHub 公开仓库已推送 `main`、玻尔云端 skill id 2587 版本 1.0.0 已发布并设为 public。**

- 工作副本：`projects/01-agent-tooling/battery-dqdv/`
- 公开仓库：<https://github.com/shen1950/battery-dqdv>（public，默认分支 `main`，远端 `git@github.com:shen1950/battery-dqdv.git`）
- 初始实现提交：`0ae8c263e960427f240102eda27348531813ae81`（`feat: add battery-dqdv skill with cycle capacity and dQ/dV analysis`）；`STATUS.md`、`output/verification.md`、`.wsbaseline.json` 在后续 `docs:` 提交入库。
- 本机安装：`<user-home>/.bohrium/skills/battery-dqdv/`（9 个文件，SKILL.md/README.md/LICENSE/scripts/references/tests，排除 `.git`、`_scratch`、`output`、`__pycache__`）；安装副本逐文件 sha256 与工作副本一致，安装副本 unittest 33 项通过、示例冒烟通过。`~/.bohrium` 为 C 盘真实目录（非 Junction），本次只新建 `skills/battery-dqdv/`。
- 玻尔云端：skillId **2587**，名称 `battery-dqdv`，版本 `1.0.0`，versionId `skillver_Ynmtip3cxbJi7xUd87mQRlca`，发布时间 `2026-12-17T19:01:41.507Z`；publish-check `publishable=true`、5 项检查全 passed、issues=[]、checksum `6fb6689bed914c94f9e5b00a2e9153ac3bb4ed77f38dfc15db11108b04614854`、8 个附件 / 147064 字节；`visibility private` → `visibility public` 均 ok。回执见 `output/cloud_publish_receipt.md` / `.json` 与 `output/bohrium/*.json`。

## 功能与参数

统一 CLI：`py -3 scripts/battery_dqdv.py <一个或多个循环 CSV> [选项]`，纯标准库。

- 列名：`--time-col` `--voltage-col` `--current-col` `--cycle-col` `--capacity-col` `--mode-col`（缺省自动识别常见中英文列名，见 `references/input_format.md`）。
- 数据口径：`--delimiter {auto,,,;,tab}`、`--time-unit {s,min,h}`、`--capacity-unit {auto,Ah,mAh}`、`--capacity-source {auto,current,column}`、`--positive {charge,discharge}`、`--current-deadband`（默认 1e-6 A）。
- dQ/dV 与峰：`--smooth-window`（奇数，默认 5）、`--dv`（默认 0.01 V，0=逐点）、`--peak-min-height`（默认 0）、`--peak-min-prominence`（默认 auto=该分支高度范围 2%；显式 0 关闭）、`--peak-min-distance-v`（默认 0）、`--match-tolerance-v`（默认 0.05 V）、`--curve {embed,none}`。
- 输出：`--json`（stdout 单行 JSON）、`--out-json`、`--out-md`、`--out-csv`、`--quiet`、`--version`。
- 退出码：0 成功；2 参数/输入数据错误（中文错误到 stderr）；1 运行期错误（写文件失败等）。
- 输出 JSON 契约 `schema: battery-dqdv.result.v1`：`tool`、`inputs`（`files`/`columns`/`options`）、`units`、`cycles[]`（`charge`/`discharge` 容量与能量、`coulombic_efficiency`、`energy_efficiency`、`dqdv.charge/discharge` 的 `status`/`peaks[]`/`curve[]`/`stats`、`warnings`）、`aging_summary`（`capacity` 序列与斜率/保持率、`peak_drift.<branch>.dominant/tracks`）、`warnings`、`assumptions`、`not_evaluated`、`disclaimer`。

## dQ/dV 算法口径

- 分支：有工步列按工步（充电/放电/静置）；无工步列按电流符号（`--positive` 指定正方向）；仅容量列时按容量变化方向（不变行沿用上一行，开头视为静置）。同分支连续行构成段，静置/未知行不参与容量、能量、dQ/dV。
- 容量：电流梯形积分 `Q=|∫I_chg dt|/3600`，各段求和；或容量列段内累计电量总变差（非单调告警）。
- 能量：`E=|∫V·I_chg dt|/3600`（需电流列）；`CE=Q_dis/Q_chg`，`EE=E_dis/E_chg`；无电流列为 null 并在 `not_evaluated` 说明。
- dQ/dV：分支内带符号累计电荷 `q`（充正放负）与电压 `V` 先做居中滑动平均，再按 `--dv` 电压分箱取均值后做中心差分（首尾单侧差分），`|ΔV|<1e-12` 的点为 null；`--dv 0` 直接对采样点差分。两分支正常情况下均给出正峰，保留电流方向约定；负值点占比 >5% 告警。
- 峰：严格局部极大 + 高度阈值 + 突出度阈值（默认 auto 2%）+ 可选最小峰距；半峰宽在 `height/2` 处线性插值，边缘未闭合为 null。
- 老化：按输入文件顺序、文件内循环号升序编号做 OLS 斜率（放电/充电容量、%/cycle、CE、保持率）；主峰取每循环最高峰；参考峰按最近电压且 ≤ 容差匹配，≥2 循环才输出跟踪。
- 仅为增量容量数值辅助，峰位归属见 `references/methods.md`（注明以具体体系文献为准），不替代电化学诊断。

## 文件清单

- `SKILL.md`：frontmatter 仅 `name` + 单行 `description`（触发/非触发边界）；正文 114 行，含工作流、参数摘要、算法口径、假设、免责声明与参考文件。
- `scripts/battery_dqdv.py`（v1.0.0，纯标准库，约 50 KB）：统一 CLI 与可导入函数（`load_file`、`analyze`、`find_peaks`、`render_markdown` 等）。
- `references/methods.md`（公式与口径、峰位归属常见参考表）、`references/input_format.md`（CSV 约定、列名别名、参数、退出码、JSON 契约、曲线 CSV）、`references/tuning.md`（调参建议与误报风险）、`references/example_cycle.csv`（2 循环合成示例，644 行）。
- `tests/test_battery_dqdv.py`：33 项标准库 unittest。
- `README.md`（中文）、`LICENSE`（MIT，署名中性 `battery-dqdv contributors`）、`.gitignore`、`.wsproject`（`keep_in_root: ["SKILL.md"]`）、`.wsbaseline.json`。
- `output/`：`example_result.json`/`example_result.md`/`example_curve.csv`、`cloud_publish_receipt.{md,json}`、`bohrium/*.json`（原始回执）、`verification.md`。
- `_scratch/2026-12-18/`：暂存包、ZIP、lint 报告、unittest 日志、GitHub 创建/推送日志（不入库）。

## 验证结果（摘要，详见 output/verification.md）

1. 单元测试：`py -3 -B -m unittest discover -s tests -p "test_*.py" -v` → **33 tests OK**（约 5.6 s，退出码 0）。
2. 合成校核：CE/EE=0.9；已知峰位 3.6 V（±0.02）、峰高 4.90（理论 5.0，±0.15）、半峰宽 0.1019 V（理论 0.099，±0.03）；4 循环衰减斜率与 -0.01 V/cycle 峰漂移均在容差内；示例 2 循环输出与预期一致。
3. lint：干净暂存包 PASS（error 0 / warn 0 / info 1，TEST001）；项目目录 PASS（error 0 / warn 2，仅 CLOUD003 `output/`、`_scratch/` 约定结构冲突；info 1 TEST001）。
4. 安装：9 文件 sha256 全一致，安装副本 unittest 33 项通过、冒烟通过。
5. 云端：ZIP sha256 `79317a24133b656288b3eb8dec271c3a0bc6d5467b96b2dea7145b6b89ad041b`（51049 字节）；`preflight→commit→draft get→publish-check→draft publish→visibility private→visibility public` 全部 ok。
6. GitHub：API 创建公开仓库成功（单次），SSH 推送 main 成功（单次）。

## 已知坑 / 限制

- `SKILL.md` 必须在项目根（玻尔按技能根目录读它），已在 `.wsproject` 登记 `keep_in_root`；不要删该登记或搬走 SKILL.md。
- 安装副本是快照：后续修改工作副本后需重新复制并读回核对 sha256。
- `output/` 与 `_scratch/` 会让工作目录 lint 报两条 CLOUD003 warn（约定结构固有冲突），上云以干净暂存包为准。
- 容量列口径无法自动推断（每工步累计/整循环累计/带符号），按分支段内总变差处理；可用 `--capacity-source current` 对照。
- 仅容量列且无能识别工步时，静置段（容量不变）会沿用上一分支，需要时请提供工步列或电流列。
- 多循环仅按输入顺序编号，不解析温度/倍率/静置差异，不做温度、SOC、自放电、内阻修正。
- dQ/dV 峰位、峰高、半峰宽受平滑窗口、分箱宽度与数据质量影响；跨样品比较需同参数。
- GitHub HTTPS 推送在本机有连接重置历史（兄弟项目经验），本次直接用 SSH 远端成功；仓库使用本地 noreply 邮箱提交，未写全局 git 配置。
- 玻尔服务端 `scixVisible=false`、`certified=false`：CLI 无单独送审/展示开关。

## 待用户事项

1. 玻尔网页端确认 `battery-dqdv` 的公开展示（`scixVisible`）与认证状态；云端 `visibility public` 已 ok。
2. 在本机玻尔客户端新开一轮对话实测 Skill 自动发现与触发（客户端通常需重启或下一轮才重新扫描）。
3. 用真实电池循环数据核对容量列口径（每工步/整循环、单位 Ah/mAh）与电流正方向（`--positive`），必要时用 `--capacity-source current` 对照后决定是否重发云端版本。
4. 如冒烟 BMS 控制算法、电化学机理归因或安全认证场景，请明确这些不在本 Skill 范围，由使用者结合实验与文献判断。

## 下一步

1. 用真实数据集（多循环、含静置与工步列）跑一遍并检查 `warnings`、负 dQ/dV 占比与峰位漂移，按需调 `--smooth-window`/`--dv`/`--peak-min-prominence`。
2. 若需要把结果接入预览小组件，可直接消费 `battery-dqdv.result.v1` 的 `cycles[].dqdv.*.peaks` 与 `curve`（`--curve embed`）或 `aging_summary`。

## 2026-12-29 优化迭代（v1.1.0）

### 新增：`--active-mass-g` 克容量与比能量

- 参数：`--active-mass-g <g>`（活性物质质量，正数；非正/非有限返回退出码 2）。
- 计算：每循环输出 `cycles[i].specific`：`active_mass_g`、`charge_capacity_mah_per_g`、`discharge_capacity_mah_per_g`、`charge_energy_wh_per_kg`、`discharge_energy_wh_per_kg`（`mAh/g = Q_ah×1000/m`，`Wh/kg = E_wh×1000/m`；无电流列时能量项 `null`；无分支容量时对应比容量 `null`）；未给质量时 `specific = null` 并在 `not_evaluated` 注明“未提供 --active-mass-g”。
- 老化扩展：给出质量时 `aging_summary.capacity` 增加 `active_mass_g`、`specific_discharge_capacity_series_mah_per_g`、`specific_discharge_capacity_slope_mah_per_g_per_cycle`。
- 输出：`units` 增加 `specific_capacity`（mAh/g）、`specific_energy`（Wh/kg）、`specific_capacity_slope`（(mAh/g)/cycle）；Markdown 报告在给出质量时新增“克容量与比能量”表；终端摘要增加比容量/比能量行；schema 仍为 `battery-dqdv.result.v1`（仅新增可选字段，向后兼容）。
- 口径与文档：`references/methods.md` 新增 3.1 节（公式与质量口径由使用者给出，不推断集流体/隔膜/涂覆面）；`references/input_format.md` 参数表、JSON 契约示例与字段说明更新；`README.md` 功能/参数表/JSON 契约/测试数更新；`SKILL.md` description 增加“算克容量/比容量/比能量”触发词与参数/口径/限制更新。
- 测试：新增 4 项（`TestSpecificCapacity`：换算值、Markdown/摘要、未给质量时 `not_evaluated`、非法质量退出码 2）；总数 33 → **37**，`py -3 -B -m unittest discover -s tests -p "test_*.py"` 全部通过（约 10.5 s）。
- 示例输出已按 1.1.0 重新生成：`output/example_result.json` / `.md` / `example_curve.csv`。
- 未验证/边界：仅合成数据验证换算；活性物质质量口径（单/双面、扣电/软包）需按实验记录；云端版本仍为 v1.0.0（本次未重新发布）。
