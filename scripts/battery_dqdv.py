#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""battery-dqdv: 电池充放电循环 CSV 的容量、效率、dQ/dV 增量容量峰与老化指标分析。

纯 Python 3 标准库实现。单文件入口，统一 CLI。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import sys
from pathlib import Path

TOOL_NAME = "battery-dqdv"
TOOL_VERSION = "1.1.0"
SCHEMA = "battery-dqdv.result.v1"

EXIT_OK = 0
EXIT_RUNTIME = 1
EXIT_INPUT = 2

TIME_UNIT_FACTOR = {"s": 1.0, "min": 60.0, "h": 3600.0}

COLUMN_ALIASES = {
    "time": ["time", "time_s", "time(s)", "time_min", "time(min)", "time_h", "t", "timestamp",
             "test_time", "total_time", "时间", "时间(s)", "时间(min)", "测试时间", "总时间"],
    "voltage": ["voltage", "voltage_v", "voltage(v)", "volt", "v", "电压", "电压(v)"],
    "current": ["current", "current_a", "current(a)", "curr", "i", "电流", "电流(a)"],
    "cycle": ["cycle", "cycle_id", "cycle_index", "cycle_no", "循环", "循环号", "循环序号"],
    "capacity": ["capacity", "cap", "capacity_ah", "capacity_mah", "charge_capacity",
                 "discharge_capacity", "capacity(a.h)", "capacity(mah)",
                 "容量", "容量(ah)", "容量(mah)", "充放电容量", "充放电电量", "电量"],
    "mode": ["mode", "step", "step_type", "state", "operation", "工步", "工步类型", "状态", "充放电"],
}

DEFAULT_ASSUMPTIONS = [
    "时间列按 --time-unit 换算为秒；电压单位 V、电流单位 A；电流正方向由 --positive 指定（默认充电为正）。",
    "容量来源为 auto 时：存在容量列则用容量列（分支内累计电量的总变差，按 --capacity-unit 换算为 Ah），否则用电流梯形积分；容量为各连续分支段容量之和。",
    "分支由工步列（--mode-col）判定；无工步列时按电流符号（或仅有容量列时按容量变化方向，容量不变的行沿用上一行分支、开头不变视为静置）判定；静置与未识别工步行不参与容量、能量与 dQ/dV。",
    "dQ/dV 为分支内累计电荷 Q 对电压 V 的导数：先对 V、Q 做居中滑动平均（--smooth-window），再按电压分箱（--dv>0）后做中心差分（首尾单侧差分，|ΔV| 过小的点记为 null）；--dv 0 时直接在采样点上做中心差分。",
    "峰检测要求局部极大、峰高 >= --peak-min-height 且突出度 >= --peak-min-prominence（默认 auto：取该分支曲线高度范围的 2%；显式传 0 关闭突出度过滤）。",
    "循环顺序按输入文件顺序、文件内循环号数值升序编号；老化斜率按该顺序序号做普通最小二乘线性回归。",
    "峰位跟踪以首个有峰的循环为参考峰，在后续循环中按最近电压且不超过 --match-tolerance-v 匹配。",
]

DEFAULT_NOT_EVALUATED = [
    "未评估温度修正、内阻/自放电、SOC 窗口、倍率影响与电化学机理归属；dQ/dV 仅为增量容量辅助特征分析，不替代电化学诊断。",
]


class InputError(Exception):
    """输入文件或参数错误（退出码 2）。"""


def enable_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass


def _r(x, nd=6):
    if x is None:
        return None
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return round(float(x), nd)


def _norm_header(name: str) -> str:
    s = name.strip().lower()
    s = re.sub(r"[\s_()（）\[\]]+", "", s)
    return s


_ALIAS_NORM = {
    role: {_norm_header(a) for a in names} for role, names in COLUMN_ALIASES.items()
}


def resolve_columns(headers, explicit):
    """explicit: dict role->user column name or None. Returns (roles, warnings)."""
    warnings = []
    lower_map = {}
    for h in headers:
        key = h.strip().lower()
        if key not in lower_map:
            lower_map[key] = h.strip()
    norm_map = {}
    for h in headers:
        key = _norm_header(h)
        if key not in norm_map:
            norm_map[key] = h.strip()
    roles = {}
    for role in ("time", "voltage", "current", "cycle", "capacity", "mode"):
        want = explicit.get(role)
        if want:
            if want in headers:
                roles[role] = want
                continue
            if want.strip().lower() in lower_map:
                roles[role] = lower_map[want.strip().lower()]
                continue
            raise InputError(
                f"找不到 --{role}-col 指定的列：{want}；可用列：{', '.join(headers)}"
            )
        found = None
        for h in headers:
            if _norm_header(h) in _ALIAS_NORM[role]:
                found = h.strip()
                break
        if found is not None:
            roles[role] = found
    return roles, warnings


def _dedupe_headers(raw_headers):
    headers = []
    warnings = []
    seen = set()
    for h in raw_headers:
        name = h.strip()
        if name == "":
            name = f"col{len(headers) + 1}"
        base = name
        k = 2
        while name in seen:
            name = f"{base}_{k}"
            k += 1
        if name != base:
            warnings.append(f"表头存在重复列名 {base}，第 {k - 1} 个重复列改名为 {name}")
        seen.add(name)
        headers.append(name)
    return headers, warnings


def _read_text(path: Path):
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise InputError(f"无法读取输入文件 {path.name}：{exc.strerror or exc}") from exc
    if not raw.strip():
        raise InputError(f"输入文件为空：{path.name}")
    if b"\x00" in raw[:4096]:
        raise InputError(f"输入文件 {path.name} 含 NUL 字节，不是文本 CSV")
    try:
        return raw.decode("utf-8-sig"), None
    except UnicodeDecodeError:
        try:
            return raw.decode("gb18030"), f"文件 {path.name} 不是 UTF-8，已按 GBK/GB18030 解码"
        except UnicodeDecodeError as exc:
            raise InputError(f"输入文件 {path.name} 既不是 UTF-8 也不是 GBK 文本") from exc


def _detect_delimiter(first_line: str, given: str) -> str:
    if given == "tab":
        return "\t"
    if given != "auto":
        return given
    counts = {d: first_line.count(d) for d in (",", "\t", ";")}
    best = max(counts, key=lambda d: counts[d])
    if counts[best] == 0:
        return ","
    return best


def parse_float_cell(text: str, fname: str, lineno: int, colname: str):
    s = text.strip()
    if s == "" or s.lower() in ("nan", "na", "none", "null", "-", "--"):
        return None
    try:
        val = float(s)
    except ValueError as exc:
        raise InputError(f"{fname} 第 {lineno} 行 {colname} 列不是数字：{s[:30]}") from exc
    if not math.isfinite(val):
        return None
    return val


