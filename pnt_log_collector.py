import io
import json
import re
from datetime import datetime
import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(
    page_title="PNT Log Report",
    page_icon=None,
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
    .stTabs [data-baseweb="tab-list"] { gap: 12px; flex-wrap: wrap; }
    .stTabs [data-baseweb="tab"] { height: 42px; font-weight: 600; font-size: 14px; }
    [data-testid="stMetricValue"] { font-size: 1.4rem !important; }
    div[data-testid="stHorizontalBlock"] { align-items: stretch; }
    .hmi-panel {
        border: 1px solid rgba(148, 163, 184, 0.28);
        border-radius: 10px;
        padding: 12px 14px;
        margin-bottom: 12px;
        background: rgba(15, 23, 42, 0.35);
    }
    .hmi-panel-title {
        font-size: 13px;
        font-weight: 700;
        letter-spacing: 0.3px;
        margin-bottom: 8px;
        color: #93c5fd;
        border-bottom: 1px solid rgba(148, 163, 184, 0.2);
        padding-bottom: 4px;
    }
    .hmi-grid {
        display: grid;
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: 8px;
    }
    .hmi-col-hdr {
        font-size: 11.5px;
        font-weight: 700;
        color: #7dd3fc;
        padding: 2px 6px;
        border-bottom: 1px solid rgba(148, 163, 184, 0.22);
    }
    .hmi-divider {
        grid-column: 1 / -1;
        border-top: 1px dashed rgba(148, 163, 184, 0.35);
        margin: 4px 0 2px;
    }
    .hmi-cell {
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding: 7px 10px;
        border-radius: 7px;
        background: rgba(30, 41, 59, 0.65);
        border: 1px solid rgba(148, 163, 184, 0.16);
        font-size: 12.5px;
    }
    .hmi-cell.warn {
        border-color: rgba(245, 158, 11, 0.75);
        background: rgba(120, 53, 15, 0.35);
    }
    .hmi-name { color: #cbd5e1; padding-right: 8px; word-break: break-word; }
    .hmi-val { font-weight: 700; color: #f8fafc; white-space: nowrap; font-variant-numeric: tabular-nums; }
    .hmi-val.warn { color: #fbbf24; }
</style>
""", unsafe_allow_html=True)


# ==============================================================================
# 缩放清单（÷10 与 ÷100 分离；阀开关速度与参考点保持原值）
# ==============================================================================
def _norm_col_key(name: str) -> str:
    return re.sub(r"\s+", "", str(name).strip().lower())


RAW_DIV100_COLS = [
    "Pump Speed A", "Pump Speed B",
    "A Supply Valve Open", "A Supply Valve Close",
    "A Return Valve Open", "A Return Valve Close",
    "B Supply Valve Open", "B Supply Valve Close",
    "B Return Valve Open", "B Return Valve Close",
]
DIV100_NORM_SET = {_norm_col_key(c) for c in RAW_DIV100_COLS}

RAW_DIV10_COLS = [
    "Line Speed",
    "Die Gap A OS", "Die Gap A DS", "Die Gap B OS", "Die Gap B DS",
    "A Chilling SV", "A Chilling PV", "B Chilling SV", "B Chilling PV",
    "UW Dancer", "A-Out Dancer", "B-In Dancer", "B-Out Dancer", "Out Dancer", "RW Dancer",
    "UW EPC Offset", "A-Coater CPC Offset", "A-Out CPC Offset",
    "B-Coater CPC Offset", "B-Out CPC Offset", "RW EPC Offset",
    "L1 SV", "L1 Correct", "L2 SV", "L2 Correct", "L3 SV", "L3 Correct", "L4 SV", "L4 Correct",
    "A1 Coating", "A1 Non Coating", "A1 Coating Offset", "A1 Non Coating Offset",
    "B1 Coating", "B1 Non Coating", "B1 Mismatch",
    "B1 Coating Offset", "B1 Non Coating Offset", "B1 Mismatch Offset",
    "A Coating Length", "B Coating Length",
]
for _side in ("A", "B"):
    for _z in range(1, 9):
        RAW_DIV10_COLS.extend([
            f"{_side}{_z} PV TEMP", f"{_side}{_z} Reading TEMP", f"{_side}{_z} SV TEMP",
            f"{_side}{_z} DIF Presssure", f"{_side}{_z} DIF Pressure", f"{_side}{_z} Humidity",
        ])
DIV10_NORM_SET = {_norm_col_key(c) for c in RAW_DIV10_COLS}


def is_valve_pos_col(col_name: str) -> bool:
    return bool(re.match(r"^[ab](supply|return)valve(open|close)$", _norm_col_key(col_name)))


def is_coating_valve_col(col_name: str) -> bool:
    nk = _norm_col_key(col_name)
    patterns = [
        r"^[ab](supply|return)(open|close)#[12]speed$",
        r"^[ab](supply|return)referencepoint$",
        r"^[ab](supply|return)valve(open|close)$",
        r"^[ab](start|end)offset#[1-9]\d*$",
    ]
    if any(re.match(p, nk) for p in patterns):
        return True
    return any(
        k in nk
        for k in ["valveopen", "valveclose", "referencepoint", "open#1speed", "open#2speed", "close#1speed", "close#2speed"]
    )


def is_drying_dif_pressure_col(col_name: str) -> bool:
    nk = _norm_col_key(col_name)
    return ("difpress" in nk) or ("压差" in str(col_name))


def is_baking_param_col(col_name: str) -> bool:
    nk = _norm_col_key(col_name)
    if "readingtemp" in nk or is_drying_dif_pressure_col(col_name):
        return False
    if any(k in nk for k in ["pvtemp", "svtemp", "烘箱温度", "温度pv", "温度sv", "供应鼓风机", "排气鼓风机", "鼓风机"]):
        return True
    return bool(re.match(r"^[ab][1-8](supply|exhaust)(?:[._]\d+)?$", nk))


def classify_valve_side(col_name: str) -> str:
    s = str(col_name).strip().upper()
    if s.startswith("A"):
        return "A"
    if s.startswith("B"):
        return "B"
    return "OTHER"


I18N = {
    "zh": {
        "sb_pipe": "数据源", "pipe_new": "Plant4", "pipe_old": "Plant3",
        "page_title_p4": "Plant4 · 稳态工艺报表与异常排查", "page_title_p3": "Plant3 · 稳态工艺报表",
        "sb_import_p4": "Plant4 导入", "sb_import_p3": "Plant3 导入",
        "sb_upload": "导入 Log (.xlsx / .csv)", "sb_upload_new": "导入 Log (.xlsx / .csv)",
        "sb_append": "多文件追加合并", "sb_scale_div10": "自动单位换算",
        "sb_custom_model": "自定义产品型号", "sb_custom_model_ph": "如 HE / 7A / DQ / XK",
        "sb_reset": "恢复示例数据", "sb_clear_new": "清空缓存",
        "sb_plan_rule": "计划号规则", "sb_strip": "忽略开头无意义符号（保留 +、-）",
        "sb_pos": "正极首字符", "sb_neg": "负极首字符",
        "exp_map": "字段映射", "plan_col": "计划号列", "time_col": "时间列",
        "exp_steady": "稳态过滤规则", "spd_col": "线速度列", "none_opt": "无",
        "min_spd": "最低稳态线速度", "spd_tol": "线速度偏离 (±)", "max_jump": "最大线速度跳变",
        "gap_cols": "刀距/位置列", "gap_tol": "刀距偏离 (±)", "max_gap_jump": "最大刀距跳变",
        "pump_cols": "泵速列", "max_pump_jump": "最大泵速跳变", "buf_rows": "缓冲点数",
        "watch_cols": "波动监控列", "roll_win": "滚动窗口", "max_std": "最大波动率 (std/mean)",
        "split_file": "按文件拆分汇总", "group_plan": "按计划号拆分汇总",
        "flt_file": "来源文件", "flt_pol": "极性", "flt_mod": "产品型号", "flt_plan": "计划号",
        "exp_chart_cfg": "温度(y1)与风频(y2)双轴设置",
        "temp_cfg_title": "**温度曲线（主坐标 y1 · ℃）**", "temp_sel": "温度参数",
        "fan_cfg_title": "**风频 / 鼓风机曲线（次坐标 y2 · RPM/Hz）**", "fan_sel": "风频/鼓风机参数",
        "apply_chart": "确认绘制", "render_mode": "渲染模式",
        "mode_focus": "单型号聚焦", "mode_all": "全部型号",
        "tabs": ["型号报表", "汇总表", "过滤记录", "明细与导出"],
        "p4_main_tabs": ["稳态工艺报表", "涂布异常专项排查"],
        "pick_model": "产品型号", "model_prefix": "型号",
        "core_param_title": "线速度、泵速度与刀距", "tension_title": "张力参数",
        "valve_title": "涂布阀参数（HMI 结果视图）",
        "temp_fan_chart_title": "烘箱温度(y1)与风频(y2) 1~8 节",
        "temp_fan_table_title": "烘箱温度与风频汇总表 (Z1~Z8)",
        "dif_zone_title": "烘烤压差 1~8 节（过程参数·无设定）",
        "gen_vis": "生成 {m} 报表", "dl_vis": "下载 {m} 报表 (.html)",
        "rep_title": "稳态工艺报表 · {m}",
        "show_pt_vals": "显示数据点数值",
        "robust_y": "抗尖峰纵坐标（分位数兜底，保留全量点）",
        "y_min": "Y下限", "y_max": "Y上限",
        "exp_y_panels": "各子图自定义 Y 轴范围（留空自动）",
    },
    "en": {
        "sb_pipe": "Source", "pipe_new": "Plant4", "pipe_old": "Plant3",
        "page_title_p4": "Plant4 · Steady Report & Anomaly", "page_title_p3": "Plant3 · Steady Report",
        "sb_import_p4": "Plant4 Import", "sb_import_p3": "Plant3 Import",
        "sb_upload": "Import Log (.xlsx / .csv)", "sb_upload_new": "Import Log (.xlsx / .csv)",
        "sb_append": "Append files", "sb_scale_div10": "Auto unit scaling",
        "sb_custom_model": "Custom Model Code", "sb_custom_model_ph": "e.g. HE / 7A / DQ / XK",
        "sb_reset": "Reset demo", "sb_clear_new": "Clear cache",
        "sb_plan_rule": "Plan Rules", "sb_strip": "Strip leading symbols (keep +, -)",
        "sb_pos": "Cathode prefix", "sb_neg": "Anode prefix",
        "exp_map": "Column Mapping", "plan_col": "Plan Column", "time_col": "Time Column",
        "exp_steady": "Steady Filter", "spd_col": "Line Speed", "none_opt": "None",
        "min_spd": "Min speed", "spd_tol": "Speed tol (±)", "max_jump": "Max speed jump",
        "gap_cols": "Gap columns", "gap_tol": "Gap tol (±)", "max_gap_jump": "Max gap jump",
        "pump_cols": "Pump columns", "max_pump_jump": "Max pump jump", "buf_rows": "Buffer rows",
        "watch_cols": "Watch columns", "roll_win": "Window", "max_std": "Max std/mean",
        "split_file": "Split by file", "group_plan": "Split by plan",
        "flt_file": "File", "flt_pol": "Polarity", "flt_mod": "Model", "flt_plan": "Plan",
        "exp_chart_cfg": "Temp (y1) & Blower Freq (y2)",
        "temp_cfg_title": "**Temperature (Primary y1 · ℃)**", "temp_sel": "Temp series",
        "fan_cfg_title": "**Blower / Freq (Secondary y2 · RPM/Hz)**", "fan_sel": "Blower/Freq series",
        "apply_chart": "Apply", "render_mode": "Render mode",
        "mode_focus": "Single model", "mode_all": "All models",
        "tabs": ["Model Report", "Summary", "Filtered", "Export"],
        "p4_main_tabs": ["Steady Report", "Anomaly Inspector"],
        "pick_model": "Model", "model_prefix": "Model",
        "core_param_title": "Speed, Pump & Gap", "tension_title": "Tension",
        "valve_title": "Coating Valves (HMI View)",
        "temp_fan_chart_title": "Oven Temp (y1) & Blower (y2) Zones 1–8",
        "temp_fan_table_title": "Oven Temp & Blower Summary (Z1–Z8)",
        "dif_zone_title": "DIF Pressure Zones 1–8 (Process only)",
        "gen_vis": "Build {m} Report", "dl_vis": "Download {m} (.html)",
        "rep_title": "Steady Report · {m}",
        "show_pt_vals": "Show data point values",
        "robust_y": "Spike-safe Y-axis (percentile fallback, keep all points)",
        "y_min": "Y min", "y_max": "Y max",
        "exp_y_panels": "Per-panel Y-axis range (blank=auto)",
    },
}


def find_default_speed_col_idx(numeric_cols: list[str]) -> int:
    exclude_kw = ["阀", "泵", "关闭", "开启", "卷", "张力", "风机", "valve", "pump", "fan", "blower", "tension"]
    for i, c in enumerate(numeric_cols):
        cs = str(c).strip()
        if cs.lower() in {"线速度", "线速", "涂布速度", "主线速度", "line_speed", "linespeed", "line speed"}:
            return i
    for i, c in enumerate(numeric_cols):
        cs = str(c).strip()
        if any(k in cs.lower() for k in ["线速度", "线速", "涂布速度", "车速", "line speed"]) and not any(ex in cs.lower() for ex in exclude_kw):
            return i
    for i, c in enumerate(numeric_cols):
        cs = str(c).strip()
        if ("速度" in cs or "speed" in cs.lower()) and not any(ex in cs.lower() for ex in exclude_kw):
            return i
    return 0


def render_copyable_table(df: pd.DataFrame, key_prefix: str, lang: str = "zh", compact: bool = False):
    if df is None or df.empty:
        return
    if compact:
        row_h = 35
        height = min(max(len(df) * row_h + 42, 78), 640)
        st.dataframe(df, use_container_width=True, hide_index=True, height=height)
    else:
        st.dataframe(df, use_container_width=True, hide_index=True)
    tsv_text = df.to_csv(sep="\t", index=False, na_rep="")
    escaped_tsv = json.dumps(tsv_text)
    btn_txt = "Copy to Excel" if lang == "en" else "一键复制进 Excel"
    copied_txt = "Copied!" if lang == "en" else "已复制"
    err_txt = "Manual copy ->" if lang == "en" else "手动复制 ->"

    c_btn, c_fallback = st.columns([2.2, 7.8])
    with c_btn:
        components.html(
            f"""
            <style>
              * {{ box-sizing: border-box; margin: 0; padding: 0; }}
              body {{ background: transparent; display: flex; align-items: center; height: 42px; overflow: hidden; }}
              #cp_btn {{
                width: 100%; height: 38px; background: #2563eb; color: #ffffff;
                border: 1px solid #3b82f6; border-radius: 8px; padding: 0 14px;
                font-family: "Microsoft YaHei", "PingFang SC", sans-serif;
                font-size: 13.5px; font-weight: 600; line-height: 36px;
                white-space: nowrap; overflow: hidden; text-overflow: ellipsis; cursor: pointer;
              }}
              #cp_btn:hover {{ background: #1d4ed8; }}
            </style>
            <button id="cp_btn" onclick="copyTsv()">{btn_txt}</button>
            <script>
              const rawText = {escaped_tsv};
              function copyTsv() {{
                const btn = document.getElementById('cp_btn');
                if (navigator.clipboard && window.isSecureContext) {{
                  navigator.clipboard.writeText(rawText).then(() => {{
                    btn.innerText = "{copied_txt}"; btn.style.background = "#16a34a";
                    setTimeout(() => {{ btn.innerText = "{btn_txt}"; btn.style.background = "#2563eb"; }}, 2000);
                  }}).catch(() => fallbackCopy(btn));
                }} else {{ fallbackCopy(btn); }}
              }}
              function fallbackCopy(btn) {{
                const ta = document.createElement("textarea");
                ta.value = rawText; ta.style.position = "fixed"; ta.style.left = "-9999px";
                document.body.appendChild(ta); ta.focus(); ta.select();
                try {{ document.execCommand("copy"); btn.innerText = "{copied_txt}"; btn.style.background = "#16a34a"; }}
                catch (e) {{ btn.innerText = "{err_txt}"; btn.style.background = "#dc2626"; }}
                document.body.removeChild(ta);
                setTimeout(() => {{ btn.innerText = "{btn_txt}"; btn.style.background = "#2563eb"; }}, 2000);
              }}
            </script>
            """,
            height=42,
        )
    with c_fallback:
        with st.expander("TSV" if lang == "en" else "手动复制 (TSV)", expanded=False):
            st.text_area("TSV", value=tsv_text, height=90, key=f"tsv_fallback_{key_prefix}", label_visibility="collapsed")


def _nice_step(span: float, target_ticks: float = 5.0) -> float:
    if not np.isfinite(span) or span <= 0:
        return 1.0
    raw = span / max(target_ticks, 2.0)
    mag = 10.0 ** np.floor(np.log10(raw))
    norm = raw / mag
    step = 1.0 if norm <= 1.0 else (2.0 if norm <= 2.0 else (2.5 if norm <= 2.5 else (5.0 if norm <= 5.0 else 10.0)))
    return float(step * mag)


def _parse_optional_float(raw_txt: str) -> float | None:
    s = str(raw_txt or "").strip()
    if not s:
        return None
    try:
        v = float(s)
        return v if np.isfinite(v) else None
    except ValueError:
        return None


def _render_y_range_inputs(t, key_prefix: str, cols_container=None) -> tuple[float | None, float | None]:
    target = cols_container if cols_container is not None else st
    c1, c2 = target.columns(2)
    lo_txt = c1.text_input(t["y_min"], value="", key=f"{key_prefix}_ymin", placeholder="auto")
    hi_txt = c2.text_input(t["y_max"], value="", key=f"{key_prefix}_ymax", placeholder="auto")
    return _parse_optional_float(lo_txt), _parse_optional_float(hi_txt)


def smart_y_axis(vals, pad_ratio: float = 0.28, min_span: float = 2.0, robust_spike: bool = False, custom_range: tuple[float | None, float | None] | None = None):
    if custom_range is not None:
        c_lo, c_hi = custom_range
        if c_lo is not None and c_hi is not None and c_hi > c_lo:
            return [float(c_lo), float(c_hi)], _nice_step(float(c_hi - c_lo), target_ticks=5.0)

    arr = np.asarray(vals, dtype=float)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return None, None

    if robust_spike and arr.size >= 10:
        p_lo, p_hi = np.percentile(arr, [0.5, 99.5])
        iqr = float(np.percentile(arr, 75) - np.percentile(arr, 25))
        med = float(np.median(arr))
        if (arr.max() - p_hi) > max(iqr * 6.0, abs(med) * 0.15, 1.0) or (p_lo - arr.min()) > max(iqr * 6.0, abs(med) * 0.15, 1.0):
            vmin, vmax = float(p_lo), float(p_hi)
        else:
            vmin, vmax = float(arr.min()), float(arr.max())
    else:
        vmin, vmax = float(arr.min()), float(arr.max())

    if custom_range is not None:
        c_lo, c_hi = custom_range
        if c_lo is not None:
            vmin = float(c_lo)
        if c_hi is not None:
            vmax = float(c_hi)

    if np.isclose(vmin, vmax):
        dtick = _nice_step(max(abs(vmin) * 0.25, min_span), target_ticks=4.0)
        return [float(np.floor((vmin - dtick * 1.1) / dtick) * dtick), float(np.ceil((vmax + dtick * 1.5) / dtick) * dtick)], float(dtick)
    span = vmax - vmin
    margin = max(span * pad_ratio, min_span * 0.2)
    dtick = _nice_step(span + 2.0 * margin, target_ticks=5.0)
    low = np.floor((vmin - max(margin * 0.85, dtick * 0.6)) / dtick) * dtick
    high = np.ceil((vmax + max(margin * 1.45, dtick * 1.0)) / dtick) * dtick
    return [float(low), float(high)], float(dtick)


def series_with_time_gaps(df: pd.DataFrame, col: str, gap_factor: float = 2.5, min_gap_minutes: float = 5.0):
    y = pd.to_numeric(df[col], errors="coerce").astype(float)
    if "标准_时间" not in df.columns or not df["标准_时间"].notna().any():
        return np.arange(len(df)), y.tolist()

    ts = pd.to_datetime(df["标准_时间"], errors="coerce")
    diffs = ts.diff().dt.total_seconds().dropna()
    pos_diffs = diffs[diffs > 0]
    med_sec = float(pos_diffs.median()) if not pos_diffs.empty else 60.0
    gap_sec = max(min_gap_minutes * 60.0, med_sec * gap_factor)

    x_out, y_out = [], []
    prev_t = None
    for t_val, y_val in zip(ts, y):
        if pd.notna(prev_t) and pd.notna(t_val):
            if (t_val - prev_t).total_seconds() > gap_sec:
                x_out.append(prev_t + pd.Timedelta(seconds=1))
                y_out.append(np.nan)
        x_out.append(t_val)
        y_out.append(float(y_val) if pd.notna(y_val) else np.nan)
        if pd.notna(t_val):
            prev_t = t_val
    return x_out, y_out


def generate_demo_log_df() -> pd.DataFrame:
    rng = np.random.default_rng(42)
    configs = [
        ("+HE5QL06100-1-110603", "正极涂布(PNT)4#", "2026-11-08 08:00:00", 24, 35.0, 46.2, 102.0, False),
        ("+4B5QK30AY0-1-103003", "正极涂布(PNT)4#", "2026-11-01 08:00:00", 24, 28.0, 79.0, 130.0, True),
    ]
    rows = []
    zones = list(range(1, 9))
    for plan, mach, start_s, n_ts, spd_b, pump_b, temp_b, has_stop in configs:
        times = pd.date_range(start=start_s, periods=n_ts, freq="5min")
        for idx, t in enumerate(times):
            spd = 5.0 if (has_stop and idx in [8, 9]) else round(spd_b + rng.normal(0, 0.1), 2)
            pump = round(pump_b + rng.normal(0, 0.15), 2)
            gap = round(180.0 + rng.normal(0, 0.8), 2)
            t_shift = -18.0 if (has_stop and idx in [8, 9]) else rng.normal(0, 0.25)
            t_str, d_str = t.strftime("%Y-%m-%d %H:%M:%S"), t.strftime("%Y-%m-%d")
            kv = [("线速度", spd), ("A泵速度", pump), ("刀距", gap), ("放卷张力", 35.0), ("出料张力", 38.0)]
            for z in zones:
                up_pv = round(temp_b + 8 + z * 1.2 + t_shift, 1)
                low_pv = round(temp_b - 4 + z * 1.0 + t_shift, 1)
                kv.extend([
                    (f"A{z}烘箱温度PV", up_pv), (f"B{z}烘箱温度PV", low_pv),
                    (f"A{z}供应鼓风机", int(1550 + z * 40)), (f"B{z}供应鼓风机", int(1450 + z * 35)),
                    (f"NMP浓度A{z}", round(120 + z * 15, 1)), (f"NMP浓度B{z}", round(110 + z * 14, 1)),
                ])
            for p_name, p_val in kv:
                rows.append({"计划号": plan, "机台名称": mach, "工艺参数名称": p_name, "工艺参数值": p_val, "采集日期": d_str, "采集时间": t_str, "来源文件": "Demo"})
    return pd.DataFrame(rows)


def parse_plan_code(plan_val, strip_leading_symbols: bool, pos_chars: set, neg_chars: set):
    s = str(plan_val).strip().upper() if pd.notna(plan_val) else ""
    if not s:
        return "未知", "未填"
    clean_s = re.sub(r"^[\'\"*#_~`./\s]+", "", s) if strip_leading_symbols else s
    clean_s = clean_s or s
    first_ch = clean_s[0]
    polarity = "正极" if first_ch in pos_chars else ("负极" if first_ch in neg_chars else f"其他({first_ch})")
    model_code = clean_s[1:3] if len(clean_s) >= 3 else (clean_s[1:] if len(clean_s) > 1 else "未填")
    model_code = re.sub(r"[^A-Z0-9\u4e00-\u9fa5_-]", "", model_code) or "未填"
    return polarity, model_code


def read_uploaded_log_file(file_name: str, file_bytes: bytes) -> pd.DataFrame:
    lower_name = file_name.lower()
    if lower_name.endswith(".csv"):
        for enc in ["utf-8-sig", "gbk", "gb18030", "utf-8"]:
            try:
                return pd.read_csv(io.BytesIO(file_bytes), encoding=enc, low_memory=False)
            except Exception:
                continue
        return pd.read_csv(io.BytesIO(file_bytes), low_memory=False)
    xls = pd.ExcelFile(io.BytesIO(file_bytes))
    return pd.read_excel(io.BytesIO(file_bytes), sheet_name=xls.sheet_names[0])


def detect_long_format(df: pd.DataFrame):
    name_c = [c for c in df.columns if "工艺参数名称" in str(c) or str(c).strip() in {"参数名称", "param_name", "parameter"}]
    val_c = [c for c in df.columns if "工艺参数值" in str(c) or str(c).strip() in {"参数值", "param_value", "value"}]
    return (name_c[0], val_c[0]) if (name_c and val_c) else (None, None)


@st.cache_data(show_spinner=False)
def standardize_logs(raw_df, plan_col, time_col, strip_leading_symbols, pos_tuple, neg_tuple):
    pos_chars, neg_chars = set(pos_tuple), set(neg_tuple)
    df = raw_df.copy()
    if plan_col not in df.columns:
        plan_col = df.columns[0]
    if time_col not in df.columns:
        time_col = df.columns[min(1, len(df.columns) - 1)]
    df[plan_col] = df[plan_col].astype(str).str.strip()
    df[time_col] = pd.to_datetime(df[time_col], errors="coerce")
    if "来源文件" not in df.columns:
        df["来源文件"] = "未标注"

    param_name_col, param_val_col = detect_long_format(df)
    if param_name_col and param_val_col:
        df[param_name_col] = df[param_name_col].astype(str).str.strip()
        df["_val_num"] = pd.to_numeric(df[param_val_col], errors="coerce")
        mach_col = "机台名称" if "机台名称" in df.columns else None
        idx_cols = ["来源文件", plan_col, time_col] + ([mach_col] if mach_col else [])
        piv = df.pivot_table(index=idx_cols, columns=param_name_col, values="_val_num", aggfunc="mean").reset_index()
        piv.columns = [str(c).strip() for c in piv.columns]
        piv = piv.rename(columns={plan_col: "标准_计划号", time_col: "标准_时间"})
        if mach_col:
            piv = piv.rename(columns={mach_col: "机台名称"})
    else:
        piv = df.rename(columns={plan_col: "标准_计划号", time_col: "标准_时间"})

    seen, unique_cols = {}, []
    for c in piv.columns:
        c_str = str(c).strip()
        seen[c_str] = seen.get(c_str, -1) + 1
        unique_cols.append(c_str if seen[c_str] == 0 else f"{c_str}_{seen[c_str] + 1}")
    piv.columns = unique_cols

    parsed = piv["标准_计划号"].apply(lambda x: parse_plan_code(x, strip_leading_symbols, pos_chars, neg_chars))
    piv["极性"] = [p[0] for p in parsed]
    piv["产品型号"] = [p[1] for p in parsed]

    meta_cols = {"来源文件", "标准_计划号", "标准_时间", "机台名称", "采集日期", "极性", "产品型号", "是否稳态", "剔除原因"}
    numeric_cols = []
    for col in piv.columns:
        if col in meta_cols:
            continue
        conv = pd.to_numeric(piv[col], errors="coerce")
        if conv.notna().sum() > 0:
            piv[col] = conv
            numeric_cols.append(col)
    numeric_cols = list(dict.fromkeys(numeric_cols))
    piv = piv.sort_values(["标准_计划号", "标准_时间"], na_position="last").reset_index(drop=True)
    return piv, numeric_cols


def infer_device_log_polarity(df: pd.DataFrame) -> str:
    nmp_cols = [c for c in df.columns if "nmp" in str(c).lower()]
    hum_cols = [c for c in df.columns if any(k in str(c).lower() for k in ["humidity", "dew", "rh", "湿度", "露点"])]
    nmp_score = float(df[nmp_cols].apply(pd.to_numeric, errors="coerce").fillna(0.0).abs().sum().sum()) if nmp_cols else 0.0
    hum_score = float(df[hum_cols].apply(pd.to_numeric, errors="coerce").fillna(0.0).abs().sum().sum()) if hum_cols else 0.0
    if nmp_score > 0 and nmp_score >= hum_score:
        return "正极"
    if hum_score > 0:
        return "负极"
    return "未知"


def parse_device_timestamp(df: pd.DataFrame, time_col: str) -> pd.Series:
    if "Date" in df.columns and "Time" in df.columns:
        combined = df["Date"].astype(str).str.strip() + " " + df["Time"].astype(str).str.strip()
        ts = pd.to_datetime(combined, format="%y/%m/%d %H:%M:%S", errors="coerce")
        if ts.isna().mean() > 0.5:
            ts = pd.to_datetime(combined, errors="coerce")
        return ts
    return pd.to_datetime(df[time_col], errors="coerce")


@st.cache_data(show_spinner=False)
def standardize_new_device_logs(raw_df: pd.DataFrame, time_col: str, apply_div10: bool = True, custom_model: str = "", cache_ver: int = 11):
    _ = cache_ver
    df = raw_df.copy()
    if "来源文件" not in df.columns:
        df["来源文件"] = "未标注"
    custom_model_clean = str(custom_model or "").strip().upper()
    parts = []
    for src_file, sub in df.groupby("来源文件", dropna=False, sort=False):
        s = sub.copy()
        pol = infer_device_log_polarity(s)
        stem = re.sub(r"\.[^.]+$", "", str(src_file))
        s["标准_计划号"] = f"DEV_{stem}"
        s["极性"] = pol
        s["产品型号"] = custom_model_clean if custom_model_clean else stem
        t_col = time_col if time_col in s.columns else s.columns[0]
        s["标准_时间"] = parse_device_timestamp(s, t_col)
        parts.append(s)
    piv = pd.concat(parts, ignore_index=True, sort=False) if parts else pd.DataFrame()
    meta_cols = {"来源文件", "标准_计划号", "标准_时间", "机台名称", "采集日期", "Date", "Time", "极性", "产品型号", "是否稳态", "剔除原因"}
    numeric_cols, scaled_cols = [], []
    for col in piv.columns:
        if col in meta_cols or str(col).startswith("Unnamed"):
            continue
        conv = pd.to_numeric(piv[col], errors="coerce")
        if conv.notna().sum() > 0:
            nk = _norm_col_key(col)
            if apply_div10 and (nk in DIV100_NORM_SET or is_valve_pos_col(col)):
                conv = conv / 100.0
                scaled_cols.append(f"{col} (/100)")
            elif apply_div10 and nk in DIV10_NORM_SET:
                conv = conv / 10.0
                scaled_cols.append(f"{col} (/10)")
            piv[col] = conv
            numeric_cols.append(col)
    numeric_cols = list(dict.fromkeys(numeric_cols))
    piv = piv.sort_values(["标准_计划号", "标准_时间"], na_position="last").reset_index(drop=True)
    return piv, numeric_cols, scaled_cols


@st.cache_data(show_spinner=False)
def filter_unstable_segments(
    df, speed_col, min_speed, spd_tol, max_speed_jump,
    gap_tuple, gap_tol, max_gap_jump, pump_tuple, max_pump_jump,
    buffer_rows, watch_tuple, rolling_win, max_std_ratio,
) -> pd.DataFrame:
    out = df.copy()
    n = len(out)
    if n == 0:
        out["是否稳态"] = pd.Series(dtype=bool)
        out["剔除原因"] = pd.Series(dtype=str)
        return out
    reasons = [[] for _ in range(n)]
    for _, grp_idx in out.groupby(["来源文件", "标准_计划号"], dropna=False).groups.items():
        idxs = list(grp_idx)
        sub = out.loc[idxs]
        if speed_col and speed_col in sub.columns:
            spd = sub[speed_col]
            for pos_i, r_idx in enumerate(idxs):
                if pd.isna(spd.iloc[pos_i]) or spd.iloc[pos_i] < min_speed:
                    reasons[r_idx].append(f"速度<{min_speed}")
            running_spd = spd[spd >= min_speed].dropna()
            if len(running_spd) > 0:
                ref_spd = float(running_spd.mode().iloc[0]) if not running_spd.mode().empty else float(running_spd.median())
                tol_mask = spd.notna() & (spd >= min_speed) & ((spd - ref_spd).abs() > spd_tol)
                for pos_i, r_idx in enumerate(idxs):
                    if bool(tol_mask.iloc[pos_i]):
                        reasons[r_idx].append(f"偏离({ref_spd:.1f})>±{spd_tol}")
            jump_mask = spd.diff().abs() > max_speed_jump
            for pos_i, r_idx in enumerate(idxs):
                if bool(jump_mask.iloc[pos_i]):
                    reasons[r_idx].append(f"跳变>{max_speed_jump}")
        for g_col in gap_tuple:
            if g_col in sub.columns:
                gap_s = sub[g_col]
                valid_gap = gap_s.dropna()
                if len(valid_gap) > 0:
                    ref_gap = float(valid_gap.mode().iloc[0]) if not valid_gap.mode().empty else float(valid_gap.median())
                    gap_out = gap_s.isna() | ((gap_s - ref_gap).abs() > gap_tol)
                    for pos_i, r_idx in enumerate(idxs):
                        if bool(gap_out.iloc[pos_i]):
                            reasons[r_idx].append(f"{g_col}偏离>±{gap_tol}")
                gap_jump = gap_s.diff().abs() > max_gap_jump
                for pos_i, r_idx in enumerate(idxs):
                    if bool(gap_jump.iloc[pos_i]):
                        reasons[r_idx].append(f"{g_col}跳变>{max_gap_jump}")
        for p_col in pump_tuple:
            if p_col in sub.columns:
                pump_jump = sub[p_col].diff().abs() > max_pump_jump
                for pos_i, r_idx in enumerate(idxs):
                    if bool(pump_jump.iloc[pos_i]):
                        reasons[r_idx].append(f"{p_col}跳变>{max_pump_jump}")
        for w_col in watch_tuple:
            if w_col in sub.columns:
                s_val = sub[w_col]
                r_std = s_val.rolling(window=rolling_win, min_periods=max(2, rolling_win // 2)).std()
                s_mean = s_val.abs().rolling(window=rolling_win, min_periods=max(2, rolling_win // 2)).mean().replace(0, np.nan)
                rel_fluct = (r_std / s_mean) > max_std_ratio
                for pos_i, r_idx in enumerate(idxs):
                    if bool(rel_fluct.iloc[pos_i]):
                        reasons[r_idx].append(f"{w_col}波动")
    raw_unstable = {i for i, r_list in enumerate(reasons) if r_list}
    if buffer_rows > 0 and raw_unstable:
        for _, grp_idx in out.groupby(["来源文件", "标准_计划号"], dropna=False).groups.items():
            idxs = list(grp_idx)
            for p in [i for i, r_idx in enumerate(idxs) if r_idx in raw_unstable]:
                for q in range(max(0, p - buffer_rows), min(len(idxs), p + buffer_rows + 1)):
                    r_idx = idxs[q]
                    if r_idx not in raw_unstable and "缓冲" not in reasons[r_idx]:
                        reasons[r_idx].append("缓冲")
    out["剔除原因"] = ["; ".join(r_list) if r_list else "稳态" for r_list in reasons]
    out["是否稳态"] = out["剔除原因"] == "稳态"
    return out


def discover_zone_item_types(numeric_cols: list[str], kind: str, max_zones: int = 8) -> list[str]:
    found = []
    zone_pat = "|".join(str(z) for z in range(1, max_zones + 1))
    temp_kw = ("烘箱温度", "温度pv", "温度sv", "temp")
    fan_exclude_kw = ("valve", "pressure", "presssure", "speed", "return", "open", "close", "offset", "cpc", "epc", "阀", "压力", "速度")
    for col in numeric_cols:
        c = str(col).strip()
        cl = re.sub(r"\s+", " ", c.lower())
        if kind == "temp" and any(k in cl for k in temp_kw):
            m = re.match(rf"^[ab]?[\s_-]*(?:{zone_pat})[\s_-]*(.+)$", c, flags=re.I)
            norm = m.group(1).strip() if m else re.sub(rf"^[ab]?({zone_pat})\s*", "", c, flags=re.I).strip()
            norm = re.sub(r"\s*\.\s*(\d+)$", r" .\1", norm)
            if norm and norm not in found:
                found.append(norm)
        elif kind == "fan":
            if any(k in cl for k in ("供应鼓风机", "排气鼓风机", "鼓风机")):
                m = re.match(rf"^[ab]?[\s_-]*(?:{zone_pat})[\s_-]*(.+)$", c, flags=re.I)
                norm = m.group(1).strip() if m else re.sub(rf"[\s_-]*[ab]?[\s_-]*(?:{zone_pat})$", "", c, flags=re.I).strip()
                norm = re.sub(r"\s*\.\d+$", "", norm).strip()
                if norm and norm not in found:
                    found.append(norm)
                continue
            if any(ex in cl for ex in fan_exclude_kw):
                continue
            m_fan = re.match(rf"^[ab][\s_-]*(?:{zone_pat})[\s_-]*(supply|exhaust)(?:\s*\.\d+)?$", c, flags=re.I)
            if m_fan:
                norm = m_fan.group(1).capitalize()
                if norm not in found:
                    found.append(norm)
    return found


def _find_col_by_norm(columns, candidates: list[str]) -> str | None:
    norm_map = {_norm_col_key(c): c for c in columns}
    for cand in candidates:
        nk = _norm_col_key(cand)
        if nk in norm_map:
            return norm_map[nk]
    return None


def _build_series_ts_chart(
    df: pd.DataFrame, cols: list[str], title: str, y_label: str,
    tol_band: float | None = None, height: int = 330,
    robust_spike: bool = False, custom_range: tuple[float | None, float | None] | None = None,
):
    valid = [c for c in cols if c in df.columns]
    if not valid:
        return None
    fig = go.Figure()
    all_vals = []
    for c in valid:
        xg, yg = series_with_time_gaps(df, c)
        all_vals.extend([v for v in yg if np.isfinite(v)])
        fig.add_trace(go.Scatter(x=xg, y=yg, name=c, mode="lines+markers", marker=dict(size=4), connectgaps=False))
    if tol_band is not None:
        tb = abs(float(tol_band))
        all_vals.extend([tb, -tb])
    y_rng, dt_y = smart_y_axis(all_vals, pad_ratio=0.25, min_span=1.0, robust_spike=robust_spike, custom_range=custom_range)
    if tol_band is not None:
        tb = abs(float(tol_band))
        fig.add_hline(y=0.0, line_dash="solid", line_color="#22c55e", line_width=1.4)
        fig.add_hline(y=tb, line_dash="dash", line_color="#ef4444")
        fig.add_hline(y=-tb, line_dash="dash", line_color="#ef4444")
    y_cfg = dict(title=y_label, showgrid=True, zeroline=False)
    if y_rng is not None:
        y_cfg["range"], y_cfg["dtick"] = y_rng, dt_y
    fig.update_layout(
        title=title, yaxis=y_cfg, height=height, dragmode="pan", hovermode="x unified",
        margin=dict(t=52, b=95, l=65, r=25),
        legend=dict(orientation="h", yanchor="top", y=-0.22, xanchor="center", x=0.5),
    )
    return fig


def build_progress_binding_config(
    columns,
    polarity: str = "自动",
    mode_override: str = "自动",
    a_col_override: str | None = None,
    b_col_override: str | None = None,
) -> dict:
    cols = list(columns)
    a_len_col = _find_col_by_norm(cols, ["A Coating Length", "Coating Length A", "A面涂布长度"])
    b_len_col = _find_col_by_norm(cols, ["B Coating Length", "Coating Length B", "B面涂布长度"])
    a_cnt_col = _find_col_by_norm(cols, ["A Pattern Count", "Pattern Count A", "A面片数"])
    b_cnt_col = _find_col_by_norm(cols, ["B Pattern Count", "Pattern Count B", "B面片数"])

    pol_norm = str(polarity or "").strip()
    if mode_override == "自动":
        if "负" in pol_norm or "anode" in pol_norm.lower():
            resolved_mode = "pattern_count"
        elif "正" in pol_norm or "cathode" in pol_norm.lower():
            resolved_mode = "coating_length"
        else:
            resolved_mode = "coating_length" if (a_len_col or b_len_col) else "pattern_count"
    else:
        resolved_mode = mode_override

    if resolved_mode == "pattern_count":
        def_a, def_b, unit, label = a_cnt_col, b_cnt_col, "片", "Pattern Count"
    elif resolved_mode == "coating_length":
        def_a, def_b, unit, label = a_len_col, b_len_col, "m", "Coating Length"
    else:
        def_a, def_b, unit, label = a_len_col or a_cnt_col, b_len_col or b_cnt_col, "", "Custom"

    a_col = a_col_override if (a_col_override and a_col_override in cols) else def_a
    b_col = b_col_override if (b_col_override and b_col_override in cols) else def_b
    return {
        "polarity": pol_norm or "自动",
        "mode": resolved_mode,
        "label": label,
        "unit": unit,
        "a_col": a_col,
        "b_col": b_col,
    }


def _extract_progress_meta(row: pd.Series, binding: dict) -> dict:
    a_col = binding.get("a_col")
    b_col = binding.get("b_col")
    unit = binding.get("unit", "")
    a_val = pd.to_numeric(row.get(a_col), errors="coerce") if a_col else np.nan
    b_val = pd.to_numeric(row.get(b_col), errors="coerce") if b_col else np.nan
    a_num = round(float(a_val), 2) if pd.notna(a_val) else np.nan
    b_num = round(float(b_val), 2) if pd.notna(b_val) else np.nan

    parts = []
    if pd.notna(a_num):
        parts.append(f"A:{a_num:g}{unit}")
    if pd.notna(b_num):
        parts.append(f"B:{b_num:g}{unit}")
    summary = " / ".join(parts) if parts else "-"
    used_cols = [c for c in [a_col, b_col] if c]
    return {
        "关联字段": "、".join(dict.fromkeys(used_cols)) if used_cols else "-",
        "A面进度": a_num,
        "B面进度": b_num,
        "关联进度": summary,
    }


def run_split_anomaly_analysis(
    df: pd.DataFrame, speed_col: str | None, min_speed: float,
    offset_jump_thresh: float, correct_jump_thresh: float, length_tol: float,
    mismatch_jump_thresh: float, mismatch_tol: float = 1.0,
    valve_tol: float = 0.01,
    baking_tol: float = 2.0, baking_jump_thresh: float = 3.0,
    ignore_edge_sheets: bool = True, enable_offset: bool = True,
    enable_correct: bool = True, enable_length_dev: bool = True,
    enable_mismatch: bool = True, enable_valve_audit: bool = True,
    enable_baking_audit: bool = True,
    progress_binding: dict | None = None,
):
    cols = list(df.columns)
    a_cnt_col = _find_col_by_norm(cols, ["A Pattern Count", "Pattern Count A"])
    b_cnt_col = _find_col_by_norm(cols, ["B Pattern Count", "Pattern Count B"])
    offset_cols = [c for c in cols if any(k in _norm_col_key(c) for k in ["a1coatingoffset", "a1noncoatingoffset", "b1coatingoffset", "b1noncoatingoffset", "b1mismatchoffset"])]
    correct_cols = [c for c in cols if re.match(r"^l[1-4]correct$", _norm_col_key(c))]
    mismatch_cols = [c for c in cols if "mismatch" in _norm_col_key(c) and "offset" not in _norm_col_key(c)]
    valve_cols = [c for c in cols if is_coating_valve_col(c)]
    baking_cols = [c for c in cols if is_baking_param_col(c)]

    if progress_binding is None:
        pol_guess = str(df["极性"].mode().iloc[0]) if ("极性" in df.columns and not df["极性"].dropna().empty) else "自动"
        progress_binding = build_progress_binding_config(cols, polarity=pol_guess)

    sv_pairs_spec = [
        ("A1 Coating", ["L1 SV", "A1 Coating SV"]),
        ("B1 Coating", ["L2 SV", "B1 Coating SV"]),
        ("A1 Non Coating", ["L3 SV", "A1 Non Coating SV"]),
        ("B1 Non Coating", ["L4 SV", "B1 Non Coating SV"]),
    ]
    resolved_sv_pairs = []
    for act_name, sv_cands in sv_pairs_spec:
        act_col = _find_col_by_norm(cols, [act_name])
        sv_col = _find_col_by_norm(cols, sv_cands)
        if act_col and sv_col:
            resolved_sv_pairs.append((act_col, sv_col))

    buckets = {"offset": [], "correct": [], "length_dev": [], "mismatch": [], "valve_audit": [], "baking_audit": []}
    group_keys = [k for k in ["来源文件", "标准_计划号"] if k in df.columns]
    groups = df.groupby(group_keys, dropna=False) if group_keys else [(("默认",), df)]

    valve_base_map = {}
    if enable_valve_audit and valve_cols:
        for c in valve_cols:
            s_all = pd.to_numeric(df[c], errors="coerce").dropna()
            if not s_all.empty:
                m_val = s_all.mode()
                valve_base_map[c] = float(m_val.iloc[0]) if not m_val.empty else float(s_all.median())
        if "来源文件" in df.columns and df["来源文件"].nunique() > 1:
            for src_f, f_grp in df.groupby("来源文件", dropna=False):
                last_row = f_grp.sort_values("标准_时间", na_position="last").iloc[-1] if "标准_时间" in f_grp.columns else f_grp.iloc[-1]
                prog_meta = _extract_progress_meta(last_row, progress_binding)
                for c, base_v in valve_base_map.items():
                    s_f = pd.to_numeric(f_grp[c], errors="coerce").dropna()
                    if s_f.empty:
                        continue
                    f_med = float(s_f.median())
                    if abs(f_med - base_v) > valve_tol:
                        buckets["valve_audit"].append({
                            "来源文件": src_f, "计划号": "跨文件对比", "时间": "-", **prog_meta,
                            "等级": "高危", "类型": "跨文件不一致", "参数": c,
                            "基线值": round(base_v, 3), "当前值": round(f_med, 3), "偏差": round(f_med - base_v, 3),
                        })

    baking_base_map = {}
    if enable_baking_audit and baking_cols:
        for c in baking_cols:
            s_all = pd.to_numeric(df[c], errors="coerce").dropna()
            if not s_all.empty:
                m_val = s_all.mode()
                baking_base_map[c] = float(m_val.iloc[0]) if not m_val.empty else float(s_all.median())
        if "来源文件" in df.columns and df["来源文件"].nunique() > 1:
            for src_f, f_grp in df.groupby("来源文件", dropna=False):
                last_row = f_grp.sort_values("标准_时间", na_position="last").iloc[-1] if "标准_时间" in f_grp.columns else f_grp.iloc[-1]
                prog_meta = _extract_progress_meta(last_row, progress_binding)
                for c, base_v in baking_base_map.items():
                    s_f = pd.to_numeric(f_grp[c], errors="coerce").dropna()
                    if s_f.empty:
                        continue
                    f_med = float(s_f.median())
                    if abs(f_med - base_v) > baking_tol:
                        buckets["baking_audit"].append({
                            "来源文件": src_f, "计划号": "跨文件对比", "时间": "-", **prog_meta,
                            "等级": "高危", "类型": "跨文件烘烤不一致", "参数": c,
                            "基线值": round(base_v, 2), "当前值": round(f_med, 2), "偏差": round(f_med - base_v, 2),
                        })

    for _, grp in groups:
        sub = grp.sort_values("标准_时间", na_position="last") if "标准_时间" in grp.columns else grp
        a_diff = pd.to_numeric(sub[a_cnt_col], errors="coerce").diff().abs() if a_cnt_col else pd.Series(0.0, index=sub.index)
        b_diff = pd.to_numeric(sub[b_cnt_col], errors="coerce").diff().abs() if b_cnt_col else pd.Series(0.0, index=sub.index)
        for idx, row in sub.iterrows():
            ts = row.get("标准_时间", pd.NaT)
            ts_str = ts.strftime("%Y-%m-%d %H:%M:%S") if pd.notna(ts) else str(idx)
            is_coating = speed_col is not None and speed_col in sub.columns and pd.notna(row.get(speed_col)) and float(row[speed_col]) >= min_speed
            is_edge_sheet = ignore_edge_sheets and (
                (pd.notna(a_diff.get(idx, 0.0)) and float(a_diff.get(idx, 0.0)) > 1.0)
                or (pd.notna(b_diff.get(idx, 0.0)) and float(b_diff.get(idx, 0.0)) > 1.0)
            )
            prog_meta = _extract_progress_meta(row, progress_binding)
            base_meta = {
                "来源文件": row.get("来源文件", "-"),
                "计划号": row.get("标准_计划号", "-"),
                "时间": ts_str,
                **prog_meta,
            }
            if enable_offset:
                for c in offset_cols:
                    s = pd.to_numeric(sub[c], errors="coerce")
                    prev_v, cur_v = s.shift(1).get(idx, np.nan), s.get(idx, np.nan)
                    if pd.notna(prev_v) and pd.notna(cur_v) and abs(float(cur_v - prev_v)) >= offset_jump_thresh:
                        buckets["offset"].append({**base_meta, "等级": "高危" if is_coating else "中", "参数": c, "前值": round(float(prev_v), 3), "现值": round(float(cur_v), 3), "变化": round(float(cur_v - prev_v), 3)})
            if enable_correct:
                for c in correct_cols:
                    s = pd.to_numeric(sub[c], errors="coerce")
                    prev_v, cur_v = s.shift(1).get(idx, np.nan), s.get(idx, np.nan)
                    if pd.notna(prev_v) and pd.notna(cur_v) and abs(float(cur_v - prev_v)) >= correct_jump_thresh:
                        buckets["correct"].append({**base_meta, "等级": "中", "参数": c, "前值": round(float(prev_v), 3), "现值": round(float(cur_v), 3), "变化": round(float(cur_v - prev_v), 3)})
            if enable_length_dev and is_coating and not is_edge_sheet:
                for act_col, sv_col in resolved_sv_pairs:
                    act_v, sv_v = pd.to_numeric(row.get(act_col), errors="coerce"), pd.to_numeric(row.get(sv_col), errors="coerce")
                    if pd.notna(act_v) and pd.notna(sv_v) and abs(float(act_v - sv_v)) > length_tol:
                        buckets["length_dev"].append({**base_meta, "等级": "高危", "参数": f"{act_col} vs {sv_col}", "SV": round(float(sv_v), 3), "PV": round(float(act_v), 3), "偏差": round(float(act_v - sv_v), 3)})
            if enable_mismatch and not is_edge_sheet:
                for c in mismatch_cols:
                    s = pd.to_numeric(sub[c], errors="coerce")
                    prev_v, cur_v = s.shift(1).get(idx, np.nan), s.get(idx, np.nan)
                    if pd.notna(prev_v) and pd.notna(cur_v) and (abs(float(cur_v - prev_v)) >= mismatch_jump_thresh or abs(float(cur_v)) > mismatch_tol):
                        buckets["mismatch"].append({**base_meta, "等级": "中", "参数": c, "前值": round(float(prev_v), 3), "现值": round(float(cur_v), 3), "变化": round(float(cur_v - prev_v), 3)})
            if enable_valve_audit:
                for c in valve_cols:
                    s = pd.to_numeric(sub[c], errors="coerce")
                    prev_v, cur_v = s.shift(1).get(idx, np.nan), s.get(idx, np.nan)
                    base_v = valve_base_map.get(c, np.nan)
                    if pd.notna(prev_v) and pd.notna(cur_v) and abs(float(cur_v - prev_v)) > valve_tol:
                        buckets["valve_audit"].append({
                            **base_meta, "等级": "高危", "类型": "行间修改/跳变", "参数": c,
                            "基线值": round(float(prev_v), 3), "当前值": round(float(cur_v), 3), "偏差": round(float(cur_v - prev_v), 3),
                        })
                    elif pd.notna(base_v) and pd.notna(cur_v) and abs(float(cur_v - base_v)) > valve_tol:
                        buckets["valve_audit"].append({
                            **base_meta, "等级": "中", "类型": "偏离基线", "参数": c,
                            "基线值": round(float(base_v), 3), "当前值": round(float(cur_v), 3), "偏差": round(float(cur_v - base_v), 3),
                        })
            if enable_baking_audit:
                for c in baking_cols:
                    s = pd.to_numeric(sub[c], errors="coerce")
                    prev_v, cur_v = s.shift(1).get(idx, np.nan), s.get(idx, np.nan)
                    base_v = baking_base_map.get(c, np.nan)
                    is_setpoint = any(k in _norm_col_key(c) for k in ["svtemp", "温度sv", "supply", "exhaust", "鼓风机"])
                    if pd.notna(prev_v) and pd.notna(cur_v) and abs(float(cur_v - prev_v)) > baking_jump_thresh:
                        buckets["baking_audit"].append({
                            **base_meta, "等级": "高危" if is_setpoint else "中", "类型": "烘烤行间突变", "参数": c,
                            "基线值": round(float(prev_v), 2), "当前值": round(float(cur_v), 2), "偏差": round(float(cur_v - prev_v), 2),
                        })
                    elif pd.notna(base_v) and pd.notna(cur_v) and abs(float(cur_v - base_v)) > baking_tol:
                        buckets["baking_audit"].append({
                            **base_meta, "等级": "高危" if is_setpoint else "中", "类型": "烘烤偏离基线", "参数": c,
                            "基线值": round(float(base_v), 2), "当前值": round(float(cur_v), 2), "偏差": round(float(cur_v - base_v), 2),
                        })
    dfs = {k: (pd.DataFrame(v).drop_duplicates().sort_values(["时间", "等级"]).reset_index(drop=True) if v else pd.DataFrame()) for k, v in buckets.items()}
    return dfs, offset_cols, correct_cols, mismatch_cols, valve_cols, baking_cols, resolved_sv_pairs


def render_anomaly_workspace(std_df, numeric_cols, t, lang_choice, key_ns="p4"):
    if std_df.empty:
        st.info("No data loaded." if lang_choice == "en" else "暂无可排查数据，请先导入 Log 文件。")
        return
    is_en = lang_choice == "en"

    f1, f2, f3 = st.columns(3)
    file_opts = sorted(std_df["来源文件"].dropna().unique())
    mod_opts = sorted(std_df["产品型号"].dropna().unique())
    plan_opts = sorted(std_df["标准_计划号"].dropna().unique())
    for _k, _sig, _opts in [
        (f"{key_ns}_anom_f_file", f"{key_ns}_anom_sig_file", file_opts),
        (f"{key_ns}_anom_f_mod", f"{key_ns}_anom_sig_mod", mod_opts),
        (f"{key_ns}_anom_f_plan", f"{key_ns}_anom_sig_plan", plan_opts),
    ]:
        if st.session_state.get(_sig) != tuple(_opts) or _k not in st.session_state:
            st.session_state[_sig] = tuple(_opts)
            st.session_state[_k] = list(_opts)
    sel_file = f1.multiselect(t["flt_file"], file_opts, key=f"{key_ns}_anom_f_file")
    sel_mod = f2.multiselect(t["flt_mod"], mod_opts, key=f"{key_ns}_anom_f_mod")
    sel_plan = f3.multiselect(t["flt_plan"], plan_opts, key=f"{key_ns}_anom_f_plan")
    view_df = std_df[std_df["来源文件"].isin(sel_file) & std_df["产品型号"].isin(sel_mod) & std_df["标准_计划号"].isin(sel_plan)].copy()
    if view_df.empty:
        st.warning("No matching rows under current filters." if is_en else "当前筛选条件下没有匹配记录。")
        return

    default_spd_idx = find_default_speed_col_idx(numeric_cols)
    c_s1, c_s2, c_s3 = st.columns([2, 1, 2])
    speed_col = c_s1.selectbox(t["spd_col"], [t["none_opt"]] + numeric_cols, index=default_spd_idx + 1 if numeric_cols else 0, key=f"{key_ns}_anom_spd")
    min_speed = c_s2.number_input(t["min_spd"], min_value=0.0, value=20.0, step=1.0, key=f"{key_ns}_anom_min_spd")
    ignore_edge = c_s3.checkbox("Skip head/tail sheets" if is_en else "跳过首/尾片", value=True, key=f"{key_ns}_anom_edge")
    active_speed_col = None if speed_col == t["none_opt"] else speed_col

    pol_series = view_df["极性"].dropna() if "极性" in view_df.columns else pd.Series(dtype=str)
    pol_default = str(pol_series.mode().iloc[0]) if not pol_series.empty else "自动"
    auto_cfg_preview = build_progress_binding_config(numeric_cols, polarity=pol_default)
    with st.expander(
        "Progress Binding (Extensible for Cathode/Anode Intermittent)" if is_en else "异常位置关联设置（正极连涂=涂长 / 负极间涂=片数 · 预留扩展接口）",
        expanded=False,
    ):
        pb1, pb2, pb3, pb4 = st.columns(4)
        pol_mode = pb1.selectbox(
            "Polarity Rule" if is_en else "极性判定",
            ["自动", "正极", "负极"],
            index=["自动", "正极", "负极"].index(pol_default) if pol_default in ["自动", "正极", "负极"] else 0,
            key=f"{key_ns}_prog_pol",
        )
        bind_mode = pb2.selectbox(
            "Binding Mode" if is_en else "关联模式",
            ["自动", "coating_length", "pattern_count", "custom"],
            format_func=lambda x: {
                "自动": "自动（正极涂长/负极片数）",
                "coating_length": "连涂长度 (Coating Length)",
                "pattern_count": "间涂片数 (Pattern Count)",
                "custom": "自定义列 (Custom)",
            }.get(x, x),
            key=f"{key_ns}_prog_mode",
        )
        col_opts = [t["none_opt"]] + numeric_cols
        def_a_idx = (numeric_cols.index(auto_cfg_preview["a_col"]) + 1) if auto_cfg_preview.get("a_col") in numeric_cols else 0
        def_b_idx = (numeric_cols.index(auto_cfg_preview["b_col"]) + 1) if auto_cfg_preview.get("b_col") in numeric_cols else 0
        a_prog_sel = pb3.selectbox("A Side Progress Col" if is_en else "A面关联列", col_opts, index=def_a_idx, key=f"{key_ns}_prog_a_col")
        b_prog_sel = pb4.selectbox("B Side Progress Col" if is_en else "B面关联列", col_opts, index=def_b_idx, key=f"{key_ns}_prog_b_col")

    progress_binding = build_progress_binding_config(
        numeric_cols,
        polarity=pol_mode,
        mode_override=bind_mode,
        a_col_override=None if a_prog_sel == t["none_opt"] else a_prog_sel,
        b_col_override=None if b_prog_sel == t["none_opt"] else b_prog_sel,
    )

    t1, t2, t3, t4, t5, t6 = st.columns(6)
    with t1:
        with st.container(border=True):
            en_off = st.checkbox("Offset Jump Check" if is_en else "Offset 变更检查", value=True, key=f"{key_ns}_en_off")
            off_thr = st.number_input("Jump Threshold" if is_en else "突变阈值", min_value=0.05, value=0.20, step=0.05, format="%.2f", key=f"{key_ns}_off_thr")
    with t2:
        with st.container(border=True):
            en_cor = st.checkbox("Correct Adjust Check" if is_en else "Correct 调节检查", value=True, key=f"{key_ns}_en_cor")
            cor_thr = st.number_input("Adjust Threshold" if is_en else "调节阈值", min_value=0.05, value=0.60, step=0.05, format="%.2f", key=f"{key_ns}_cor_thr")
    with t3:
        with st.container(border=True):
            en_len = st.checkbox("Coating Length Check" if is_en else "涂长公差检查", value=True, key=f"{key_ns}_en_len")
            len_tol = st.number_input("Tolerance (±)" if is_en else "允许公差 (±)", min_value=0.05, value=1.00, step=0.05, format="%.2f", key=f"{key_ns}_len_tol")
    with t4:
        with st.container(border=True):
            en_mis = st.checkbox("Mismatch Check" if is_en else "Mismatch 错位检查", value=True, key=f"{key_ns}_en_mis")
            cm1, cm2 = st.columns(2)
            mis_thr = cm1.number_input("Jump" if is_en else "突变阈值", min_value=0.05, value=0.80, step=0.05, format="%.2f", key=f"{key_ns}_mis_thr")
            mis_tol = cm2.number_input("Tol (±)" if is_en else "公差 (±)", min_value=0.05, value=1.00, step=0.05, format="%.2f", key=f"{key_ns}_mis_tol")
    with t5:
        with st.container(border=True):
            en_valve = st.checkbox("Valve Tamper Audit" if is_en else "阀参数防改校验", value=True, key=f"{key_ns}_en_valve")
            valve_tol = st.number_input("Drift Tol" if is_en else "允许变动阈值", min_value=0.0, value=0.01, step=0.01, format="%.2f", key=f"{key_ns}_valve_tol")
    with t6:
        with st.container(border=True):
            en_bake = st.checkbox("Baking Audit" if is_en else "烘烤防改校验", value=True, key=f"{key_ns}_en_bake")
            cb1, cb2 = st.columns(2)
            bake_tol = cb1.number_input("Drift" if is_en else "偏离阈值", min_value=0.1, value=2.0, step=0.5, format="%.1f", key=f"{key_ns}_bake_tol")
            bake_jump = cb2.number_input("Jump" if is_en else "突变阈值", min_value=0.1, value=3.0, step=0.5, format="%.1f", key=f"{key_ns}_bake_jump")

    robust_y = st.checkbox(t["robust_y"], value=True, key=f"{key_ns}_anom_robust_y")

    dfs, off_cols, cor_cols, mis_cols, valve_cols, baking_cols, resolved_sv_pairs = run_split_anomaly_analysis(
        view_df, active_speed_col, float(min_speed), float(off_thr), float(cor_thr), float(len_tol),
        float(mis_thr), mismatch_tol=float(mis_tol), valve_tol=float(valve_tol),
        baking_tol=float(bake_tol), baking_jump_thresh=float(bake_jump),
        ignore_edge_sheets=ignore_edge, enable_offset=en_off, enable_correct=en_cor,
        enable_length_dev=en_len, enable_mismatch=en_mis, enable_valve_audit=en_valve,
        enable_baking_audit=en_bake, progress_binding=progress_binding,
    )

    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric("Offset Anomalies" if is_en else "Offset 变更 (次)", len(dfs["offset"]))
    m2.metric("Correct Anomalies" if is_en else "Correct 调节 (次)", len(dfs["correct"]))
    m3.metric("Length Out-of-Tol" if is_en else "涂长超差 (次)", len(dfs["length_dev"]))
    m4.metric("Mismatch Anomalies" if is_en else "Mismatch 错位 (次)", len(dfs["mismatch"]))
    m5.metric("Valve Audit Alerts" if is_en else "阀参数变动 (次)", len(dfs["valve_audit"]))
    m6.metric("Baking Audit Alerts" if is_en else "烘烤防改 (次)", len(dfs["baking_audit"]))

    tab_labels = (
        ["Offset Anomalies", "Correct Anomalies", "Coating Length", "Mismatch", "Valve Audit", "Baking Audit"]
        if is_en
        else ["Offset 变更异常", "Correct 调节异常", "涂长相对 SV 偏差", "Mismatch 错位", "阀参数防改校验", "烘烤参数防改校验"]
    )
    sub_tabs = st.tabs(tab_labels)
    x_axis = view_df["标准_时间"] if "标准_时间" in view_df.columns and view_df["标准_时间"].notna().any() else np.arange(len(view_df))

    with sub_tabs[0]:
        off_main = [c for c in off_cols if "mismatch" not in _norm_col_key(c)]
        off_mis = [c for c in off_cols if "mismatch" in _norm_col_key(c)]
        if off_main or off_mis:
            with st.expander(t["exp_y_panels"], expanded=False):
                ey1, ey2 = st.columns(2)
                r1_rng_in = _render_y_range_inputs(t, f"{key_ns}_off1", ey1)
                r2_rng_in = _render_y_range_inputs(t, f"{key_ns}_off2", ey2) if off_mis else (None, None)
            fig_off = make_subplots(
                rows=2 if off_mis else 1, cols=1, shared_xaxes=True, vertical_spacing=0.22,
                subplot_titles=("Coating / Non Coating Offset", "Mismatch Offset") if off_mis else ("Offset",),
            )
            vals_1, vals_2 = [], []
            for c in off_main:
                xg, yg = series_with_time_gaps(view_df, c)
                vals_1.extend([v for v in yg if np.isfinite(v)])
                fig_off.add_trace(go.Scatter(x=xg, y=yg, name=c, mode="lines+markers", marker=dict(size=4), connectgaps=False), row=1, col=1)
            r1_rng, r1_dt = smart_y_axis(vals_1, pad_ratio=0.22, min_span=0.5, robust_spike=robust_y, custom_range=r1_rng_in)
            if r1_rng is not None:
                fig_off.update_yaxes(range=r1_rng, dtick=r1_dt, row=1, col=1)
            if off_mis:
                for c in off_mis:
                    xg, yg = series_with_time_gaps(view_df, c)
                    vals_2.extend([v for v in yg if np.isfinite(v)])
                    fig_off.add_trace(go.Scatter(x=xg, y=yg, name=c, mode="lines+markers", marker=dict(size=4), connectgaps=False), row=2, col=1)
                r2_rng, r2_dt = smart_y_axis(vals_2, pad_ratio=0.22, min_span=0.5, robust_spike=robust_y, custom_range=r2_rng_in)
                if r2_rng is not None:
                    fig_off.update_yaxes(range=r2_rng, dtick=r2_dt, row=2, col=1)
            fig_off.update_layout(
                height=560 if off_mis else 360, dragmode="pan", hovermode="x unified",
                margin=dict(t=55, b=95, l=65, r=25),
                legend=dict(orientation="h", yanchor="top", y=-0.22, xanchor="center", x=0.5),
            )
            st.plotly_chart(fig_off, use_container_width=True, config={"scrollZoom": False})
        if not dfs["offset"].empty:
            render_copyable_table(dfs["offset"], f"{key_ns}_anom_off_{lang_choice}", lang=lang_choice, compact=True)
        else:
            st.caption("0 anomalies detected." if is_en else "当前阈值下未检出 Offset 变更异常（0 次）。")

    with sub_tabs[1]:
        with st.expander(t["exp_y_panels"], expanded=False):
            cor_y_rng = _render_y_range_inputs(t, f"{key_ns}_cor")
        fig = _build_series_ts_chart(view_df, cor_cols, "Correct", "Correct", robust_spike=robust_y, custom_range=cor_y_rng)
        if fig:
            st.plotly_chart(fig, use_container_width=True, config={"scrollZoom": False})
        if not dfs["correct"].empty:
            render_copyable_table(dfs["correct"], f"{key_ns}_anom_cor_{lang_choice}", lang=lang_choice, compact=True)
        else:
            st.caption("0 anomalies detected." if is_en else "当前阈值下未检出 Correct 调节异常（0 次）。")

    with sub_tabs[2]:
        panels = [c for c in ["A1 Coating", "B1 Coating", "A1 Non Coating", "B1 Non Coating"] if c in view_df.columns]
        sv_lookup = {act: sv for act, sv in resolved_sv_pairs}
        if panels:
            panel_ranges = {}
            with st.expander(t["exp_y_panels"], expanded=False):
                p_cols = st.columns(len(panels))
                for i_p, p_name in enumerate(panels):
                    with p_cols[i_p]:
                        st.markdown(f"**{p_name}**")
                        panel_ranges[p_name] = _render_y_range_inputs(t, f"{key_ns}_len_{p_name}")
            fig_4 = make_subplots(
                rows=2, cols=2, shared_xaxes=False, vertical_spacing=0.22, horizontal_spacing=0.10,
                subplot_titles=tuple(f"{c} (±{len_tol:.2f})" for c in panels),
            )
            pos_map = [(1, 1), (1, 2), (2, 1), (2, 2)]
            colors = ["#38bdf8", "#0284c7", "#fb7185", "#e11d48"]
            for idx_p, col_name in enumerate(panels):
                r_i, c_i = pos_map[idx_p]
                xg, yg = series_with_time_gaps(view_df, col_name)
                y_act = pd.to_numeric(view_df[col_name], errors="coerce")
                fig_4.add_trace(go.Scatter(x=xg, y=yg, name="PV", showlegend=(idx_p == 0), mode="lines+markers", line=dict(color=colors[idx_p % len(colors)], width=2), marker=dict(size=4), connectgaps=False), row=r_i, col=c_i)
                sv_col = sv_lookup.get(col_name)
                y_bounds = [v for v in y_act.dropna().tolist() if np.isfinite(v)]
                has_valid_sv = False
                if sv_col and sv_col in view_df.columns:
                    y_sv = pd.to_numeric(view_df[sv_col], errors="coerce")
                    if y_sv.notna().any() and abs(float(y_sv.median() - y_act.median())) < max(abs(float(y_act.median())) * 0.5, 50.0):
                        has_valid_sv = True
                        x_sv, y_sv_g = series_with_time_gaps(view_df, sv_col)
                        sv_hi = [v + float(len_tol) if np.isfinite(v) else np.nan for v in y_sv_g]
                        sv_lo = [v - float(len_tol) if np.isfinite(v) else np.nan for v in y_sv_g]
                        y_bounds.extend([v for v in (sv_hi + sv_lo) if np.isfinite(v)])
                        fig_4.add_trace(go.Scatter(x=x_sv, y=y_sv_g, name="SV", showlegend=(idx_p == 0), mode="lines", line=dict(color="#22c55e", width=1.4), connectgaps=False), row=r_i, col=c_i)
                        fig_4.add_trace(go.Scatter(x=x_sv, y=sv_hi, name="Tol Limit" if is_en else "公差上下限", showlegend=(idx_p == 0), mode="lines", line=dict(color="#ef4444", width=1.2, dash="dash"), connectgaps=False), row=r_i, col=c_i)
                        fig_4.add_trace(go.Scatter(x=x_sv, y=sv_lo, name="Tol Limit" if is_en else "公差上下限", showlegend=False, mode="lines", line=dict(color="#ef4444", width=1.2, dash="dash"), connectgaps=False), row=r_i, col=c_i)
                if not has_valid_sv:
                    ref_v = float(y_act.median()) if y_act.notna().any() else 0.0
                    band = max(float(len_tol), abs(ref_v) * 0.01)
                    y_bounds.extend([ref_v + band, ref_v - band])
                    fig_4.add_trace(go.Scatter(x=x_axis, y=np.full(len(y_act), ref_v + band), name="Ref Band" if is_en else "参考带", showlegend=(idx_p == 0), mode="lines", line=dict(color="#f59e0b", width=1.2, dash="dot")), row=r_i, col=c_i)
                    fig_4.add_trace(go.Scatter(x=x_axis, y=np.full(len(y_act), ref_v - band), name="Ref Band" if is_en else "参考带", showlegend=False, mode="lines", line=dict(color="#f59e0b", width=1.2, dash="dot")), row=r_i, col=c_i)
                y_rng, dt_y = smart_y_axis(y_bounds, pad_ratio=0.18, min_span=1.0, robust_spike=robust_y, custom_range=panel_ranges.get(col_name))
                if y_rng is not None:
                    fig_4.update_yaxes(range=y_rng, dtick=dt_y, row=r_i, col=c_i)
            fig_4.update_layout(
                height=680, dragmode="pan", hovermode="x unified",
                margin=dict(t=60, b=105, l=65, r=25),
                legend=dict(orientation="h", yanchor="top", y=-0.16, xanchor="center", x=0.5),
            )
            st.plotly_chart(fig_4, use_container_width=True, config={"scrollZoom": False})
        if not dfs["length_dev"].empty:
            render_copyable_table(dfs["length_dev"], f"{key_ns}_anom_len_{lang_choice}", lang=lang_choice, compact=True)
        else:
            st.caption("0 anomalies detected." if is_en else "当前公差下未检出涂长超差异常（0 次）。")

    with sub_tabs[3]:
        with st.expander(t["exp_y_panels"], expanded=False):
            mis_y_rng = _render_y_range_inputs(t, f"{key_ns}_mis")
        fig = _build_series_ts_chart(view_df, mis_cols, "Mismatch", "Mismatch", tol_band=float(mis_tol), robust_spike=robust_y, custom_range=mis_y_rng)
        if fig:
            st.plotly_chart(fig, use_container_width=True, config={"scrollZoom": False})
        if not dfs["mismatch"].empty:
            render_copyable_table(dfs["mismatch"], f"{key_ns}_anom_mis_{lang_choice}", lang=lang_choice, compact=True)
        else:
            st.caption("0 anomalies detected." if is_en else "当前阈值下未检出 Mismatch 错位异常（0 次）。")

    with sub_tabs[4]:
        if not en_valve:
            st.info("Valve audit is disabled." if is_en else "已关闭阀参数防改校验。")
        elif not valve_cols:
            st.caption("No valve columns found." if is_en else "当前数据中未识别到涂布阀参数列。")
        else:
            snap_rows = []
            for c in valve_cols:
                s = pd.to_numeric(view_df[c], errors="coerce").dropna()
                if s.empty:
                    continue
                m_val = s.mode()
                base_v = float(m_val.iloc[0]) if not m_val.empty else float(s.median())
                spread = float(s.max() - s.min())
                snap_rows.append({
                    "面别": classify_valve_side(c),
                    "参数": c,
                    "基准值": round(base_v, 3),
                    "变动幅度": round(spread, 3),
                    "校验状态": "异常变动" if spread > float(valve_tol) else "一致",
                })
            if snap_rows:
                st.markdown("**阀参数基线核对（单结果视图）**" if not is_en else "**Valve Baseline Snapshot**")
                render_copyable_table(pd.DataFrame(snap_rows), f"{key_ns}_valve_snap_{lang_choice}", lang=lang_choice, compact=True)
            if not dfs["valve_audit"].empty:
                st.markdown("**变动/误改明细**" if not is_en else "**Detected Valve Changes**")
                render_copyable_table(dfs["valve_audit"], f"{key_ns}_valve_alert_{lang_choice}", lang=lang_choice, compact=True)
            else:
                st.success("All valve parameters match baseline within tolerance." if is_en else "所有阀参数在允许阈值内，未发现误改或跨文件不一致。")

    with sub_tabs[5]:
        if not en_bake:
            st.info("Baking audit is disabled." if is_en else "已关闭烘烤参数防改校验。")
        elif not baking_cols:
            st.caption("No baking columns found." if is_en else "当前数据中未识别到烘烤防改校验参数列（已排除 Reading TEMP 与 DIF Pressure）。")
        else:
            bake_snap = []
            for c in baking_cols:
                s = pd.to_numeric(view_df[c], errors="coerce").dropna()
                if s.empty:
                    continue
                m_val = s.mode()
                base_v = float(m_val.iloc[0]) if not m_val.empty else float(s.median())
                spread = float(s.max() - s.min())
                bake_snap.append({
                    "面别": classify_valve_side(c),
                    "参数": c,
                    "基准值": round(base_v, 2),
                    "变动幅度": round(spread, 2),
                    "校验状态": "异常变动" if spread > float(bake_tol) else "一致",
                })
            if bake_snap:
                st.markdown("**烘烤参数基线核对**" if not is_en else "**Baking Baseline Snapshot**")
                render_copyable_table(pd.DataFrame(bake_snap), f"{key_ns}_bake_snap_{lang_choice}", lang=lang_choice, compact=True)
            if not dfs["baking_audit"].empty:
                st.markdown("**烘烤变动/误改明细（含关联生产进度）**" if not is_en else "**Detected Baking Changes (with Progress)**")
                render_copyable_table(dfs["baking_audit"], f"{key_ns}_bake_alert_{lang_choice}", lang=lang_choice, compact=True)
            else:
                st.success("All baking parameters match baseline within tolerance." if is_en else "所有烘烤参数在允许阈值内，未发现误改或跨文件不一致。")


def extract_item_zone_values(row_series: pd.Series, side_prefix: str, item_name: str, max_zones: int = 8) -> list[float]:
    norm_lookup = {_norm_col_key(k): k for k in row_series.index}
    vals = []
    for z in range(1, max_zones + 1):
        candidates = [f"{side_prefix}{z}{item_name}", f"{side_prefix}{z} {item_name}", f"{side_prefix}{z}_{item_name}", f"{item_name}{side_prefix}{z}"]
        if "difpress" in _norm_col_key(item_name):
            candidates.extend([f"{side_prefix}{z} DIF Presssure", f"{side_prefix}{z} DIF Pressure"])
        v_out = np.nan
        for cand in candidates:
            nk = _norm_col_key(cand)
            if nk in norm_lookup and pd.notna(row_series[norm_lookup[nk]]):
                v_out = float(row_series[norm_lookup[nk]])
                break
        vals.append(v_out)
    return vals


def _separated_dual_axis_ranges(temp_series_list, fan_series_list, max_zones: int = 8, show_values: bool = False):
    _ = max_zones
    temp_vals = [v for yv in temp_series_list for v in yv if np.isfinite(v)]
    fan_vals = [v for yv in fan_series_list for v in yv if np.isfinite(v)]

    def _band_range(vals, target_lo_frac: float, target_hi_frac: float, min_span: float):
        if not vals:
            return None, None
        vmin, vmax = float(min(vals)), float(max(vals))
        span = max(vmax - vmin, min_span)
        pad = span * (0.12 if show_values else 0.08)
        d_lo, d_hi = vmin - pad, vmax + pad
        d_span = max(d_hi - d_lo, min_span)

        band_frac = max(target_hi_frac - target_lo_frac, 0.20)
        full_span = d_span / band_frac
        axis_lo = d_lo - target_lo_frac * full_span
        axis_hi = axis_lo + full_span
        dtick = _nice_step(full_span, target_ticks=6.0)
        return [float(axis_lo), float(axis_hi)], float(dtick)

    if temp_vals and fan_vals:
        t_res = _band_range(temp_vals, 0.54, 0.92, min_span=8.0)
        f_res = _band_range(fan_vals, 0.08, 0.44, min_span=40.0)
        return t_res, f_res

    t_rng, t_dt = smart_y_axis(temp_vals, pad_ratio=0.45 if show_values else 0.35, min_span=8.0)
    f_rng, f_dt = smart_y_axis(fan_vals, pad_ratio=0.45 if show_values else 0.35, min_span=20.0)
    return (t_rng, t_dt), (f_rng, f_dt)


def build_temp_fan_dual_axis_chart(row_series, temp_items, fan_items, max_zones=8, height=740, lang="zh", show_values=False):
    temp_palette = ["#ef4444", "#f97316", "#eab308", "#ec4899"]
    fan_palette = ["#0284c7", "#16a34a", "#9333ea", "#0d9488"]
    x_labels = [f"Z{i}" for i in range(1, max_zones + 1)]
    sub_titles = (
        ("Side A · Temp (y1) & Blower (y2)", "Side B · Temp (y1) & Blower (y2)")
        if lang == "en"
        else ("A面 · 温度 (左轴 y1) & 风频 (右轴 y2)", "B面 · 温度 (左轴 y1) & 风频 (右轴 y2)")
    )
    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=False, vertical_spacing=0.25,
        subplot_titles=sub_titles, specs=[[{"secondary_y": True}], [{"secondary_y": True}]],
    )

    for side_idx, side in enumerate(("A", "B"), start=1):
        temp_series, fan_series = [], []
        for i, item in enumerate(temp_items):
            y_v = extract_item_zone_values(row_series, side, item, max_zones=max_zones)
            temp_series.append((i, item, y_v))
        for i, item in enumerate(fan_items):
            y_v = extract_item_zone_values(row_series, side, item, max_zones=max_zones)
            fan_series.append((i, item, y_v))

        for i, item, y_v in temp_series:
            trace_kw = dict(
                x=x_labels, y=y_v, name=f"{side}-{item} (℃)", showlegend=True,
                mode="lines+markers+text" if show_values else "lines+markers", connectgaps=False,
                line=dict(color=temp_palette[i % len(temp_palette)], width=2.4, dash="solid" if i == 0 else "dash"),
                marker=dict(size=6),
            )
            if show_values:
                trace_kw.update(texttemplate="%{y:.1f}", textposition="top center", textfont=dict(size=10, color=temp_palette[i % len(temp_palette)]), cliponaxis=False)
            fig.add_trace(go.Scatter(**trace_kw), row=side_idx, col=1, secondary_y=False)

        for i, item, y_v in fan_series:
            trace_kw = dict(
                x=x_labels, y=y_v, name=f"{side}-{item} (RPM/Hz)", showlegend=True,
                mode="lines+markers+text" if show_values else "lines+markers", connectgaps=False,
                line=dict(color=fan_palette[i % len(fan_palette)], width=2.1, dash="dot" if i == 0 else "dashdot"),
                marker=dict(size=6, symbol="diamond"),
            )
            if show_values:
                trace_kw.update(texttemplate="%{y:.0f}", textposition="bottom center", textfont=dict(size=10, color=fan_palette[i % len(fan_palette)]), cliponaxis=False)
            fig.add_trace(go.Scatter(**trace_kw), row=side_idx, col=1, secondary_y=True)

        (t_rng, t_dt), (f_rng, f_dt) = _separated_dual_axis_ranges(
            [y_v for _, _, y_v in temp_series],
            [y_v for _, _, y_v in fan_series],
            max_zones=max_zones,
            show_values=show_values,
        )
        if t_rng is not None:
            fig.update_yaxes(title_text="℃", range=t_rng, dtick=t_dt, rangemode="normal", row=side_idx, col=1, secondary_y=False)
        if f_rng is not None:
            fig.update_yaxes(title_text="RPM / Hz", range=f_rng, dtick=f_dt, rangemode="normal", showgrid=False, row=side_idx, col=1, secondary_y=True)

    for ann in fig.layout.annotations:
        ann.yshift = 14

    fig.update_layout(
        height=height, dragmode="pan", hovermode="x unified",
        margin=dict(t=76, b=115, l=70, r=75),
        legend=dict(orientation="h", yanchor="top", y=-0.15, xanchor="center", x=0.5),
    )
    return fig


def build_combined_temp_fan_table(row_series, temp_items, fan_items, max_zones=8):
    cols = [f"Z{z}" for z in range(1, max_zones + 1)]
    rows = []
    for side in ("A", "B"):
        for item in temp_items:
            y_vals = extract_item_zone_values(row_series, side, item, max_zones=max_zones)
            rec = {"面别": side, "类别": "温度 (y1)", "参数": item}
            for i, c_lbl in enumerate(cols):
                rec[c_lbl] = round(float(y_vals[i]), 2) if pd.notna(y_vals[i]) else np.nan
            rows.append(rec)
        for item in fan_items:
            y_vals = extract_item_zone_values(row_series, side, item, max_zones=max_zones)
            rec = {"面别": side, "类别": "风频/风机 (y2)", "参数": item}
            for i, c_lbl in enumerate(cols):
                rec[c_lbl] = round(float(y_vals[i]), 2) if pd.notna(y_vals[i]) else np.nan
            rows.append(rec)
    return pd.DataFrame(rows)


def build_dif_pressure_chart(row_series, item_name="DIF Presssure", max_zones=8, height=440, lang="zh"):
    x_labels = [f"Z{i}" for i in range(1, max_zones + 1)]
    y_a = extract_item_zone_values(row_series, "A", item_name, max_zones=max_zones)
    y_b = extract_item_zone_values(row_series, "B", item_name, max_zones=max_zones)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=x_labels, y=y_a, name="A 面压差", mode="lines+markers", connectgaps=False, line=dict(color="#38bdf8", width=2.2, dash="solid")))
    fig.add_trace(go.Scatter(x=x_labels, y=y_b, name="B 面压差", mode="lines+markers", connectgaps=False, line=dict(color="#f97316", width=2.2, dash="solid")))
    all_v = [v for v in (y_a + y_b) if np.isfinite(v)]
    y_rng, dt_y = smart_y_axis(all_v, pad_ratio=0.30, min_span=2.0)
    y_cfg = dict(title="Pa", showgrid=True, zeroline=False)
    if y_rng is not None:
        y_cfg["range"], y_cfg["dtick"] = y_rng, dt_y
    title = "DIF Pressure Zones 1–8 (Process)" if lang == "en" else "烘烤压差 1~8 节（过程参数）"
    fig.update_layout(title=title, yaxis=y_cfg, height=height, dragmode="pan", hovermode="x unified", margin=dict(t=52, b=95, l=65, r=25), legend=dict(orientation="h", yanchor="top", y=-0.20, xanchor="center", x=0.5))
    return fig


def build_group_bar_chart(row_series, cols, title, y_title, height=340):
    valid_cols = [c for c in cols if c in row_series.index and pd.notna(row_series[c])]
    if not valid_cols:
        return None
    vals = [float(row_series[c]) for c in valid_cols]
    y_rng, dt_y = smart_y_axis(vals, pad_ratio=0.26, min_span=2.0)
    y_cfg = dict(title=y_title, showgrid=True, zeroline=False)
    if y_rng is not None:
        y_cfg["range"], y_cfg["dtick"] = y_rng, dt_y
    fig = go.Figure(go.Bar(x=valid_cols, y=vals, text=[f"{v:.2f}" for v in vals], textposition="outside", cliponaxis=False, marker_color="#1f77b4"))
    fig.update_layout(title=title, yaxis=y_cfg, height=height, dragmode="pan", margin=dict(t=56, b=115, l=55, r=20))
    return fig


def build_tension_chart(row_series, tension_cols, title, height=340, lang="zh"):
    return build_group_bar_chart(row_series, tension_cols, title, "Tension" if lang == "en" else "张力", height=height)


def build_core_process_dataframe(sub_steady, numeric_cols, mean_row, std_row, speed_col=None, lang="zh"):
    _ = (sub_steady, lang)
    ordered_cols = []
    if speed_col and speed_col in numeric_cols:
        ordered_cols.append(speed_col)
    for c in numeric_cols:
        if c not in ordered_cols and any(k in str(c).lower() for k in ["线速度", "泵速度", "刀距", "涂布头现位置", "line speed", "pump speed", "gap"]):
            ordered_cols.append(c)
    return pd.DataFrame([{
        "参数": c,
        "结果值": round(float(mean_row[c]), 3) if pd.notna(mean_row[c]) else np.nan,
        "波动(SD)": round(float(std_row[c]), 4) if pd.notna(std_row[c]) else np.nan,
    } for c in ordered_cols])


def build_valve_hmi_dataframe(sub_steady, valve_cols, mean_row, std_row):
    rows = []
    for c in valve_cols:
        nk = _norm_col_key(c)
        if "referencepoint" in nk:
            grp, unit = "参考点", "%"
        elif is_valve_pos_col(c):
            grp, unit = "阀位", "mm"
        elif "offset" in nk:
            grp, unit = "偏移", "mm"
        else:
            grp, unit = "开关速度", "mm/s"
        s = pd.to_numeric(sub_steady[c], errors="coerce").dropna()
        mode_val = s.mode()
        val = float(mode_val.iloc[0]) if (not mode_val.empty and ("speed" in nk or "referencepoint" in nk)) else float(mean_row[c])
        sd = float(std_row[c]) if pd.notna(std_row[c]) else 0.0
        rows.append({
            "面别": classify_valve_side(c),
            "分组": grp,
            "参数": c,
            "数值": round(val, 3),
            "单位": unit,
            "状态": "有波动" if sd > 0.05 else "锁定",
        })
    return pd.DataFrame(rows)


def _valve_sort_rank(param_name: str, mode: str) -> tuple[int, str]:
    nk = _norm_col_key(param_name)
    if mode == "speed_ref":
        if "open#1speed" in nk:
            return (0, param_name)
        if "open#2speed" in nk:
            return (1, param_name)
        if "close#1speed" in nk:
            return (2, param_name)
        if "close#2speed" in nk:
            return (3, param_name)
        if "referencepoint" in nk:
            return (4, param_name)
        return (9, param_name)
    else:
        if "valveopen" in nk:
            return (0, param_name)
        if "valveclose" in nk:
            return (1, param_name)
        if "startoffset#1" in nk:
            return (2, param_name)
        if "endoffset#1" in nk:
            return (3, param_name)
        if "startoffset#2" in nk:
            return (4, param_name)
        if "endoffset#2" in nk:
            return (5, param_name)
        if "startoffset#3" in nk:
            return (6, param_name)
        if "endoffset#3" in nk:
            return (7, param_name)
        return (9, param_name)


def _split_valve_two_columns(sub_h: pd.DataFrame, mode: str):
    left_rows, right_rows = [], []
    for _, r in sub_h.iterrows():
        nk = _norm_col_key(r["参数"])
        if "supply" in nk or "startoffset" in nk:
            left_rows.append(r)
        elif "return" in nk or "endoffset" in nk:
            right_rows.append(r)
        else:
            left_rows.append(r)
    left_rows.sort(key=lambda r: _valve_sort_rank(r["参数"], mode))
    right_rows.sort(key=lambda r: _valve_sort_rank(r["参数"], mode))
    return left_rows, right_rows


def _render_valve_two_col_panel(
    panel_title: str,
    left_hdr: str,
    right_hdr: str,
    left_rows: list,
    right_rows: list,
    divider_rank_left: int | None = None,
    divider_rank_right: int | None = None,
):
    if not left_rows and not right_rows:
        return
    n_rows = max(len(left_rows), len(right_rows))
    cells_html = [
        f'<div class="hmi-col-hdr">{left_hdr}</div>',
        f'<div class="hmi-col-hdr">{right_hdr}</div>',
    ]
    inserted_div = False
    for i in range(n_rows):
        need_div_l = (
            divider_rank_left is not None
            and i < len(left_rows)
            and _valve_sort_rank(left_rows[i]["参数"], "speed_ref")[0] >= divider_rank_left
        )
        need_div_r = (
            divider_rank_right is not None
            and i < len(right_rows)
            and _valve_sort_rank(right_rows[i]["参数"], "speed_ref")[0] >= divider_rank_right
        )
        if not inserted_div and (need_div_l or need_div_r):
            cells_html.append('<div class="hmi-divider"></div>')
            inserted_div = True
        for rows_list in (left_rows, right_rows):
            if i < len(rows_list):
                r = rows_list[i]
                warn = r["状态"] != "锁定"
                cls_cell = "hmi-cell warn" if warn else "hmi-cell"
                cls_val = "hmi-val warn" if warn else "hmi-val"
                cells_html.append(
                    f'<div class="{cls_cell}"><span class="hmi-name">{r["参数"]}</span>'
                    f'<span class="{cls_val}">{r["数值"]:g} {r["单位"]}</span></div>'
                )
            else:
                cells_html.append("<div></div>")
    st.markdown(
        f'<div class="hmi-panel"><div class="hmi-panel-title">{panel_title}</div><div class="hmi-grid">{"".join(cells_html)}</div></div>',
        unsafe_allow_html=True,
    )


def _build_valve_hmi_html_blocks(df_hmi: pd.DataFrame, lang: str = "zh") -> str:
    if df_hmi is None or df_hmi.empty:
        return ""
    sections = []
    is_en = lang == "en"

    def _paired_rows_html(left_rows, right_rows, divider_rank: int | None = None):
        n_rows = max(len(left_rows), len(right_rows))
        out = []
        inserted_div = False
        for i in range(n_rows):
            if divider_rank is not None and not inserted_div and i < len(left_rows):
                if _valve_sort_rank(left_rows[i]["参数"], "speed_ref")[0] >= divider_rank:
                    out.append("<div class='v-div'></div>")
                    inserted_div = True
            for rows_list in (left_rows, right_rows):
                if i < len(rows_list):
                    r = rows_list[i]
                    warn = r["状态"] != "锁定"
                    cls = "v-card warn" if warn else "v-card"
                    out.append(
                        f"<div class='{cls}'><span class='v-k'>{r['参数']}</span>"
                        f"<strong class='v-v'>{r['数值']:g} {r['单位']}</strong></div>"
                    )
                else:
                    out.append("<div></div>")
        return "".join(out)

    for side in ("A", "B"):
        sub_h = df_hmi[df_hmi["面别"] == side]
        if sub_h.empty:
            continue
        side_lbl = f"Side {side}" if is_en else f"{side}面阀组"
        spd_title = f"{side_lbl} · Speed & Reference" if is_en else f"{side_lbl} · 开关速度 / 参考点"
        cfg_title = f"{side_lbl} · Pos & Offset" if is_en else f"{side_lbl} · 阀位 / 偏移"
        l_hdr = "Supply Valve"
        r_hdr = "Return Valve"

        spd_df = sub_h[sub_h["分组"].isin(["开关速度", "参考点"])]
        cfg_df = sub_h[sub_h["分组"].isin(["阀位", "偏移"])]
        l_spd, r_spd = _split_valve_two_columns(spd_df, "speed_ref")
        l_cfg, r_cfg = _split_valve_two_columns(cfg_df, "pos_offset")
        sections.append(
            f"<div class='v-grid-2'>"
            f"<div class='v-box'><div class='v-title'>{spd_title}</div>"
            f"<div class='v-hdrs'><span>{l_hdr}</span><span>{r_hdr}</span></div>"
            f"<div class='v-cards'>{_paired_rows_html(l_spd, r_spd, divider_rank=4)}</div></div>"
            f"<div class='v-box'><div class='v-title'>{cfg_title}</div>"
            f"<div class='v-hdrs'><span>{l_hdr}</span><span>{r_hdr}</span></div>"
            f"<div class='v-cards'>{_paired_rows_html(l_cfg, r_cfg)}</div></div>"
            f"</div>"
        )
    return "".join(sections)


def render_valve_section(model_label, sub_steady, valve_cols, mean_row, std_row, lang, key_ns):
    t = I18N[lang]
    st.markdown(f"#### {t['valve_title']}")
    df_hmi = build_valve_hmi_dataframe(sub_steady, valve_cols, mean_row, std_row)
    if df_hmi.empty:
        return

    l_hdr = "Supply Valve"
    r_hdr = "Return Valve"

    for side in ("A", "B"):
        sub_h = df_hmi[df_hmi["面别"] == side]
        if sub_h.empty:
            continue
        side_lbl = f"Side {side}" if lang == "en" else f"{side}面阀组"
        spd_title = f"{side_lbl} · Speed & Reference" if lang == "en" else f"{side_lbl} · 开关速度 / 参考点"
        cfg_title = f"{side_lbl} · Pos & Offset" if lang == "en" else f"{side_lbl} · 阀位 / 偏移"

        spd_df = sub_h[sub_h["分组"].isin(["开关速度", "参考点"])]
        cfg_df = sub_h[sub_h["分组"].isin(["阀位", "偏移"])]
        l_spd, r_spd = _split_valve_two_columns(spd_df, "speed_ref")
        l_cfg, r_cfg = _split_valve_two_columns(cfg_df, "pos_offset")

        c_left, c_right = st.columns(2)
        with c_left:
            _render_valve_two_col_panel(
                spd_title,
                l_hdr,
                r_hdr,
                l_spd,
                r_spd,
                divider_rank_left=4,
                divider_rank_right=4,
            )
        with c_right:
            _render_valve_two_col_panel(
                cfg_title,
                l_hdr,
                r_hdr,
                l_cfg,
                r_cfg,
            )

    export_df = df_hmi[["面别", "参数", "数值", "单位", "状态"]].copy()
    render_copyable_table(export_df, f"{key_ns}_{model_label}_valve_hmi_{lang}", lang, compact=True)


@st.cache_data(show_spinner=False)
def build_summary_table(steady_df, numeric_cols_tuple, split_by_file=True, group_by_plan=True):
    numeric_cols = list(numeric_cols_tuple)
    if steady_df.empty or not numeric_cols:
        return pd.DataFrame()
    group_keys = (["来源文件"] if split_by_file and "来源文件" in steady_df.columns else []) + ["极性", "产品型号"] + (["标准_计划号"] if group_by_plan else [])
    agg_dict = {group_keys[-1]: "count"}
    for col in list(dict.fromkeys(numeric_cols)):
        agg_dict[col] = ["mean", "std", "median"]
    grouped = steady_df.groupby(group_keys, dropna=False).agg(agg_dict)
    stat_map = {"mean": "均值", "std": "标准差", "median": "中位数"}
    grouped.columns = ["样本数" if c1 == "count" else f"{c0}_{stat_map.get(c1, c1)}" for c0, c1 in grouped.columns]
    return grouped.reset_index()


def to_excel_bytes(std_df, steady_df, sum_df) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        if sum_df is not None and not sum_df.empty:
            sum_df.to_excel(writer, sheet_name="汇总", index=False)
        if steady_df is not None and not steady_df.empty:
            steady_df.iloc[:50000].to_excel(writer, sheet_name="稳态", index=False)
        if std_df is not None and not std_df.empty:
            std_df.iloc[:50000].to_excel(writer, sheet_name="全量", index=False)
    return buf.getvalue()


def _df_to_html_table(df: pd.DataFrame, table_cls: str = "rep-table") -> str:
    if df is None or df.empty:
        return "<p>-</p>"
    cols = list(df.columns)
    ths = []
    for i, c in enumerate(cols):
        align = "left" if i == 0 else "right"
        ths.append(f"<th style='text-align:{align}'>{c}</th>")
    body_rows = []
    for _, row in df.iterrows():
        tds = []
        for i, c in enumerate(cols):
            val = row[c]
            txt = "-" if pd.isna(val) else str(val)
            align = "left" if i == 0 else "right"
            num_cls = " class='num'" if i > 0 else " class='param'"
            tds.append(f"<td style='text-align:{align}'{num_cls}>{txt}</td>")
        body_rows.append(f"<tr>{''.join(tds)}</tr>")
    return f"<table class='{table_cls}'><thead><tr>{''.join(ths)}</tr></thead><tbody>{''.join(body_rows)}</tbody></table>"


def build_visual_html_report(model_label, sub_steady, sub_all, numeric_cols, temp_selected, fan_selected, speed_col=None, lang="zh", show_values=False) -> bytes:
    _ = sub_all
    t = I18N[lang]
    mean_row = sub_steady[numeric_cols].mean(numeric_only=True)
    std_row = sub_steady[numeric_cols].std(numeric_only=True)
    blocks = []
    df_core = build_core_process_dataframe(sub_steady, numeric_cols, mean_row, std_row, speed_col=speed_col, lang=lang)
    if not df_core.empty:
        blocks.append(f"<section class='card'><h3>{t['core_param_title']}</h3><div class='core-wrap'>{_df_to_html_table(df_core, 'rep-table core-table')}</div></section>")
    valve_cols = [c for c in numeric_cols if is_coating_valve_col(c)]
    if valve_cols:
        df_hmi = build_valve_hmi_dataframe(sub_steady, valve_cols, mean_row, std_row)
        vis_valve = _build_valve_hmi_html_blocks(df_hmi, lang=lang)
        df_vh = df_hmi[["面别", "参数", "数值", "单位", "状态"]]
        blocks.append(
            f"<section class='card'><h3>{t['valve_title']}</h3>{vis_valve}"
            f"<details style='margin-top:10px'><summary>明细表</summary>{_df_to_html_table(df_vh)}</details></section>"
        )
    if temp_selected or fan_selected:
        fig_tf = build_temp_fan_dual_axis_chart(mean_row, temp_selected, fan_selected, lang=lang, show_values=show_values)
        df_tf = build_combined_temp_fan_table(mean_row, temp_selected, fan_selected)
        blocks.append(f"<section class='card'><h3>{t['temp_fan_chart_title']}</h3>{fig_tf.to_html(full_html=False, include_plotlyjs='cdn')}</section>")
        blocks.append(f"<section class='card'><h3>{t['temp_fan_table_title']}</h3>{_df_to_html_table(df_tf)}</section>")
    dif_cols = [c for c in numeric_cols if is_drying_dif_pressure_col(c)]
    if dif_cols:
        dif_item = "DIF Presssure" if any("presssure" in _norm_col_key(c) for c in dif_cols) else "DIF Pressure"
        fig_dif = build_dif_pressure_chart(mean_row, dif_item, lang=lang)
        df_dif = build_combined_temp_fan_table(mean_row, [], [dif_item])
        blocks.append(f"<section class='card'><h3>{t['dif_zone_title']}</h3>{fig_dif.to_html(full_html=False, include_plotlyjs='cdn')}{_df_to_html_table(df_dif)}</section>")
    html_doc = f"""<!DOCTYPE html><html><head><meta charset="utf-8"/><style>
body{{font-family:"Microsoft YaHei","Segoe UI",Arial,sans-serif;margin:20px;background:#f4f6f9;color:#0f172a}}
h2{{margin:0 0 14px;font-size:20px;font-weight:700}}
h3{{margin:0 0 10px;font-size:15px;font-weight:700;color:#1e293b}}
.card{{background:#fff;padding:16px 18px;border-radius:10px;margin-bottom:14px;border:1px solid #e2e8f0;box-shadow:0 1px 2px rgba(15,23,42,.04)}}
.core-wrap{{max-width:960px}}
.rep-table{{width:100%;border-collapse:collapse;font-size:13px}}
.rep-table th{{background:#f8fafc;color:#334155;font-weight:700;border-top:1px solid #cbd5e1;border-bottom:1.5px solid #94a3b8;padding:8px 12px}}
.rep-table td{{border-bottom:1px solid #e2e8f0;padding:7px 12px;color:#1e293b}}
.rep-table tbody tr:nth-child(even){{background:#fafbfd}}
.rep-table td.num{{font-variant-numeric:tabular-nums;font-weight:600}}
.core-table th:first-child,.core-table td:first-child{{width:52%}}
.core-table th:nth-child(2),.core-table td:nth-child(2){{width:24%}}
.core-table th:nth-child(3),.core-table td:nth-child(3){{width:24%}}
.v-grid-2{{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:10px}}
.v-box{{border:1px solid #cbd5e1;border-radius:8px;padding:9px 10px;background:#f8fafc}}
.v-title{{font-weight:700;font-size:12.5px;color:#1e3a8a;margin-bottom:6px;border-bottom:1px solid #e2e8f0;padding-bottom:4px}}
.v-hdrs{{display:grid;grid-template-columns:1fr 1fr;gap:6px;font-size:11.5px;font-weight:700;color:#0369a1;margin-bottom:5px;padding:0 2px}}
.v-cards{{display:grid;grid-template-columns:1fr 1fr;gap:5px}}
.v-div{{grid-column:1/-1;border-top:1px dashed #cbd5e1;margin:2px 0}}
.v-card{{display:flex;justify-content:space-between;align-items:center;background:#fff;border:1px solid #e2e8f0;border-radius:5px;padding:5px 8px;font-size:12px}}
.v-card.warn{{border-color:#f59e0b;background:#fffbeb}}
.v-k{{color:#334155;padding-right:6px}}
.v-v{{color:#0f172a;font-variant-numeric:tabular-nums;white-space:nowrap}}
</style></head><body><h2>{t['rep_title'].format(m=model_label)}</h2>{''.join(blocks)}</body></html>"""
    return html_doc.encode("utf-8")


def render_model_report_page(sub_steady, sub_all, numeric_cols, model_label, temp_selected, fan_selected, speed_col=None, lang="zh", key_ns="p3", show_values=False):
    t = I18N[lang]
    if "是否稳态" in sub_steady.columns:
        sub_steady = sub_steady[sub_steady["是否稳态"]].copy()
    if sub_steady.empty:
        st.warning("No steady rows for this model." if lang == "en" else f"{model_label} 在当前稳态规则下没有稳态记录。")
        return
    mean_row = sub_steady[numeric_cols].mean(numeric_only=True)
    std_row = sub_steady[numeric_cols].std(numeric_only=True)
    scol = speed_col if (speed_col and speed_col in numeric_cols) else None

    html_key = f"vis_html_{key_ns}_{model_label}_{lang}"
    if st.button(t["gen_vis"].format(m=model_label), key=f"gen_vis_{key_ns}_{model_label}_{lang}"):
        st.session_state[html_key] = build_visual_html_report(model_label, sub_steady, sub_all, numeric_cols, temp_selected, fan_selected, speed_col=scol, lang=lang, show_values=show_values)
    if html_key in st.session_state:
        st.download_button(t["dl_vis"].format(m=model_label), st.session_state[html_key], file_name=f"{model_label}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.html", mime="text/html", key=f"dl_vis_{key_ns}_{model_label}_{lang}")

    df_core = build_core_process_dataframe(sub_steady, numeric_cols, mean_row, std_row, speed_col=scol, lang=lang)
    if not df_core.empty:
        st.markdown(f"#### {t['core_param_title']}")
        render_copyable_table(df_core, f"{key_ns}_{model_label}_core_{lang}", lang, compact=True)

    valve_cols = [c for c in numeric_cols if is_coating_valve_col(c)]
    if valve_cols:
        render_valve_section(model_label, sub_steady, valve_cols, mean_row, std_row, lang, key_ns)

    tension_cols = [c for c in numeric_cols if any(k in str(c) for k in ["张力", "tension", "Tension"])]
    if tension_cols:
        st.markdown(f"#### {t['tension_title']}")
        fig_tension = build_tension_chart(mean_row, tension_cols, f"{model_label} · {t['tension_title']}", lang=lang)
        if fig_tension:
            st.plotly_chart(fig_tension, use_container_width=True, config={"scrollZoom": False})

    if temp_selected or fan_selected:
        st.markdown(f"#### {t['temp_fan_chart_title']}")
        st.plotly_chart(
            build_temp_fan_dual_axis_chart(mean_row, temp_selected, fan_selected, lang=lang, show_values=show_values),
            use_container_width=True, config={"scrollZoom": False, "doubleClick": "reset"},
        )
        st.markdown(f"#### {t['temp_fan_table_title']}")
        render_copyable_table(build_combined_temp_fan_table(mean_row, temp_selected, fan_selected), f"{key_ns}_{model_label}_tf_sum", lang, compact=True)

    dif_cols = [c for c in numeric_cols if is_drying_dif_pressure_col(c)]
    if dif_cols:
        st.divider()
        st.markdown(f"#### {t['dif_zone_title']}")
        dif_item = "DIF Presssure" if any("presssure" in _norm_col_key(c) for c in dif_cols) else "DIF Pressure"
        st.plotly_chart(build_dif_pressure_chart(mean_row, dif_item, lang=lang), use_container_width=True, config={"scrollZoom": False})
        render_copyable_table(build_combined_temp_fan_table(mean_row, [], [dif_item]), f"{key_ns}_{model_label}_dif_sum", lang, compact=True)


def render_full_workspace(std_df, numeric_cols, t, lang_choice, key_ns="p3"):
    with st.expander(t["exp_steady"], expanded=False):
        r1, r2, r3, r4 = st.columns(4)
        default_spd_idx = find_default_speed_col_idx(numeric_cols)
        default_gap_cols = [c for c in numeric_cols if any(k in str(c).lower() for k in ["刀距", "涂布头现位置", "现位置", "die gap"])]
        default_pump_cols = [c for c in numeric_cols if any(k in str(c).lower() for k in ["泵速度", "pump speed"])]
        with r1:
            speed_col = st.selectbox(t["spd_col"], [t["none_opt"]] + numeric_cols, index=default_spd_idx + 1 if numeric_cols else 0, key=f"{key_ns}_spd")
            min_speed = st.number_input(t["min_spd"], min_value=0.0, value=20.0, step=1.0, key=f"{key_ns}_min_spd")
            spd_tol = st.number_input(t["spd_tol"], min_value=0.1, value=1.0, step=0.1, format="%.1f", key=f"{key_ns}_spd_tol")
            max_speed_jump = st.number_input(t["max_jump"], min_value=0.1, value=1.0, step=0.1, format="%.1f", key=f"{key_ns}_max_jump")
        with r2:
            gap_cols = st.multiselect(t["gap_cols"], numeric_cols, default=default_gap_cols, key=f"{key_ns}_gap_cols")
            gap_tol = st.number_input(t["gap_tol"], min_value=0.1, value=5.0, step=0.5, format="%.1f", key=f"{key_ns}_gap_tol")
            max_gap_jump = st.number_input(t["max_gap_jump"], min_value=0.1, value=5.0, step=0.5, format="%.1f", key=f"{key_ns}_max_gap_jump")
            buffer_rows = st.number_input(t["buf_rows"], min_value=0, value=1, step=1, key=f"{key_ns}_buf")
        with r3:
            pump_cols = st.multiselect(t["pump_cols"], numeric_cols, default=default_pump_cols, key=f"{key_ns}_pump_cols")
            max_pump_jump = st.number_input(t["max_pump_jump"], min_value=0.1, value=8.0, step=1.0, key=f"{key_ns}_max_pump_jump")
            default_watch = [c for c in numeric_cols if any(k in c.lower() for k in ["线速", "线速度", "line speed", "泵速度", "pump speed"]) and "阀" not in c][:3]
            watch_cols = st.multiselect(t["watch_cols"], numeric_cols, default=default_watch or numeric_cols[: min(3, len(numeric_cols))], key=f"{key_ns}_watch")
        with r4:
            rolling_win = st.number_input(t["roll_win"], min_value=3, value=5, step=1, key=f"{key_ns}_win")
            max_std_ratio = st.number_input(t["max_std"], min_value=0.01, value=0.08, step=0.01, format="%.2f", key=f"{key_ns}_std")
            split_by_file = st.checkbox(t["split_file"], value=True, key=f"{key_ns}_split")
            group_by_plan = st.checkbox(t["group_plan"], value=True, key=f"{key_ns}_grp")

    active_speed_col = None if speed_col == t["none_opt"] else speed_col
    checked_df = filter_unstable_segments(
        std_df, active_speed_col, min_speed, spd_tol, max_speed_jump,
        tuple(gap_cols), gap_tol, max_gap_jump, tuple(pump_cols), max_pump_jump,
        int(buffer_rows), tuple(watch_cols), int(rolling_win), max_std_ratio,
    )

    f1, f2, f3, f4 = st.columns(4)
    file_opts = sorted(checked_df["来源文件"].dropna().unique())
    pol_opts = sorted(checked_df["极性"].dropna().unique())
    mod_opts = sorted(checked_df["产品型号"].dropna().unique())
    plan_opts = sorted(checked_df["标准_计划号"].dropna().unique())
    for _k, _sig, _opts in [
        (f"{key_ns}_f_file", f"{key_ns}_sig_file", file_opts),
        (f"{key_ns}_f_pol", f"{key_ns}_sig_pol", pol_opts),
        (f"{key_ns}_f_mod", f"{key_ns}_sig_mod", mod_opts),
        (f"{key_ns}_f_plan", f"{key_ns}_sig_plan", plan_opts),
    ]:
        if st.session_state.get(_sig) != tuple(_opts) or _k not in st.session_state:
            st.session_state[_sig] = tuple(_opts)
            st.session_state[_k] = list(_opts)
    sel_file = f1.multiselect(t["flt_file"], file_opts, key=f"{key_ns}_f_file")
    sel_pol = f2.multiselect(t["flt_pol"], pol_opts, key=f"{key_ns}_f_pol")
    sel_mod = f3.multiselect(t["flt_mod"], mod_opts, key=f"{key_ns}_f_mod")
    sel_plan = f4.multiselect(t["flt_plan"], plan_opts, key=f"{key_ns}_f_plan")

    temp_avail_items = discover_zone_item_types(numeric_cols, kind="temp", max_zones=8)
    fan_avail_items = discover_zone_item_types(numeric_cols, kind="fan", max_zones=8)
    cfg_key = f"applied_chart_cfg_{key_ns}"
    if cfg_key not in st.session_state:
        st.session_state[cfg_key] = {"temp_selected": list(temp_avail_items), "fan_selected": list(fan_avail_items), "show_values": False}
    applied_cfg = st.session_state[cfg_key]

    with st.expander(t["exp_chart_cfg"], expanded=True):
        with st.form(f"chart_axis_form_{key_ns}"):
            c_t1, c_t2 = st.columns(2)
            with c_t1:
                st.markdown(t["temp_cfg_title"])
                form_temp_sel = st.multiselect(t["temp_sel"], options=temp_avail_items, default=[x for x in applied_cfg["temp_selected"] if x in temp_avail_items])
            with c_t2:
                st.markdown(t["fan_cfg_title"])
                form_fan_sel = st.multiselect(t["fan_sel"], options=fan_avail_items, default=[x for x in applied_cfg["fan_selected"] if x in fan_avail_items])
            form_show_vals = st.checkbox(t["show_pt_vals"], value=bool(applied_cfg.get("show_values", False)))
            if st.form_submit_button(t["apply_chart"], type="primary"):
                st.session_state[cfg_key] = {
                    "temp_selected": [x for x in form_temp_sel if x in temp_avail_items],
                    "fan_selected": [x for x in form_fan_sel if x in fan_avail_items],
                    "show_values": bool(form_show_vals),
                }
                applied_cfg = st.session_state[cfg_key]

    view_all = checked_df[checked_df["来源文件"].isin(sel_file) & checked_df["极性"].isin(sel_pol) & checked_df["产品型号"].isin(sel_mod) & checked_df["标准_计划号"].isin(sel_plan)].copy()
    view_steady = view_all[view_all["是否稳态"]].copy()

    render_mode = st.radio(t["render_mode"], [t["mode_focus"], t["mode_all"]], horizontal=True, key=f"{key_ns}_rmode")
    top_tabs = st.tabs(t["tabs"])

    with top_tabs[0]:
        if not sel_mod:
            st.info("Please select at least one model." if lang_choice == "en" else "请至少选择一个产品型号。")
            return
        if render_mode == t["mode_focus"]:
            active_model = st.selectbox(t["pick_model"], sel_mod, key=f"{key_ns}_active_model_focus")
            render_model_report_page(view_steady[view_steady["产品型号"] == active_model].copy(), view_all[view_all["产品型号"] == active_model].copy(), numeric_cols, active_model, applied_cfg["temp_selected"], applied_cfg["fan_selected"], active_speed_col, lang_choice, key_ns, show_values=bool(applied_cfg.get("show_values", False)))
        else:
            sub_m_tabs = st.tabs([f"{t['model_prefix']}: {m}" for m in sel_mod])
            for idx, m_code in enumerate(sel_mod):
                with sub_m_tabs[idx]:
                    render_model_report_page(view_steady[view_steady["产品型号"] == m_code].copy(), view_all[view_all["产品型号"] == m_code].copy(), numeric_cols, m_code, applied_cfg["temp_selected"], applied_cfg["fan_selected"], active_speed_col, lang_choice, key_ns, show_values=bool(applied_cfg.get("show_values", False)))

    with top_tabs[1]:
        view_summary = build_summary_table(view_steady, tuple(numeric_cols), split_by_file=split_by_file, group_by_plan=group_by_plan)
        render_copyable_table(view_summary, f"{key_ns}_sum_{lang_choice}", lang_choice, compact=True)

    with top_tabs[2]:
        removed_df = view_all[~view_all["是否稳态"]].copy()
        if not removed_df.empty:
            render_copyable_table(removed_df, f"{key_ns}_rem_{lang_choice}", lang_choice, compact=True)
        else:
            st.caption("No filtered rows." if lang_choice == "en" else "当前筛选下没有被剔除的非稳态记录。")

    with top_tabs[3]:
        if st.button("导出 (.xlsx)", type="primary", key=f"{key_ns}_prep_exp"):
            sum_for_export = build_summary_table(view_steady, tuple(numeric_cols), split_by_file=split_by_file, group_by_plan=group_by_plan)
            st.session_state[f"{key_ns}_xlsx"] = to_excel_bytes(view_all, view_steady, sum_for_export)
        if f"{key_ns}_xlsx" in st.session_state:
            st.download_button("下载 .xlsx", st.session_state[f"{key_ns}_xlsx"], file_name=f"{key_ns}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx", key=f"{key_ns}_dl_xlsx")
        render_copyable_table(view_all, f"{key_ns}_detail_{lang_choice}", lang_choice, compact=True)


# ==============================================================================
# 主程序入口
# ==============================================================================
if "raw_log_df" not in st.session_state:
    st.session_state.raw_log_df = generate_demo_log_df()
if "new_raw_log_df" not in st.session_state:
    st.session_state.new_raw_log_df = pd.DataFrame()

with st.sidebar:
    lang_choice = st.radio("Language", ["zh", "en"], format_func=lambda x: "简体中文" if x == "zh" else "English", horizontal=True)
    t = I18N[lang_choice]
    st.divider()
    pipe_choice = st.radio(t["sb_pipe"], ["p4", "p3"], format_func=lambda x: t["pipe_new"] if x == "p4" else t["pipe_old"])
    st.divider()

    if pipe_choice == "p4":
        st.markdown(f"### {t['sb_import_p4']}")
        new_files = st.file_uploader(t["sb_upload_new"], type=["xlsx", "csv"], accept_multiple_files=True, key="up_p4")
        new_append = st.checkbox(t["sb_append"], value=True, key="app_p4")
        apply_div10 = st.checkbox(t["sb_scale_div10"], value=True, key="div10_p4")
        custom_model = st.text_input(t["sb_custom_model"], value="", placeholder=t["sb_custom_model_ph"], key="model_p4")
        if new_files:
            imported_list = []
            for uf in new_files:
                tmp = read_uploaded_log_file(uf.name, uf.getvalue())
                tmp["来源文件"] = uf.name
                imported_list.append(tmp)
            if imported_list:
                combined_new = pd.concat(imported_list, ignore_index=True, sort=False)
                sig = tuple((uf.name, uf.size) for uf in new_files)
                if st.session_state.get("new_batch_sig") != sig:
                    st.session_state.new_raw_log_df = pd.concat([st.session_state.new_raw_log_df, combined_new], ignore_index=True, sort=False) if (new_append and not st.session_state.new_raw_log_df.empty) else combined_new
                    st.session_state.new_batch_sig = sig
        if st.button(t["sb_clear_new"], key="clr_p4"):
            st.session_state.new_raw_log_df = pd.DataFrame()
            st.session_state.pop("new_batch_sig", None)
            st.cache_data.clear()
            st.rerun()
    else:
        st.markdown(f"### {t['sb_import_p3']}")
        uploaded_files = st.file_uploader(t["sb_upload"], type=["xlsx", "csv"], accept_multiple_files=True, key="up_p3")
        append_mode = st.checkbox(t["sb_append"], value=False, key="app_p3")
        if uploaded_files:
            imported_list = []
            for uf in uploaded_files:
                tmp = read_uploaded_log_file(uf.name, uf.getvalue())
                tmp["来源文件"] = uf.name
                imported_list.append(tmp)
            if imported_list:
                combined_new = pd.concat(imported_list, ignore_index=True)
                sig = tuple((uf.name, uf.size) for uf in uploaded_files)
                if st.session_state.get("last_batch_sig") != sig:
                    st.session_state.raw_log_df = pd.concat([st.session_state.raw_log_df, combined_new], ignore_index=True) if (append_mode and st.session_state.get("has_user_import")) else combined_new
                    st.session_state.has_user_import = True
                    st.session_state.last_batch_sig = sig
        if st.button(t["sb_reset"], key="rst_p3"):
            st.session_state.raw_log_df = generate_demo_log_df()
            st.session_state.has_user_import = False
            st.rerun()
        strip_leading = st.checkbox(t["sb_strip"], value=True, key="strip_p3")
        pos_chars = tuple(sorted({x.strip().upper() for x in st.text_input(t["sb_pos"], value="+", key="pos_p3").split(",") if x.strip()}))
        neg_chars = tuple(sorted({x.strip().upper() for x in st.text_input(t["sb_neg"], value="-", key="neg_p3").split(",") if x.strip()}))

if pipe_choice == "p4":
    st.title(t["page_title_p4"])
    raw_df = st.session_state.new_raw_log_df
    if not raw_df.empty:
        all_cols = list(raw_df.columns)
        with st.expander(t["exp_map"], expanded=False):
            def_t = next((i for i, c in enumerate(all_cols) if any(k in str(c).lower() for k in ["time", "时间", "date"])), 0)
            time_col = st.selectbox(t["time_col"], all_cols, index=def_t, key="p4_time_col")
        std_df, numeric_cols, scaled_cols = standardize_new_device_logs(raw_df, time_col, apply_div10=apply_div10, custom_model=custom_model, cache_ver=11)
        if apply_div10 and scaled_cols:
            with st.expander(f"已换算 ({len(scaled_cols)})", expanded=False):
                st.write(", ".join(scaled_cols))
        p4_tabs = st.tabs(t["p4_main_tabs"])
        with p4_tabs[0]:
            render_full_workspace(std_df, numeric_cols, t, lang_choice, key_ns="p4")
        with p4_tabs[1]:
            render_anomaly_workspace(std_df, numeric_cols, t, lang_choice, key_ns="p4")
    else:
        st.info("Upload Plant4 log files (.xlsx / .csv) from the sidebar to begin." if lang_choice == "en" else "请在左侧边栏导入 Plant4 Log 文件（.xlsx / .csv）。")
else:
    st.title(t["page_title_p3"])
    raw_df = st.session_state.raw_log_df
    all_cols = list(raw_df.columns)
    with st.expander(t["exp_map"], expanded=False):
        c_m1, c_m2 = st.columns(2)
        def_p = next((i for i, c in enumerate(all_cols) if any(k in str(c) for k in ["计划", "plan"])), 0)
        def_t = next((i for i, c in enumerate(all_cols) if any(k in str(c) for k in ["时间", "time"])), min(1, len(all_cols) - 1))
        plan_col = c_m1.selectbox(t["plan_col"], all_cols, index=def_p, key="p3_plan_col")
        time_col = c_m2.selectbox(t["time_col"], all_cols, index=def_t, key="p3_time_col")
    std_df, numeric_cols = standardize_logs(raw_df, plan_col, time_col, strip_leading, pos_chars, neg_chars)
    render_full_workspace(std_df, numeric_cols, t, lang_choice, key_ns="p3")