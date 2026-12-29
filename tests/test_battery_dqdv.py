#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""battery-dqdv 标准库 unittest 测试。

覆盖：合成已知容量/效率、已知 dQ/dV 峰位、多循环衰减与峰漂移、空/缺列/畸形 CSV、
参数边界、JSON/CSV/MD 输出与退出码。
"""
from __future__ import annotations

import csv
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPT = SKILL_DIR / "scripts" / "battery_dqdv.py"


def run_cli(args, cwd=None):
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT)] + [str(a) for a in args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(cwd or SKILL_DIR),
        timeout=60,
    )
    return proc


def write_csv(path: Path, header, rows, encoding="utf-8", delimiter=","):
    with path.open("w", encoding=encoding, newline="") as fh:
        w = csv.writer(fh, delimiter=delimiter)
        w.writerow(header)
        w.writerows(rows)


def make_basic_rows():
    """充电 2 A × 1800 s = 1.0 Ah（3.0→4.2 V），放电 -1.8 A × 1800 s = 0.9 Ah（4.2→3.0 V）。"""
    rows = []
    t = 0.0
    for k in range(61):
        frac = k / 60.0
        rows.append([t, 3.0 + 1.2 * frac, 2.0])
        t += 30.0
    t = 1800.0
    for k in range(61):
        frac = k / 60.0
        rows.append([t, 4.2 - 1.2 * frac, -1.8])
        t += 30.0
    return rows


def _interp(xs, ys, x):
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    lo, hi = 0, len(xs) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if xs[mid] <= x:
            lo = mid
        else:
            hi = mid
    span = xs[hi] - xs[lo]
    if span == 0:
        return ys[lo]
    return ys[lo] + (ys[hi] - ys[lo]) * (x - xs[lo]) / span


def make_ica_rows(v_peak=3.6, baseline=1.0, amp=4.0, sigma=0.05,
                  v_start=3.0, v_end=4.2, n_points=241, include_discharge=True,
                  mode_col=False, cycle_no=None):
    """构造 dQ/dV(V) = baseline + amp*exp(-((V-v_peak)/sigma)^2) 的充放电曲线。

    通过 dQ/dV 积分得到 Q(V)，再按等容量间隔反演 V(Q) 生成规整采样点。
    """
    n_grid = 2400
    dv_g = (v_end - v_start) / n_grid
    v_grid = [v_start + i * dv_g for i in range(n_grid + 1)]
    f = [baseline + amp * math.exp(-((v - v_peak) / sigma) ** 2) for v in v_grid]
    q_grid = [0.0]
    for i in range(1, len(v_grid)):
        q_grid.append(q_grid[-1] + 0.5 * (f[i] + f[i - 1]) * (v_grid[i] - v_grid[i - 1]))
    q_total = q_grid[-1]
    q_samples = [q_total * k / (n_points - 1) for k in range(n_points)]
    v_charge = [_interp(q_grid, v_grid, q) for q in q_samples]
    rows = []
    if mode_col:
        head = [cycle_no if cycle_no is not None else 1]
    else:
        head = []
    t = 0.0
    dt = q_total / (n_points - 1) * 3600.0  # 1 A 充电，容量 Ah → 秒
    for k in range(n_points):
        rows.append(head + [t, v_charge[k], 1.0] + (["charge"] if mode_col else []))
        t += dt
    if include_discharge:
        t = 0.0
        for k in range(n_points - 1, -1, -1):
            rows.append(head + [t + 1e6, v_charge[k], -1.0] + (["discharge"] if mode_col else []))
            t += dt
    return rows, q_total, v_charge


class TestBasicCapacityEfficiency(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_current_integration_capacity_and_efficiencies(self):
        csv_path = self.dir / "basic.csv"
        write_csv(csv_path, ["time_s", "voltage_v", "current_a"], make_basic_rows())
        proc = run_cli([csv_path, "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["schema"], "battery-dqdv.result.v1")
        self.assertEqual(len(data["cycles"]), 1)
        c = data["cycles"][0]
        self.assertAlmostEqual(c["charge"]["capacity_ah"], 1.0, places=4)
        self.assertAlmostEqual(c["discharge"]["capacity_ah"], 0.9, places=4)
        self.assertAlmostEqual(c["coulombic_efficiency"], 0.9, places=4)
        self.assertAlmostEqual(c["energy_efficiency"], 0.9, places=2)
        self.assertAlmostEqual(c["charge"]["energy_wh"], 3.6, places=2)
        self.assertAlmostEqual(c["discharge"]["energy_wh"], 3.24, places=2)
        self.assertEqual(c["id"], "basic.csv#1")
        self.assertIn("charge", c["dqdv"])
        self.assertIn("discharge", c["dqdv"])
        # 必须字段齐全
        for key in ("schema", "inputs", "units", "cycles", "aging_summary",
                    "warnings", "assumptions", "not_evaluated", "disclaimer"):
            self.assertIn(key, data)
        for key in ("columns", "options"):
            self.assertIn(key, data["inputs"])
        self.assertEqual(data["units"]["capacity"], "Ah")
        self.assertEqual(data["units"]["dqdv"], "Ah/V")
        # 历史兼容：inputs.files 为列表
        self.assertIsInstance(data["inputs"]["files"], list)

    def test_capacity_column_mAh_and_no_current(self):
        rows = []
        t = 0.0
        for k in range(21):
            rows.append([t, 3.0 + 1.2 * k / 20.0, 1000.0 * k / 20.0])
            t += 60.0
        for k in range(21):
            rows.append([t, 4.2 - 1.2 * k / 20.0, 1000.0 - 900.0 * k / 20.0])
            t += 60.0
        csv_path = self.dir / "capcol.csv"
        write_csv(csv_path, ["time_s", "voltage_v", "capacity_mAh"], rows)
        proc = run_cli([csv_path, "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        c = data["cycles"][0]
        self.assertAlmostEqual(c["charge"]["capacity_ah"], 1.0, places=4)
        self.assertAlmostEqual(c["discharge"]["capacity_ah"], 0.9, places=4)
        self.assertAlmostEqual(c["coulombic_efficiency"], 0.9, places=4)
        self.assertIsNone(c["energy_efficiency"])
        self.assertIsNone(c["charge"]["energy_wh"])
        joined = " ".join(data["not_evaluated"])
        self.assertIn("电流", joined)
        self.assertEqual(data["inputs"]["files"][0]["capacity_source"], "column")

    def test_capacity_column_preferred_over_current_by_default(self):
        rows = []
        t = 0.0
        for k in range(11):
            rows.append([t, 3.0 + 0.1 * k, 1.0, 0.05 * k])
            t += 100.0
        for k in range(11):
            rows.append([t, 4.0 - 0.1 * k, -1.0, 0.5 - 0.04 * k])
            t += 100.0
        csv_path = self.dir / "both.csv"
        write_csv(csv_path, ["time", "voltage", "current", "capacity_ah"], rows)
        proc = run_cli([csv_path, "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        c = data["cycles"][0]
        self.assertAlmostEqual(c["charge"]["capacity_ah"], 0.5, places=4)
        self.assertAlmostEqual(c["discharge"]["capacity_ah"], 0.4, places=4)
        # 强制用电流积分：1 A × 1000 s = 0.27778 Ah
        proc2 = run_cli([csv_path, "--json", "--capacity-source", "current"])
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        c2 = json.loads(proc2.stdout)["cycles"][0]
        self.assertAlmostEqual(c2["charge"]["capacity_ah"], 1000.0 / 3600.0, places=4)

    def test_time_unit_min(self):
        rows = [[r[0] / 60.0, r[1], r[2]] for r in make_basic_rows()]
        csv_path = self.dir / "minutes.csv"
        write_csv(csv_path, ["time_min", "voltage_v", "current_a"], rows)
        proc = run_cli([csv_path, "--json", "--time-unit", "min"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        c = json.loads(proc.stdout)["cycles"][0]
        self.assertAlmostEqual(c["charge"]["capacity_ah"], 1.0, places=4)
        self.assertAlmostEqual(c["discharge"]["capacity_ah"], 0.9, places=4)

    def test_positive_discharge_convention(self):
        rows = []
        for r in make_basic_rows():
            rows.append([r[0], r[1], -r[2]])
        csv_path = self.dir / "rev.csv"
        write_csv(csv_path, ["time_s", "voltage_v", "current_a"], rows)
        proc = run_cli([csv_path, "--json", "--positive", "discharge"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        c = json.loads(proc.stdout)["cycles"][0]
        self.assertAlmostEqual(c["charge"]["capacity_ah"], 1.0, places=4)
        self.assertAlmostEqual(c["discharge"]["capacity_ah"], 0.9, places=4)
        self.assertAlmostEqual(c["coulombic_efficiency"], 0.9, places=4)

    def test_mode_column_with_rest_rows(self):
        rows = []
        t = 0.0
        for k in range(31):
            rows.append([t, 3.0 + 1.2 * k / 30.0, 2.0, "充电"])
            t += 60.0
        for k in range(11):
            rows.append([t, 4.2, 0.0, "静置"])
            t += 60.0
        for k in range(31):
            rows.append([t, 4.2 - 1.2 * k / 30.0, -1.8, "放电"])
            t += 60.0
        for k in range(11):
            rows.append([t, 3.0, 0.0, "rest"])
            t += 60.0
        csv_path = self.dir / "mode.csv"
        write_csv(csv_path, ["时间", "电压", "电流", "工步"], rows)
        proc = run_cli([csv_path, "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        c = json.loads(proc.stdout)["cycles"][0]
        self.assertAlmostEqual(c["charge"]["capacity_ah"], 1.0, places=4)
        self.assertAlmostEqual(c["discharge"]["capacity_ah"], 0.9, places=4)
        self.assertEqual(c["charge"]["n_runs"], 1)
        self.assertEqual(c["discharge"]["n_runs"], 1)
        self.assertAlmostEqual(c["coulombic_efficiency"], 0.9, places=4)

    def test_charge_only_cycle_has_null_efficiencies(self):
        rows = [[r[0], r[1], r[2]] for r in make_basic_rows() if r[2] > 0]
        csv_path = self.dir / "chargeonly.csv"
        write_csv(csv_path, ["time_s", "voltage_v", "current_a"], rows)
        proc = run_cli([csv_path, "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        c = json.loads(proc.stdout)["cycles"][0]
        self.assertIsNone(c["coulombic_efficiency"])
        self.assertIsNone(c["energy_efficiency"])
        self.assertEqual(c["dqdv"]["discharge"]["status"], "no_data")
        self.assertTrue(any("放电" in w for w in c["warnings"]))

    def test_tab_delimiter_and_gbk_fallback(self):
        rows = make_basic_rows()
        tab_path = self.dir / "tab.csv"
        write_csv(tab_path, ["time_s", "voltage_v", "current_a"], rows, delimiter="\t")
        proc = run_cli([tab_path, "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertAlmostEqual(json.loads(proc.stdout)["cycles"][0]["charge"]["capacity_ah"], 1.0, places=4)

        gbk_path = self.dir / "gbk.csv"
        write_csv(gbk_path, ["时间", "电压", "电流"], rows, encoding="gbk")
        proc2 = run_cli([gbk_path, "--json"])
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        data = json.loads(proc2.stdout)
        self.assertAlmostEqual(data["cycles"][0]["charge"]["capacity_ah"], 1.0, places=4)
        self.assertTrue(any("GBK" in w or "UTF-8" in w for w in data["warnings"]))

    def test_multi_file_order_and_aging(self):
        rows_a = [[r[0], r[1], r[2] * 1.0] for r in make_basic_rows()]
        rows_b = [[r[0], r[1], r[2] * 0.98] for r in make_basic_rows()]
        pa = self.dir / "a.csv"
        pb = self.dir / "b.csv"
        write_csv(pa, ["time_s", "voltage_v", "current_a"], rows_a)
        write_csv(pb, ["time_s", "voltage_v", "current_a"], rows_b)
        proc = run_cli([pa, pb, "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(len(data["cycles"]), 2)
        self.assertEqual(data["cycles"][0]["id"], "a.csv#1")
        self.assertEqual(data["cycles"][1]["id"], "b.csv#1")
        self.assertAlmostEqual(
            data["aging_summary"]["capacity"]["discharge_capacity_slope_ah_per_cycle"],
            -0.018, places=4,
        )
        self.assertAlmostEqual(data["aging_summary"]["capacity"]["capacity_retention_pct"], 98.0, places=2)


class TestDqdvPeakDetection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _ica_csv(self, name, **kwargs):
        rows, q_total, _v = make_ica_rows(**kwargs)
        path = self.dir / name
        write_csv(path, ["time_s", "voltage_v", "current_a"], rows)
        return path, q_total

    def test_known_peak_position_height_and_fwhm(self):
        path, q_total = self._ica_csv("ica.csv")
        proc = run_cli([path, "--json", "--smooth-window", "1"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        c = data["cycles"][0]
        for br in ("charge", "discharge"):
            self.assertEqual(c["dqdv"][br]["status"], "ok", (br, c["dqdv"][br]["status"]))
            peaks = c["dqdv"][br]["peaks"]
            main = [p for p in peaks if abs(p["v"] - 3.6) < 0.05]
            self.assertTrue(main, f"{br} 未在 3.6 V 附近找到峰：{peaks}")
            p = max(main, key=lambda x: x["height"])
            self.assertAlmostEqual(p["v"], 3.6, delta=0.02)
            self.assertAlmostEqual(p["height"], 5.0, delta=0.15)
            expected_fwhm = 2 * 0.05 * math.sqrt(math.log(4.0 / 1.5))
            self.assertIsNotNone(p["fwhm_v"])
            self.assertAlmostEqual(p["fwhm_v"], expected_fwhm, delta=0.03)
            self.assertGreater(p["prominence"], 1.0)
        self.assertAlmostEqual(c["charge"]["capacity_ah"], q_total, delta=0.02)
        self.assertAlmostEqual(c["discharge"]["capacity_ah"], q_total, delta=0.02)
        self.assertAlmostEqual(c["coulombic_efficiency"], 1.0, delta=0.02)
        self.assertEqual(len(c["dqdv"]["charge"]["curve"]), c["dqdv"]["charge"]["stats"]["n_curve_points"])

    def test_smoothing_and_dv_variants_keep_peak(self):
        path, _ = self._ica_csv("ica_smooth.csv")
        for extra in (["--smooth-window", "9", "--dv", "0.02"], ["--smooth-window", "5", "--dv", "0"]):
            proc = run_cli([path, "--json"] + extra)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            peaks = json.loads(proc.stdout)["cycles"][0]["dqdv"]["charge"]["peaks"]
            main = [p for p in peaks if abs(p["v"] - 3.6) < 0.06]
            self.assertTrue(main, f"{extra} 未检出峰：{peaks}")
            self.assertAlmostEqual(max(main, key=lambda p: p["height"])["height"], 5.0, delta=0.6)

    def test_default_prominence_filters_noise_peaks(self):
        path, _ = self._ica_csv("ica_prom.csv")
        proc = run_cli([path, "--json", "--smooth-window", "1"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        br = json.loads(proc.stdout)["cycles"][0]["dqdv"]["charge"]
        self.assertEqual(br["stats"]["peak_min_prominence_mode"], "auto")
        self.assertEqual(len(br["peaks"]), 1)
        self.assertAlmostEqual(br["peaks"][0]["v"], 3.6, delta=0.02)
        proc0 = run_cli([path, "--json", "--smooth-window", "1", "--peak-min-prominence", "0"])
        self.assertEqual(proc0.returncode, 0, proc0.stderr)
        br0 = json.loads(proc0.stdout)["cycles"][0]["dqdv"]["charge"]
        self.assertEqual(br0["stats"]["peak_min_prominence_mode"], "manual")
        self.assertGreater(len(br0["peaks"]), 1)

    def test_peak_min_height_filter(self):
        path, _ = self._ica_csv("ica_filter.csv")
        proc = run_cli([path, "--json", "--peak-min-height", "10"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        br = json.loads(proc.stdout)["cycles"][0]["dqdv"]["charge"]
        self.assertEqual(br["peaks"], [])
        self.assertEqual(br["status"], "no_peaks")

    def test_curve_none_keeps_peaks(self):
        path, _ = self._ica_csv("ica_curve.csv")
        proc = run_cli([path, "--json", "--curve", "none"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        br = json.loads(proc.stdout)["cycles"][0]["dqdv"]["charge"]
        self.assertIsNone(br["curve"])
        self.assertTrue(br["peaks"])
        self.assertGreater(br["stats"]["n_curve_points"], 50)

    def test_multi_cycle_fade_and_peak_drift(self):
        rows_all = []
        header = ["cycle", "time_s", "voltage_v", "current_a", "mode"]
        q_totals = []
        for k in range(4):
            rows, q_total, _v = make_ica_rows(
                v_peak=3.60 - 0.01 * k, baseline=1.0 - 0.02 * k,
                mode_col=True, cycle_no=k + 1,
            )
            q_totals.append(q_total)
            rows_all.extend(rows)
        path = self.dir / "aging.csv"
        write_csv(path, header, rows_all)
        proc = run_cli([path, "--json", "--smooth-window", "1"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(len(data["cycles"]), 4)
        self.assertEqual([c["cycle"] for c in data["cycles"]], ["1", "2", "3", "4"])
        cap = data["aging_summary"]["capacity"]
        expected_slope = -(q_totals[0] - q_totals[3]) / 3.0
        self.assertAlmostEqual(cap["discharge_capacity_slope_ah_per_cycle"], expected_slope, delta=0.01)
        self.assertAlmostEqual(
            cap["discharge_capacity_slope_pct_per_cycle"],
            expected_slope / q_totals[0] * 100.0, delta=0.6,
        )
        self.assertAlmostEqual(cap["capacity_retention_pct"], q_totals[3] / q_totals[0] * 100.0, delta=1.0)
        for br in ("charge", "discharge"):
            dom = data["aging_summary"]["peak_drift"][br]["dominant"]
            self.assertEqual(len(dom["points"]), 4)
            self.assertAlmostEqual(dom["points"][0]["v"], 3.60, delta=0.02)
            self.assertAlmostEqual(dom["points"][3]["v"], 3.57, delta=0.02)
            self.assertAlmostEqual(dom["slope_v_per_cycle"], -0.01, delta=0.004)
            self.assertAlmostEqual(dom["drift_v"], -0.03, delta=0.01)
            self.assertTrue(data["aging_summary"]["peak_drift"][br]["tracks"])

    def test_single_cycle_aging_is_null(self):
        path, _ = self._ica_csv("single.csv")
        proc = run_cli([path, "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        cap = data["aging_summary"]["capacity"]
        self.assertIsNone(cap["discharge_capacity_slope_ah_per_cycle"])
        self.assertIsNone(cap["capacity_retention_pct"])
        self.assertIsNone(data["aging_summary"]["peak_drift"]["charge"]["dominant"]["drift_v"])


class TestErrorsAndBoundaries(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _expect_input_error(self, args, needle):
        proc = run_cli(args)
        self.assertEqual(proc.returncode, 2, f"stderr={proc.stderr!r} stdout={proc.stdout[:200]!r}")
        self.assertIn("错误", proc.stderr)
        self.assertIn(needle, proc.stderr)
        return proc

    def test_missing_file(self):
        self._expect_input_error([self.dir / "nope.csv"], "不存在")

    def test_empty_file(self):
        p = self.dir / "empty.csv"
        p.write_text("", encoding="utf-8")
        self._expect_input_error([p], "为空")

    def test_header_only(self):
        p = self.dir / "header.csv"
        write_csv(p, ["time_s", "voltage_v", "current_a"], [])
        self._expect_input_error([p], "没有有效循环")

    def test_missing_voltage_column(self):
        p = self.dir / "nov.csv"
        write_csv(p, ["time_s", "current_a"], [[0, 1], [1, 1], [2, 1]])
        self._expect_input_error([p], "缺少电压列")

    def test_missing_current_and_capacity(self):
        p = self.dir / "noti.csv"
        write_csv(p, ["time_s", "voltage_v"], [[0, 3], [1, 3.1], [2, 3.2]])
        self._expect_input_error([p], "缺少电流列和容量列")

    def test_non_numeric_value_reports_line(self):
        p = self.dir / "badnum.csv"
        write_csv(p, ["time_s", "voltage_v", "current_a"], [[0, 3.0, 1], [1, "abc", 1], [2, 3.2, 1]])
        proc = self._expect_input_error([p], "不是数字")
        self.assertIn("第 3 行", proc.stderr)

    def test_time_reversal(self):
        p = self.dir / "rev.csv"
        write_csv(p, ["time_s", "voltage_v", "current_a"], [[0, 3.0, 1], [5, 3.1, 1], [4, 3.2, 1], [6, 3.3, 1]])
        self._expect_input_error([p], "时间列回退")

    def test_too_few_rows(self):
        p = self.dir / "few.csv"
        write_csv(p, ["time_s", "voltage_v", "current_a"], [[0, 3.0, 1], [1, 3.1, 1]])
        self._expect_input_error([p], "有效数据不足")

    def test_explicit_missing_column(self):
        p = self.dir / "cols.csv"
        write_csv(p, ["time_s", "voltage_v", "current_a"], make_basic_rows())
        self._expect_input_error([p, "--voltage-col", "不存在列"], "找不到 --voltage-col")
        self._expect_input_error([p, "--cycle-col", "cycle"], "找不到 --cycle-col")

    def test_invalid_parameter_values(self):
        p = self.dir / "ok.csv"
        write_csv(p, ["time_s", "voltage_v", "current_a"], make_basic_rows())
        for extra, needle in (
            (["--smooth-window", "0"], "smooth-window"),
            (["--smooth-window", "4"], "奇数"),
            (["--dv", "-0.1"], "--dv"),
            (["--peak-min-height", "-1"], "peak-min-height"),
            (["--peak-min-prominence", "-0.5"], "peak-min-prominence"),
            (["--peak-min-distance-v", "-0.01"], "peak-min-distance-v"),
            (["--match-tolerance-v", "-1"], "match-tolerance-v"),
            (["--current-deadband", "-1e-6"], "current-deadband"),
        ):
            self._expect_input_error([p] + extra, needle)

    def test_unknown_mode_values_warn_and_excluded(self):
        rows = make_basic_rows()
        p = self.dir / "unk.csv"
        write_csv(p, ["time_s", "voltage_v", "current_a", "mode"],
                  [[r[0], r[1], r[2], "weird"] for r in rows[:10]]
                  + [[r[0] + 10000, r[1], r[2], "充电"] for r in rows[:10]])
        proc = run_cli([p, "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        c = json.loads(proc.stdout)["cycles"][0]
        self.assertTrue(any("未识别" in w for w in c["warnings"]))

    def test_skips_empty_numeric_rows_with_warning(self):
        rows = make_basic_rows()
        rows.insert(3, [999.0, "", 2.0])
        p = self.dir / "skip.csv"
        write_csv(p, ["time_s", "voltage_v", "current_a"], rows)
        proc = run_cli([p, "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        c = data["cycles"][0]
        self.assertTrue(any("跳过" in w for w in c["warnings"]))
        self.assertAlmostEqual(c["charge"]["capacity_ah"], 1.0, places=3)


class TestOutputsAndExitCodes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _fixture(self):
        rows, _q, _v = make_ica_rows()
        p = self.dir / "out.csv"
        write_csv(p, ["time_s", "voltage_v", "current_a"], rows)
        return p

    def test_help_and_version(self):
        self.assertEqual(run_cli(["--help"]).returncode, 0)
        proc = run_cli(["--version"])
        self.assertEqual(proc.returncode, 0)
        self.assertIn("battery-dqdv", proc.stdout)

    def test_out_files_json_md_csv(self):
        p = self._fixture()
        out_json = self.dir / "o.json"
        out_md = self.dir / "o.md"
        out_csv = self.dir / "o.csv"
        proc = run_cli([p, "--out-json", out_json, "--out-md", out_md, "--out-csv", out_csv, "--quiet"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), "")
        data = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], "battery-dqdv.result.v1")
        raw = out_json.read_text(encoding="utf-8")
        self.assertNotIn("NaN", raw)
        self.assertNotIn("Infinity", raw)
        md = out_md.read_text(encoding="utf-8")
        self.assertIn("dQ/dV", md)
        self.assertIn("老化指标", md)
        self.assertIn("免责声明", md)
        with out_csv.open("r", encoding="utf-8", newline="") as fh:
            rows = list(csv.reader(fh))
        self.assertEqual(rows[0], ["source", "cycle_id", "cycle", "branch", "v", "dqdv_ah_per_v", "q_ah", "bin_count"])
        self.assertGreater(len(rows), 50)
        branches = {r[3] for r in rows[1:]}
        self.assertEqual(branches, {"charge", "discharge"})
        # q 列可空（负值点时 dqdv 为空），但数值必须可解析
        for r in rows[1:]:
            float(r[4])
            if r[5] != "":
                float(r[5])

    def test_json_stdout_and_human_summary(self):
        p = self._fixture()
        proc = run_cli([p])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("battery-dqdv", proc.stdout)
        self.assertIn("老化", proc.stdout)
        proc2 = run_cli([p, "--json", "--quiet"])
        self.assertEqual(proc2.returncode, 0, proc2.stderr)
        lines = proc2.stdout.strip().splitlines()
        self.assertEqual(len(lines), 1)
        data = json.loads(lines[0])
        self.assertEqual(data["tool"]["name"], "battery-dqdv")

    def test_write_failure_returns_runtime_code(self):
        p = self._fixture()
        bad_out = self.dir / "as_dir"
        bad_out.mkdir()
        proc = run_cli([p, "--out-json", bad_out, "--quiet"])
        self.assertEqual(proc.returncode, 1)
        self.assertIn("错误", proc.stderr)

    def test_works_from_other_cwd(self):
        p = self._fixture()
        proc = run_cli([p, "--json", "--quiet"], cwd=self.dir)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["schema"], "battery-dqdv.result.v1")


class TestSpecificCapacity(unittest.TestCase):
    """--active-mass-g：克容量（mAh/g）与比能量（Wh/kg）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.csv = self.dir / "basic.csv"
        write_csv(self.csv, ["time_s", "voltage_v", "current_a"], make_basic_rows())

    def tearDown(self):
        self.tmp.cleanup()

    def test_specific_capacity_and_energy(self):
        proc = run_cli([self.csv, "--json", "--active-mass-g", "0.01"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        c = data["cycles"][0]
        sp = c["specific"]
        # Q_chg=1.0 Ah, Q_dis=0.9 Ah, E_chg=3.6 Wh, E_dis=3.24 Wh；质量 0.01 g
        self.assertAlmostEqual(sp["charge_capacity_mah_per_g"], 100000.0, places=1)
        self.assertAlmostEqual(sp["discharge_capacity_mah_per_g"], 90000.0, places=1)
        self.assertAlmostEqual(sp["charge_energy_wh_per_kg"], 360000.0, places=1)
        self.assertAlmostEqual(sp["discharge_energy_wh_per_kg"], 324000.0, places=1)
        self.assertEqual(data["inputs"]["options"]["active_mass_g"], 0.01)
        self.assertEqual(data["units"]["specific_capacity"], "mAh/g")
        cap = data["aging_summary"]["capacity"]
        self.assertAlmostEqual(cap["specific_discharge_capacity_series_mah_per_g"][0], 90000.0, places=1)
        joined = " ".join(data["not_evaluated"])
        self.assertNotIn("active-mass-g", joined)

    def test_specific_markdown_and_human_summary(self):
        out_md = self.dir / "o.md"
        proc = run_cli([self.csv, "--active-mass-g", "0.01", "--out-md", out_md, "--quiet"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        md = out_md.read_text(encoding="utf-8")
        self.assertIn("克容量与比能量", md)
        self.assertIn("mAh/g", md)
        proc2 = run_cli([self.csv, "--active-mass-g", "0.01"])
        self.assertIn("比容量", proc2.stdout)

    def test_without_mass_reports_not_evaluated(self):
        proc = run_cli([self.csv, "--json"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertIsNone(data["cycles"][0]["specific"])
        self.assertIn("active-mass-g", " ".join(data["not_evaluated"]))

    def test_invalid_mass_rejected(self):
        for bad in ("0", "-1", "nan"):
            proc = run_cli([self.csv, "--active-mass-g", bad, "--json"])
            self.assertEqual(proc.returncode, 2, (bad, proc.stdout, proc.stderr))
            self.assertIn("--active-mass-g", proc.stderr)


if __name__ == "__main__":
    unittest.main()