def classify_mode(value: str) -> str:
    low = value.strip().lower()
    if not low:
        return "unknown"
    if "充放电" in low:
        return "unknown"
    if "discharge" in low or "放电" in low or low in ("dis", "discharging"):
        return "discharge"
    if "charge" in low or "充电" in low or low in ("chg", "charging"):
        return "charge"
    if any(k in low for k in ("rest", "静置", "搁置", "pause", "idle", "ocv", "休眠", "resting")):
        return "rest"
    return "unknown"


def load_file(path: Path, opts: dict):
    """解析单个 CSV，返回 (cycles, file_roles, warnings)。

    cycles: ordered list of dict {"label": str, "rows": [rowdict...]}
    rowdict: {"line", "t", "v", "i", "cap", "mode_raw"}
    """
    fname = path.name
    text, decode_warn = _read_text(path)
    warnings = []
    if decode_warn:
        warnings.append(decode_warn)
    lines = text.splitlines()
    first_line = next((ln for ln in lines if ln.strip()), "")
    delim = _detect_delimiter(first_line, opts["delimiter"])
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    header = None
    header_line_no = 0
    for row in reader:
        if any(c.strip() for c in row):
            header = row
            header_line_no = reader.line_num
            break
    if header is None:
        raise InputError(f"输入文件为空：{fname}")
    headers, hdr_warns = _dedupe_headers(header)
    warnings.extend(hdr_warns)
    explicit = {
        "time": opts["time_col"], "voltage": opts["voltage_col"],
        "current": opts["current_col"], "cycle": opts["cycle_col"],
        "capacity": opts["capacity_col"], "mode": opts["mode_col"],
    }
    roles, col_warns = resolve_columns(headers, explicit)
    warnings.extend(col_warns)
    if "time" not in roles:
        raise InputError(f"{fname} 缺少时间列：可用列 {', '.join(headers)}；可用 --time-col 指定")
    if "voltage" not in roles:
        raise InputError(f"{fname} 缺少电压列：可用列 {', '.join(headers)}；可用 --voltage-col 指定")
    has_current = "current" in roles
    has_capacity = "capacity" in roles
    if not has_current and not has_capacity:
        raise InputError(
            f"{fname} 缺少电流列和容量列：至少需要其一（可用 --current-col / --capacity-col 指定）；可用列 {', '.join(headers)}"
        )
    cap_source = opts["capacity_source"]
    if cap_source == "auto":
        cap_source = "column" if has_capacity else "current"
    if cap_source == "column" and not has_capacity:
        raise InputError(f"{fname} 指定 --capacity-source column 但未找到容量列")
    if cap_source == "current" and not has_current:
        raise InputError(f"{fname} 指定 --capacity-source current 但未找到电流列")

    time_factor = TIME_UNIT_FACTOR[opts["time_unit"]]
    cap_factor = 1.0
    if opts["capacity_unit"] == "mAh":
        cap_factor = 0.001
    elif opts["capacity_unit"] == "auto":
        cap_name = roles.get("capacity", "")
        if "mah" in cap_name.lower() or "毫安" in cap_name:
            cap_factor = 0.001
    idx = {role: headers.index(col) for role, col in roles.items()}

    groups = {}
    order = []
    skipped = 0
    row_no = header_line_no - 1
    for row in reader:
        row_no = reader.line_num
        if not any(c.strip() for c in row):
            continue
        def cell(role):
            j = idx.get(role)
            if j is None or j >= len(row):
                return ""
            return row[j].strip()
        t = parse_float_cell(cell("time"), fname, row_no, roles["time"])
        v = parse_float_cell(cell("voltage"), fname, row_no, roles["voltage"])
        i_val = parse_float_cell(cell("current"), fname, row_no, roles["current"]) if has_current else None
        cap_val = parse_float_cell(cell("capacity"), fname, row_no, roles["capacity"]) if has_capacity else None
        missing = (t is None or v is None)
        if has_current and i_val is None:
            missing = True
        if cap_source == "column" and cap_val is None:
            missing = True
        if missing:
            skipped += 1
            continue
        if "cycle" in roles:
            label = cell("cycle")
            if label == "":
                skipped += 1
                continue
        else:
            label = "1"
        mode_raw = cell("mode") if "mode" in roles else ""
        entry = {
            "line": row_no,
            "t": t * time_factor,
            "v": v,
            "i": i_val,
            "cap": None if cap_val is None else cap_val * cap_factor,
            "mode_raw": mode_raw,
        }
        if label not in groups:
            groups[label] = []
            order.append(label)
        groups[label].append(entry)

    def sort_key(lbl):
        try:
            return (0, float(lbl))
        except ValueError:
            return (1, 0.0)

    if len(order) > 1:
        if all(sort_key(lbl)[0] == 0 for lbl in order):
            order = sorted(order, key=sort_key)
        else:
            warnings.append(f"{fname} 循环号非全数字，循环按出现顺序排列")
    cycles = [{"label": lbl, "rows": groups[lbl]} for lbl in order]
    meta = {
        "file": fname,
        "columns": {k: roles.get(k) for k in ("time", "voltage", "current", "cycle", "capacity", "mode")},
        "has_current": has_current,
        "has_capacity": has_capacity,
        "capacity_source": cap_source,
        "skipped_rows": skipped,
        "cycle_count": len(cycles),
    }
    return cycles, meta, warnings


def _moving_average(values, window):
    n = len(values)
    if window <= 1 or n == 0:
        return list(values)
    r = window // 2
    prefix = [0.0]
    for x in values:
        prefix.append(prefix[-1] + x)
    out = []
    for k in range(n):
        lo = max(0, k - r)
        hi = min(n - 1, k + r)
        cnt = hi - lo + 1
        out.append((prefix[hi + 1] - prefix[lo]) / cnt)
    return out


def _classify_rows(rows, meta, opts, cycle_warnings):
    """为循环内每行判定分支，返回与 rows 等长的分支列表。"""
    n = len(rows)
    conv = 1.0 if opts["positive"] == "charge" else -1.0
    has_mode = meta["columns"].get("mode") is not None
    if has_mode:
        branches = [classify_mode(r["mode_raw"]) for r in rows]
        unknown = sorted({r["mode_raw"].strip() for r, b in zip(rows, branches) if b == "unknown"})
        if unknown:
            shown = ", ".join(repr(u) for u in unknown[:5])
            cycle_warnings.append(f"工步列存在未识别取值 {len(unknown)} 种（按未知处理）：{shown}")
        return branches
    if meta["has_current"]:
        deadband = opts["current_deadband"]
        branches = []
        for r in rows:
            iq = r["i"] * conv
            if iq > deadband:
                branches.append("charge")
            elif iq < -deadband:
                branches.append("discharge")
            else:
                branches.append("rest")
        return branches
    # 仅容量列：按容量变化方向判定；容量不变的行沿用上一行分支（开头不变视为静置）
    branches = []
    prev = "rest"
    for k in range(n):
        if k + 1 < n:
            delta = rows[k + 1]["cap"] - rows[k]["cap"]
        else:
            delta = rows[k]["cap"] - rows[k - 1]["cap"]
        signed = delta * conv
        if signed > 1e-12:
            br = "charge"
        elif signed < -1e-12:
            br = "discharge"
        else:
            br = prev
        branches.append(br)
        prev = br
    return branches


def _split_runs(rows, branches):
    runs = []
    cur = None
    for r, b in zip(rows, branches):
        if b in ("charge", "discharge"):
            if cur is None or cur["branch"] != b:
                cur = {"branch": b, "rows": []}
                runs.append(cur)
            cur["rows"].append(r)
        else:
            cur = None
    return runs


def _compute_run(run, meta, opts, cycle_warnings):
    """单段连续分支：返回容量 Ah、能量 Wh(可空)、曲线点列表、Warn 列表。"""
    branch = run["branch"]
    rows = run["rows"]
    runs_warn = []
    n = len(rows)
    conv = 1.0 if opts["positive"] == "charge" else -1.0
    q = [0.0] * n
    if meta["capacity_source"] == "column":
        net = rows[-1]["cap"] - rows[0]["cap"]
        for k in range(1, n):
            q[k] = q[k - 1] + abs(rows[k]["cap"] - rows[k - 1]["cap"])
        if abs(net) < 0.95 * q[-1] - 1e-15 and q[-1] > 0:
            runs_warn.append(f"{branch} 分支容量列非单调（总变差 {q[-1]:.6g} 大于净变化 {abs(net):.6g}）")
        sign = 1.0 if branch == "charge" else -1.0
        q = [sign * x for x in q]
    else:
        for k in range(1, n):
            dt = rows[k]["t"] - rows[k - 1]["t"]
            iq0 = rows[k - 1]["i"] * conv
            iq1 = rows[k]["i"] * conv
            q[k] = q[k - 1] + 0.5 * (iq0 + iq1) * dt / 3600.0
        if branch == "charge" and q[-1] < 0:
            runs_warn.append("充电分支净累计电荷为负（电流方向与工步标签不一致）")
        if branch == "discharge" and q[-1] > 0:
            runs_warn.append("放电分支净累计电荷为正（电流方向与工步标签不一致）")
    capacity_ah = abs(q[-1])

    energy_wh = None
    if meta["has_current"]:
        e = 0.0
        for k in range(1, n):
            dt = rows[k]["t"] - rows[k - 1]["t"]
            e += 0.5 * (rows[k - 1]["v"] * rows[k - 1]["i"] * conv
                        + rows[k]["v"] * rows[k]["i"] * conv) * dt / 3600.0
        energy_wh = abs(e)

    # dQ/dV 曲线
    vs_raw = [r["v"] for r in rows]
    w = opts["smooth_window"]
    vs = _moving_average(vs_raw, w)
    qs = _moving_average(q, w)
    dv = opts["dv"]
    points = []
    if dv > 0:
        vlo = min(vs)
        bins = {}
        for v, qv in zip(vs, qs):
            b = int(math.floor((v - vlo) / dv + 1e-9))
            acc = bins.get(b)
            if acc is None:
                bins[b] = [v, qv, 1]
            else:
                acc[0] += v
                acc[1] += qv
                acc[2] += 1
        keys = sorted(bins)
        centers = [(bins[b][0] / bins[b][2], bins[b][1] / bins[b][2], bins[b][2]) for b in keys]
        m = len(centers)
        if m >= 2:
            for k in range(m):
                if k == 0:
                    k0, k1 = 0, 1
                elif k == m - 1:
                    k0, k1 = m - 2, m - 1
                else:
                    k0, k1 = k - 1, k + 1
                denom = centers[k1][0] - centers[k0][0]
                if abs(denom) < 1e-12:
                    val = None
                else:
                    val = (centers[k1][1] - centers[k0][1]) / denom
                points.append({
                    "v": centers[k][0],
                    "dqdv": val,
                    "q": centers[k][1],
                    "n": centers[k][2],
                })
    else:
        if n >= 2:
            for k in range(n):
                if k == 0:
                    k0, k1 = 0, 1
                elif k == n - 1:
                    k0, k1 = n - 2, n - 1
                else:
                    k0, k1 = k - 1, k + 1
                denom = vs[k1] - vs[k0]
                if abs(denom) < 1e-12:
                    val = None
                else:
                    val = (qs[k1] - qs[k0]) / denom
                points.append({
                    "v": vs[k],
                    "dqdv": val,
                    "q": qs[k],
                    "n": 1,
                })
    stats = {
        "n_points": n,
        "voltage_min": _r(min(vs_raw)),
        "voltage_max": _r(max(vs_raw)),
        "time_start_s": _r(rows[0]["t"]),
        "time_end_s": _r(rows[-1]["t"]),
    }
    return {
        "branch": branch,
        "capacity_ah": capacity_ah,
        "energy_wh": energy_wh,
        "points": points,
        "stats": stats,
        "warnings": runs_warn,
    }


def _prominence(vals, i):
    h = vals[i]
    left_min = h
    j = i - 1
    while j >= 0 and vals[j] <= h:
        if vals[j] < left_min:
            left_min = vals[j]
        j -= 1
    right_min = h
    j = i + 1
    while j < len(vals) and vals[j] <= h:
        if vals[j] < right_min:
            right_min = vals[j]
        j += 1
    return h - max(left_min, right_min)


def _fwhm(vs, ys, i):
    h = ys[i]
    half = h / 2.0
    xl = None
    j = i
    while j > 0:
        if ys[j - 1] <= half:
            denom = ys[j] - ys[j - 1]
            frac = (half - ys[j - 1]) / denom if denom != 0 else 0.0
            xl = vs[j - 1] + frac * (vs[j] - vs[j - 1])
            break
        j -= 1
    xr = None
    j = i
    while j < len(ys) - 1:
        if ys[j + 1] <= half:
            denom = ys[j] - ys[j + 1]
            frac = (half - ys[j + 1]) / denom if denom != 0 else 0.0
            xr = vs[j + 1] + frac * (vs[j] - vs[j + 1])
            break
        j += 1
    if xl is None or xr is None:
        return None
    return xr - xl


def find_peaks(points, min_height, min_prominence, min_distance_v):
    valid = [p for p in points if p["dqdv"] is not None]
    valid.sort(key=lambda p: p["v"])
    if len(valid) < 3:
        return [], valid
    vs = [p["v"] for p in valid]
    ys = [p["dqdv"] for p in valid]
    n = len(valid)
    cands = []
    for i in range(1, n - 1):
        if ys[i] > ys[i - 1] and ys[i] > ys[i + 1] and ys[i] >= min_height:
            prom = _prominence(ys, i)
            if prom >= min_prominence:
                cands.append((i, ys[i], prom))
    cands.sort(key=lambda c: (-c[1], vs[c[0]]))
    accepted = []
    for i, h, prom in cands:
        if min_distance_v > 0 and any(abs(vs[i] - vs[j]) < min_distance_v for j, _h, _p in accepted):
            continue
        accepted.append((i, h, prom))
    accepted.sort(key=lambda c: vs[c[0]])
    peaks = []
    for i, h, prom in accepted:
        fw = _fwhm(vs, ys, i)
        peaks.append({
            "v": _r(vs[i]),
            "height": _r(h),
            "prominence": _r(prom),
            "fwhm_v": _r(fw),
            "index": i,
        })
    return peaks, valid


def _ols_slope(xs, ys):
    pts = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    n = len(pts)
    if n < 2:
        return None
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    den = sum((p[0] - mx) ** 2 for p in pts)
    if den == 0:
        return None
    num = sum((p[0] - mx) * (p[1] - my) for p in pts)
    return num / den


def analyze(opts):
    files = opts["files"]
    warnings_all = []
    assumptions = list(DEFAULT_ASSUMPTIONS)
    not_evaluated = list(DEFAULT_NOT_EVALUATED)
    inputs_files = []
    all_cycles = []
    any_current = False
    any_cycle_col = False
    cap_sources = set()
    roles_used = None

    for fpath in files:
        path = Path(fpath)
        if not path.is_file():
            raise InputError(f"输入文件不存在或不是文件：{fpath}")
        cycles, meta, warns = load_file(path, opts)
        warnings_all.extend(warns)
        inputs_files.append(meta)
        if meta["has_current"]:
            any_current = True
        if meta["columns"].get("cycle") is not None:
            any_cycle_col = True
        cap_sources.add(meta["capacity_source"])
        roles_used = meta["columns"]
        for cyc in cycles:
            all_cycles.append((meta, cyc))

    if not all_cycles:
        raise InputError("输入文件中没有有效循环数据")

    if not any_current:
        not_evaluated.insert(0, "未检测到电流列：未计算充/放电能量（Wh）与能量效率；容量与 dQ/dV 使用容量列。")

    cycle_results = []
    for order_index, (meta, cyc) in enumerate(all_cycles):
        fname = meta["file"]
        label = cyc["label"]
        rows = cyc["rows"]
        cwarn = []
        if meta["skipped_rows"] > 0:
            cwarn.append(f"跳过 {meta['skipped_rows']} 行空值/非数值行")
        if len(rows) < 3:
            raise InputError(
                f"{fname} 循环 {label} 有效数据不足（{len(rows)} 行，至少需要 3 行）"
            )
        for k in range(1, len(rows)):
            if rows[k]["t"] < rows[k - 1]["t"] - 1e-9:
                raise InputError(
                    f"{fname} 第 {rows[k]['line']} 行时间列回退（循环 {label}）："
                    f"{rows[k]['t']:.6g} 小于上一行 {rows[k - 1]['t']:.6g}"
                )
        branches = _classify_rows(rows, meta, opts, cwarn)
        runs = _split_runs(rows, branches)
        branch_agg = {
            "charge": {"capacity_ah": 0.0, "energy_wh": 0.0 if meta["has_current"] else None,
                       "points": [], "n_points": 0, "has_energy": False, "n_runs": 0,
                       "v_min": None, "v_max": None},
            "discharge": {"capacity_ah": 0.0, "energy_wh": 0.0 if meta["has_current"] else None,
                          "points": [], "n_points": 0, "has_energy": False, "n_runs": 0,
                          "v_min": None, "v_max": None},
        }
        for run in runs:
            res = _compute_run(run, meta, opts, cwarn)
            agg = branch_agg[res["branch"]]
            agg["capacity_ah"] += res["capacity_ah"]
            agg["n_points"] += res["stats"]["n_points"]
            agg["n_runs"] += 1
            if res["energy_wh"] is not None:
                agg["energy_wh"] += res["energy_wh"]
                agg["has_energy"] = True
            vmin, vmax = res["stats"]["voltage_min"], res["stats"]["voltage_max"]
            agg["v_min"] = vmin if agg["v_min"] is None else min(agg["v_min"], vmin)
            agg["v_max"] = vmax if agg["v_max"] is None else max(agg["v_max"], vmax)
            agg["points"].extend(res["points"])
            cwarn.extend(f"{res['branch']}: {w}" for w in res["warnings"])

        branch_out = {}
        curve_enabled = opts["curve"] == "embed"
        for br in ("charge", "discharge"):
            agg = branch_agg[br]
            pts = agg["points"]
            valid_pts = [p for p in pts if p["dqdv"] is not None]
            neg = sum(1 for p in valid_pts if p["dqdv"] < 0)
            if valid_pts and neg / len(valid_pts) > 0.05:
                cwarn.append(
                    f"{br} 分支 dQ/dV 曲线含 {neg}/{len(valid_pts)} 个负值点"
                    "（可能来自电压噪声、电压平台或分支方向混杂）"
                )
            eff_prom = None
            prom_mode = None
            if not pts or agg["n_points"] == 0:
                status = "no_data"
                peaks = []
                valid_sorted = []
            elif len(valid_pts) < 3:
                status = "insufficient_points"
                peaks = []
                valid_sorted = sorted(valid_pts, key=lambda p: p["v"])
                cwarn.append(f"{br} 分支有效 dQ/dV 点不足（{len(valid_pts)} 个），未做峰检测")
            else:
                if opts["peak_min_prominence"] is None:
                    ys_valid = [p["dqdv"] for p in valid_pts]
                    span = max(ys_valid) - min(ys_valid)
                    eff_prom = 0.02 * span if span > 0 else 0.0
                    prom_mode = "auto"
                else:
                    eff_prom = opts["peak_min_prominence"]
                    prom_mode = "manual"
                peaks, valid_sorted = find_peaks(
                    pts, opts["peak_min_height"], eff_prom,
                    opts["peak_min_distance_v"],
                )
                status = "ok" if peaks else "no_peaks"
            curve_out = None
            if curve_enabled:
                curve_out = [
                    {"v": _r(p["v"]), "dqdv": _r(p["dqdv"]), "q": _r(p["q"]), "n": int(p["n"])}
                    for p in valid_sorted
                ]
            stats = {
                "n_points": agg["n_points"],
                "n_runs": agg["n_runs"],
                "n_curve_points": len(valid_sorted),
                "n_negative_dqdv": neg,
                "voltage_min": agg["v_min"],
                "voltage_max": agg["v_max"],
                "capacity_ah": _r(agg["capacity_ah"]),
                "energy_wh": _r(agg["energy_wh"]) if agg["has_energy"] else None,
                "peak_min_prominence_used": _r(eff_prom) if eff_prom is not None else None,
                "peak_min_prominence_mode": prom_mode,
            }
            branch_out[br] = {
                "status": status,
                "peaks": peaks,
                "curve": curve_out,
                "stats": stats,
            }

        qc = branch_agg["charge"]["capacity_ah"]
        qd = branch_agg["discharge"]["capacity_ah"]
        ec = branch_agg["charge"]["energy_wh"] if branch_agg["charge"]["has_energy"] else None
        ed = branch_agg["discharge"]["energy_wh"] if branch_agg["discharge"]["has_energy"] else None
        ce = (qd / qc) if (qc > 0 and qd > 0) else None
        ee = (ed / ec) if (ec is not None and ed is not None and ec > 0) else None
        if qc <= 0:
            cwarn.append("缺少有效充电分支（或充电容量为 0）")
        if qd <= 0:
            cwarn.append("缺少有效放电分支（或放电容量为 0）")

        cid = f"{fname}#{label}"
        active_mass_g = opts.get("active_mass_g")
        specific = None
        if active_mass_g is not None:
            specific = {
                "active_mass_g": _r(active_mass_g, 6),
                "charge_capacity_mah_per_g": _r(qc * 1000.0 / active_mass_g) if qc > 0 else None,
                "discharge_capacity_mah_per_g": _r(qd * 1000.0 / active_mass_g) if qd > 0 else None,
                "charge_energy_wh_per_kg": _r(ec * 1000.0 / active_mass_g) if ec is not None else None,
                "discharge_energy_wh_per_kg": _r(ed * 1000.0 / active_mass_g) if ed is not None else None,
            }
        cycle_results.append({
            "id": cid,
            "source": fname,
            "cycle": label,
            "order_index": order_index,
            "specific": specific,
            "charge": {
                "capacity_ah": _r(qc),
                "energy_wh": _r(ec),
                "n_points": branch_agg["charge"]["n_points"],
                "n_runs": branch_agg["charge"]["n_runs"],
                "voltage_min": branch_agg["charge"]["v_min"],
                "voltage_max": branch_agg["charge"]["v_max"],
            },
            "discharge": {
                "capacity_ah": _r(qd),
                "energy_wh": _r(ed),
                "n_points": branch_agg["discharge"]["n_points"],
                "n_runs": branch_agg["discharge"]["n_runs"],
                "voltage_min": branch_agg["discharge"]["v_min"],
                "voltage_max": branch_agg["discharge"]["v_max"],
            },
            "coulombic_efficiency": _r(ce),
            "energy_efficiency": _r(ee),
            "dqdv": branch_out,
            "warnings": cwarn,
        })

    # ---- 老化汇总 ----
    xs = [c["order_index"] for c in cycle_results]
    qc_series = [c["charge"]["capacity_ah"] for c in cycle_results]
    qd_series = [c["discharge"]["capacity_ah"] for c in cycle_results]
    ce_series = [c["coulombic_efficiency"] for c in cycle_results]
    ee_series = [c["energy_efficiency"] for c in cycle_results]

    valid_qd = [q for q in qd_series if q is not None and q > 0]
    qd_slope = _ols_slope(xs, qd_series)
    qc_slope = _ols_slope(xs, qc_series)
    qd_slope_pct = None
    if qd_slope is not None and valid_qd:
        qd_slope_pct = qd_slope / valid_qd[0] * 100.0
    retention = None
    if len(valid_qd) >= 2 and valid_qd[0] > 0:
        retention = valid_qd[-1] / valid_qd[0] * 100.0
    ce_slope = _ols_slope(xs, ce_series)

    peak_drift = {"charge": {"dominant": [], "tracks": []},
                  "discharge": {"dominant": [], "tracks": []}}
    for br in ("charge", "discharge"):
        dom = []
        for c in cycle_results:
            peaks = c["dqdv"][br]["peaks"]
            if not peaks:
                continue
            best = max(peaks, key=lambda p: (p["height"], -p["v"]))
            dom.append({
                "order_index": c["order_index"],
                "cycle_id": c["id"],
                "cycle": c["cycle"],
                "v": best["v"],
                "height": best["height"],
            })
        dom_x = [d["order_index"] for d in dom]
        dom_v = [d["v"] for d in dom]
        dom_h = [d["height"] for d in dom]
        dom_entry = {
            "points": dom,
            "drift_v": _r(dom_v[-1] - dom_v[0]) if len(dom) >= 2 else None,
            "slope_v_per_cycle": _r(_ols_slope(dom_x, dom_v)),
            "slope_height_per_cycle": _r(_ols_slope(dom_x, dom_h)),
        }
        peak_drift[br]["dominant"] = dom_entry

        ref_cycle = next((c for c in cycle_results if c["dqdv"][br]["peaks"]), None)
        tracks = []
        if ref_cycle is not None:
            tol = opts["match_tolerance_v"]
            for ref_peak in ref_cycle["dqdv"][br]["peaks"]:
                matched = []
                for c in cycle_results:
                    peaks = c["dqdv"][br]["peaks"]
                    if not peaks:
                        continue
                    cand = min(peaks, key=lambda p: abs(p["v"] - ref_peak["v"]))
                    if abs(cand["v"] - ref_peak["v"]) <= tol:
                        matched.append({
                            "order_index": c["order_index"],
                            "cycle_id": c["id"],
                            "cycle": c["cycle"],
                            "v": cand["v"],
                            "height": cand["height"],
                        })
                if len(matched) < 2:
                    continue
                mx = [m["order_index"] for m in matched]
                mv = [m["v"] for m in matched]
                mh = [m["height"] for m in matched]
                tracks.append({
                    "ref_v": ref_peak["v"],
                    "matched_cycles": len(matched),
                    "points": matched,
                    "drift_v": _r(mv[-1] - mv[0]),
                    "slope_v_per_cycle": _r(_ols_slope(mx, mv)),
                    "slope_height_per_cycle": _r(_ols_slope(mx, mh)),
                })
        peak_drift[br]["tracks"] = tracks

    aging = {
        "cycle_count": len(cycle_results),
        "cycle_ids": [c["id"] for c in cycle_results],
        "capacity": {
            "charge_ah": qc_series,
            "discharge_ah": qd_series,
            "coulombic_efficiency": ce_series,
            "energy_efficiency": ee_series,
            "charge_capacity_slope_ah_per_cycle": _r(qc_slope),
            "discharge_capacity_slope_ah_per_cycle": _r(qd_slope),
            "discharge_capacity_slope_pct_per_cycle": _r(qd_slope_pct),
            "coulombic_efficiency_slope_per_cycle": _r(ce_slope),
            "capacity_retention_pct": _r(retention),
        },
        "peak_drift": peak_drift,
    }
    if opts.get("active_mass_g") is not None:
        mass = float(opts["active_mass_g"])
        spec_series = [
            _r(q * 1000.0 / mass) if (q is not None and q > 0) else None
            for q in qd_series
        ]
        aging["capacity"]["active_mass_g"] = _r(mass, 6)
        aging["capacity"]["specific_discharge_capacity_series_mah_per_g"] = spec_series
        aging["capacity"]["specific_discharge_capacity_slope_mah_per_g_per_cycle"] = _r(
            _ols_slope(xs, spec_series)
        )
    if len(cycle_results) < 2:
        warnings_all.append("仅 1 个循环：容量衰减斜率与峰位漂移不可评估（已置 null）")
    for br in ("charge", "discharge"):
        if cycle_results and any(c["dqdv"][br]["peaks"] for c in cycle_results):
            dom = aging["peak_drift"][br]["dominant"]
            if len(dom["points"]) < 2:
                warnings_all.append(f"{br} 分支仅 1 个循环检出 dQ/dV 峰，峰位漂移不可评估")

    inputs_obj = {
        "files": inputs_files,
        "columns": roles_used or {},
        "options": {
            "time_unit": opts["time_unit"],
            "capacity_unit": opts["capacity_unit"],
            "capacity_source": opts["capacity_source"],
            "positive": opts["positive"],
            "current_deadband_a": opts["current_deadband"],
            "smooth_window": opts["smooth_window"],
            "dv": opts["dv"],
            "peak_min_height": opts["peak_min_height"],
            "peak_min_prominence": opts["peak_min_prominence"],
            "peak_min_distance_v": opts["peak_min_distance_v"],
            "match_tolerance_v": opts["match_tolerance_v"],
            "curve": opts["curve"],
            "active_mass_g": opts.get("active_mass_g"),
        },
    }
    units = {
        "time": "s",
        "voltage": "V",
        "current": "A",
        "capacity": "Ah",
        "energy": "Wh",
        "efficiency": "1",
        "dqdv": "Ah/V",
        "peak_height": "Ah/V",
        "prominence": "Ah/V",
        "fwhm": "V",
        "capacity_slope": "Ah/cycle",
        "capacity_slope_pct": "%/cycle",
        "peak_slope": "V/cycle",
        "peak_height_slope": "(Ah/V)/cycle",
        "capacity_retention": "%",
        "specific_capacity": "mAh/g",
        "specific_energy": "Wh/kg",
        "specific_capacity_slope": "(mAh/g)/cycle",
    }
    if opts.get("active_mass_g") is None:
        not_evaluated.append("未提供 --active-mass-g：未计算克容量（mAh/g）与比能量（Wh/kg）。")
    return {
        "schema": SCHEMA,
        "tool": {"name": TOOL_NAME, "version": TOOL_VERSION},
        "inputs": inputs_obj,
        "units": units,
        "cycles": cycle_results,
        "aging_summary": aging,
        "warnings": warnings_all,
        "assumptions": assumptions,
        "not_evaluated": not_evaluated,
        "disclaimer": (
            "本结果由确定性的增量容量（dQ/dV）数值方法生成，仅用于数据整理、趋势对比与峰位初筛；"
            "峰位与老化指标受材料体系、测试条件、平滑与分箱参数影响，不构成电化学机理诊断或寿命承诺。"
        ),
    }


def _fmt(x, nd=4):
    if x is None:
        return "—"
    if isinstance(x, float):
        return f"{x:.{nd}f}"
    return str(x)


def render_markdown(result) -> str:
    lines = []
    lines.append("# 电池循环 dQ/dV 分析报告")
    lines.append("")
    lines.append(f"- 工具：{result['tool']['name']} {result['tool']['version']}（schema `{result['schema']}`）")
    files = [f["file"] for f in result["inputs"]["files"]]
    lines.append(f"- 输入文件：{', '.join(files)}")
    cols = result["inputs"]["columns"]
    col_txt = ", ".join(f"{k}={v if v else '—'}" for k, v in cols.items())
    lines.append(f"- 识别列：{col_txt}")
    opt = result["inputs"]["options"]
    prom_txt = "auto" if opt["peak_min_prominence"] is None else opt["peak_min_prominence"]
    lines.append(
        f"- 参数：smooth_window={opt['smooth_window']}，dv={opt['dv']}，"
        f"peak_min_height={opt['peak_min_height']}，peak_min_prominence={prom_txt}，"
        f"positive={opt['positive']}，time_unit={opt['time_unit']}，capacity_source={opt['capacity_source']}"
    )
    lines.append("")
    lines.append("## 一、每循环容量与效率")
    lines.append("")
    lines.append("| # | 循环 | 充电容量 (Ah) | 放电容量 (Ah) | 库伦效率 | 能量效率 | 充电能量 (Wh) | 放电能量 (Wh) |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for c in result["cycles"]:
        lines.append(
            f"| {c['order_index']} | {c['id']} | {_fmt(c['charge']['capacity_ah'])} | "
            f"{_fmt(c['discharge']['capacity_ah'])} | {_fmt(c['coulombic_efficiency'])} | "
            f"{_fmt(c['energy_efficiency'])} | {_fmt(c['charge']['energy_wh'])} | "
            f"{_fmt(c['discharge']['energy_wh'])} |"
        )
    lines.append("")
    if any(c.get("specific") for c in result["cycles"]):
        lines.append("### 克容量与比能量（按 --active-mass-g）")
        lines.append("")
        lines.append("| # | 循环 | 活性物质质量 (g) | 充电比容量 (mAh/g) | 放电比容量 (mAh/g) | 充电比能量 (Wh/kg) | 放电比能量 (Wh/kg) |")
        lines.append("|---|---|---|---|---|---|---|")
        for c in result["cycles"]:
            sp = c.get("specific") or {}
            lines.append(
                f"| {c['order_index']} | {c['id']} | {_fmt(sp.get('active_mass_g'), 4)} | "
                f"{_fmt(sp.get('charge_capacity_mah_per_g'), 3)} | "
                f"{_fmt(sp.get('discharge_capacity_mah_per_g'), 3)} | "
                f"{_fmt(sp.get('charge_energy_wh_per_kg'), 3)} | "
                f"{_fmt(sp.get('discharge_energy_wh_per_kg'), 3)} |"
            )
        lines.append("")
    lines.append("## 二、dQ/dV 峰位")
    lines.append("")
    lines.append("| 循环 | 分支 | 峰位 V (V) | 峰高 (Ah/V) | 半峰宽 (V) | 突出度 (Ah/V) |")
    lines.append("|---|---|---|---|---|---|")
    any_peak = False
    for c in result["cycles"]:
        for br, cn in (("charge", "充电"), ("discharge", "放电")):
            for p in c["dqdv"][br]["peaks"]:
                any_peak = True
                lines.append(
                    f"| {c['id']} | {cn} | {_fmt(p['v'])} | {_fmt(p['height'])} | "
                    f"{_fmt(p['fwhm_v'])} | {_fmt(p['prominence'])} |"
                )
    if not any_peak:
        lines.append("| — | — | — | — | — | — |")
    lines.append("")
    lines.append("## 三、老化指标")
    lines.append("")
    cap = result["aging_summary"]["capacity"]
    lines.append(f"- 循环数：{result['aging_summary']['cycle_count']}")
    lines.append(f"- 放电容量衰减斜率：{_fmt(cap['discharge_capacity_slope_ah_per_cycle'], 6)} Ah/cycle"
                 f"（{_fmt(cap['discharge_capacity_slope_pct_per_cycle'], 4)} %/cycle）")
    lines.append(f"- 充电容量斜率：{_fmt(cap['charge_capacity_slope_ah_per_cycle'], 6)} Ah/cycle")
    lines.append(f"- 容量保持率（末/首放电容量）：{_fmt(cap['capacity_retention_pct'], 3)} %")
    lines.append(f"- 库伦效率斜率：{_fmt(cap['coulombic_efficiency_slope_per_cycle'], 8)} /cycle")
    for br, cn in (("charge", "充电"), ("discharge", "放电")):
        dom = result["aging_summary"]["peak_drift"][br]["dominant"]
        lines.append(
            f"- {cn}主峰漂移：ΔV={_fmt(dom['drift_v'], 4)} V，斜率={_fmt(dom['slope_v_per_cycle'], 6)} V/cycle，"
            f"峰高斜率={_fmt(dom['slope_height_per_cycle'], 6)} (Ah/V)/cycle（{len(dom['points'])} 个循环检出）"
        )
        for t in result["aging_summary"]["peak_drift"][br]["tracks"]:
            lines.append(
                f"  - 跟踪参考峰 {_fmt(t['ref_v'], 4)} V：匹配 {t['matched_cycles']} 个循环，"
                f"ΔV={_fmt(t['drift_v'], 4)} V，斜率={_fmt(t['slope_v_per_cycle'], 6)} V/cycle"
            )
    lines.append("")
    lines.append("## 四、告警")
    lines.append("")
    wlist = list(result["warnings"])
    for c in result["cycles"]:
        for w in c["warnings"]:
            wlist.append(f"[{c['id']}] {w}")
    if wlist:
        for w in wlist:
            lines.append(f"- {w}")
    else:
        lines.append("- 无")
    lines.append("")
    lines.append("## 五、假设与未评估项")
    lines.append("")
    for a in result["assumptions"]:
        lines.append(f"- {a}")
    for n in result["not_evaluated"]:
        lines.append(f"- {n}")
    lines.append("")
    lines.append(f"> 免责声明：{result['disclaimer']}")
    lines.append("")
    return "\n".join(lines)


def write_curve_csv(path: Path, result) -> None:
    rows = []
    for c in result["cycles"]:
        for br in ("charge", "discharge"):
            curve = c["dqdv"][br]["curve"]
            if not curve:
                continue
            for p in curve:
                rows.append([
                    c["source"], c["id"], c["cycle"], br,
                    p["v"], p["dqdv"], p["q"], p["n"],
                ])

    def fmt(v):
        if v is None:
            return ""
        return repr(float(v))

    try:
        with path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["source", "cycle_id", "cycle", "branch", "v", "dqdv_ah_per_v", "q_ah", "bin_count"])
            for r in rows:
                writer.writerow([r[0], r[1], r[2], r[3], fmt(r[4]), fmt(r[5]), fmt(r[6]), r[7]])
    except OSError as exc:
        raise RuntimeError(f"无法写入 CSV 文件 {path}：{exc.strerror or exc}") from exc


def render_human(result) -> str:
    lines = []
    lines.append(f"{TOOL_NAME} {TOOL_VERSION}：共分析 {len(result['cycles'])} 个循环")
    for c in result["cycles"]:
        lines.append(
            f"- 循环 {c['id']}：Q_chg={_fmt(c['charge']['capacity_ah'])} Ah, "
            f"Q_dis={_fmt(c['discharge']['capacity_ah'])} Ah, "
            f"CE={_fmt(c['coulombic_efficiency'])}, EE={_fmt(c['energy_efficiency'])}"
        )
        for br, cn in (("charge", "充电"), ("discharge", "放电")):
            peaks = c["dqdv"][br]["peaks"]
            pk_txt = "; ".join(f"V={_fmt(p['v'])} V H={_fmt(p['height'])}" for p in peaks) or "无"
            lines.append(f"    {cn}峰：{pk_txt}")
        if c.get("specific"):
            sp = c["specific"]
            lines.append(
                f"    比容量：充电 {_fmt(sp['charge_capacity_mah_per_g'], 3)} mAh/g，"
                f"放电 {_fmt(sp['discharge_capacity_mah_per_g'], 3)} mAh/g；"
                f"比能量：放电 {_fmt(sp['discharge_energy_wh_per_kg'], 3)} Wh/kg"
            )
    aging = result["aging_summary"]
    cap = aging["capacity"]
    lines.append(
        f"老化：放电容量斜率 {_fmt(cap['discharge_capacity_slope_ah_per_cycle'], 6)} Ah/cycle"
        f"（{_fmt(cap['discharge_capacity_slope_pct_per_cycle'], 4)} %/cycle），"
        f"保持率 {_fmt(cap['capacity_retention_pct'], 3)} %"
    )
    for br, cn in (("charge", "充电"), ("discharge", "放电")):
        dom = aging["peak_drift"][br]["dominant"]
        lines.append(
            f"    {cn}主峰：ΔV={_fmt(dom['drift_v'], 4)} V，斜率={_fmt(dom['slope_v_per_cycle'], 6)} V/cycle"
        )
    wtot = len(result["warnings"]) + sum(len(c["warnings"]) for c in result["cycles"])
    lines.append(f"告警：{wtot} 条；未评估项：{len(result['not_evaluated'])} 条（详见 JSON/Markdown 输出）")
    return "\n".join(lines)


def build_parser():
    p = argparse.ArgumentParser(
        prog="battery_dqdv.py",
        description=(
            "电池充放电循环 CSV 分析（纯标准库）：容量、库伦效率、能量效率、dQ/dV 增量容量峰位与老化指标。"
            "退出码：0 成功；2 参数/输入数据错误；1 运行期（如写文件）错误。"
        ),
    )
    p.add_argument("csv", nargs="+", help="一个或多个循环 CSV 文件")
    p.add_argument("--time-col", help="时间列名（默认自动识别 time/time_s/时间 等）")
    p.add_argument("--voltage-col", help="电压列名（默认自动识别 voltage/电压 等）")
    p.add_argument("--current-col", help="电流列名（默认自动识别 current/电流 等；可缺省）")
    p.add_argument("--cycle-col", help="循环号列名（默认自动识别 cycle/循环号 等；缺省视为单循环）")
    p.add_argument("--capacity-col", help="容量/充放电电量列名（默认自动识别 capacity/容量/充放电电量 等）")
    p.add_argument("--mode-col", help="工步/充放电状态列名（默认自动识别 mode/工步/状态 等）")
    p.add_argument("--delimiter", choices=["auto", ",", ";", "tab"], default="auto",
                   help="CSV 分隔符（默认 auto：按表头行自动检测逗号/制表符/分号）")
    p.add_argument("--time-unit", choices=["s", "min", "h"], default="s", help="时间列单位（默认 s）")
    p.add_argument("--capacity-unit", choices=["auto", "Ah", "mAh"], default="auto",
                   help="容量列单位（默认 auto：列名含 mah 时按 mAh，否则 Ah）")
    p.add_argument("--capacity-source", choices=["auto", "current", "column"], default="auto",
                   help="容量来源：auto 有容量列用容量列否则电流积分；current 强制电流积分；column 强制容量列")
    p.add_argument("--positive", choices=["charge", "discharge"], default="charge",
                   help="电流正方向含义（默认 charge：正电流为充电）")
    p.add_argument("--current-deadband", type=float, default=1e-6,
                   help="电流死区（A），|I| 不大于该值视为静置（默认 1e-6）")
    p.add_argument("--smooth-window", type=int, default=5,
                   help="dQ/dV 平滑滑动平均窗口点数（奇数，>=1；1 表示不平滑；默认 5）")
    p.add_argument("--dv", type=float, default=0.01,
                   help="dQ/dV 电压分箱宽度（V，>0 时按电压分箱后差分；0 表示按采样点直接差分；默认 0.01）")
    p.add_argument("--peak-min-height", type=float, default=0.0, help="dQ/dV 峰最小峰高（Ah/V，默认 0）")
    p.add_argument("--peak-min-prominence", type=float, default=None,
                   help="dQ/dV 峰最小突出度（Ah/V）；默认 auto：取该分支曲线高度范围的 2%%；显式传 0 表示不按突出度过滤")
    p.add_argument("--peak-min-distance-v", type=float, default=0.0, help="相邻峰最小电压间隔（V，默认 0 不抑制）")
    p.add_argument("--match-tolerance-v", type=float, default=0.05, help="跨循环峰位匹配电压容差（V，默认 0.05）")
    p.add_argument("--active-mass-g", type=float, default=None,
                   help="活性物质质量（g，正数，可选）；给出后额外输出克容量（mAh/g）与比能量（Wh/kg）")
    p.add_argument("--curve", choices=["embed", "none"], default="embed",
                   help="JSON 中是否内嵌 dQ/dV 曲线数组（embed 默认；none 仅保留峰与统计）")
    p.add_argument("--json", action="store_true", help="向 stdout 输出完整 JSON 结果（不混入人类摘要）")
    p.add_argument("--out-json", metavar="PATH", help="将 JSON 结果写入文件")
    p.add_argument("--out-md", metavar="PATH", help="将中文 Markdown 报告写入文件")
    p.add_argument("--out-csv", metavar="PATH", help="将 dQ/dV 曲线点写入 CSV 文件")
    p.add_argument("--quiet", action="store_true", help="不输出人类可读摘要（--json 时仍输出 JSON）")
    p.add_argument("--version", action="version", version=f"{TOOL_NAME} {TOOL_VERSION}")
    return p


def _validate_args(args):
    def bad(msg):
        raise InputError(msg)
    if args.smooth_window < 1:
        bad(f"--smooth-window 必须 >= 1（当前 {args.smooth_window}）")
    if args.smooth_window % 2 == 0:
        bad(f"--smooth-window 必须为奇数（当前 {args.smooth_window}）")
    if args.dv < 0 or not math.isfinite(args.dv):
        bad(f"--dv 必须 >= 0（当前 {args.dv}）")
    if args.peak_min_height < 0:
        bad(f"--peak-min-height 必须 >= 0（当前 {args.peak_min_height}）")
    if args.peak_min_prominence is not None and args.peak_min_prominence < 0:
        bad(f"--peak-min-prominence 必须 >= 0（当前 {args.peak_min_prominence}）")
    if args.peak_min_distance_v < 0:
        bad(f"--peak-min-distance-v 必须 >= 0（当前 {args.peak_min_distance_v}）")
    if args.match_tolerance_v < 0:
        bad(f"--match-tolerance-v 必须 >= 0（当前 {args.match_tolerance_v}）")
    if args.current_deadband < 0:
        bad(f"--current-deadband 必须 >= 0（当前 {args.current_deadband}）")
    if args.active_mass_g is not None and (not math.isfinite(args.active_mass_g) or args.active_mass_g <= 0):
        bad(f"--active-mass-g 必须为正数（当前 {args.active_mass_g}）")


def build_opts(args):
    return {
        "files": list(args.csv),
        "time_col": args.time_col,
        "voltage_col": args.voltage_col,
        "current_col": args.current_col,
        "cycle_col": args.cycle_col,
        "capacity_col": args.capacity_col,
        "mode_col": args.mode_col,
        "delimiter": args.delimiter,
        "time_unit": args.time_unit,
        "capacity_unit": args.capacity_unit,
        "capacity_source": args.capacity_source,
        "positive": args.positive,
        "current_deadband": args.current_deadband,
        "smooth_window": args.smooth_window,
        "dv": args.dv,
        "peak_min_height": args.peak_min_height,
        "peak_min_prominence": args.peak_min_prominence,
        "peak_min_distance_v": args.peak_min_distance_v,
        "match_tolerance_v": args.match_tolerance_v,
        "curve": args.curve,
        "active_mass_g": args.active_mass_g,
    }


def _write_text(path: Path, text: str, what: str):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"无法写入{what}文件 {path}：{exc.strerror or exc}") from exc


def main(argv=None):
    enable_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        _validate_args(args)
        opts = build_opts(args)
        result = analyze(opts)
    except InputError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_INPUT
    except RuntimeError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_RUNTIME
    try:
        if args.out_json:
            text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
            _write_text(Path(args.out_json), text, "JSON")
        if args.out_md:
            _write_text(Path(args.out_md), render_markdown(result), "Markdown")
        if args.out_csv:
            write_curve_csv(Path(args.out_csv), result)
    except RuntimeError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return EXIT_RUNTIME
    except ValueError as exc:
        print(f"错误：JSON 序列化失败（结果含非有限数值）：{exc}", file=sys.stderr)
        return EXIT_RUNTIME
    if not args.quiet and not args.json:
        print(render_human(result))
    if args.json:
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
