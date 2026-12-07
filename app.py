"""跨文档企业实体对齐的 Streamlit 演示。"""
from __future__ import annotations

from collections import Counter

import streamlit as st

from src.common import DEMO_MENTIONS_PATH, MENTION_BENCHMARK_PATH, load_course_kb
from src.mention_batch import align_csv, render_csv
from src.mention_evaluation import evaluate_mentions
from src.resolver import resolve_mention


STATUS_LABELS = {"ALIGNED": "已对齐", "NEEDS_REVIEW": "待复核", "UNMATCHED": "未匹配"}


def show_batch(kb):
    source = st.radio("输入数据", ["上传 CSV", "内置示例"], horizontal=True)
    try:
        if source == "内置示例":
            with DEMO_MENTIONS_PATH.open(encoding="utf-8-sig", newline="") as stream:
                text = stream.read()
        else:
            uploaded = st.file_uploader("选择企业提及 CSV", type=["csv"])
            if uploaded is None:
                return
            text = uploaded.getvalue().decode("utf-8-sig")
        columns, rows = align_csv(text, kb)
    except (OSError, ValueError) as exc:
        st.error(f"无法处理 CSV。{exc}")
        return

    counts = Counter(row["status"] for row in rows)
    for column, (status, label) in zip(st.columns(3), STATUS_LABELS.items()):
        column.metric(label, counts[status])
    st.dataframe(rows)
    st.download_button("下载对齐结果", render_csv(columns, rows, spreadsheet_safe=True).encode("utf-8-sig"),
                       file_name="aligned.csv", mime="text/csv")


def show_single(kb):
    with st.form("single-mention"):
        mention = st.text_input("企业名称或简称", value="通富微电")
        context = st.text_area("原文上下文", value="通富微电子股份有限公司从事半导体封装测试。")
        submitted = st.form_submit_button("对齐单条提及")
    if submitted and mention.strip():
        baseline, evidence = st.columns(2)
        baseline.markdown("**名称基线**")
        baseline.json(resolve_mention(mention, context, kb, use_evidence=False))
        evidence.markdown("**证据方案**")
        evidence.json(resolve_mention(mention, context, kb))


def show_evaluation(kb):
    try:
        with MENTION_BENCHMARK_PATH.open(encoding="utf-8-sig", newline="") as stream:
            report = evaluate_mentions(stream.read(), kb)
    except (OSError, ValueError) as exc:
        st.error(f"无法读取评测。{exc}")
        return

    verified, pending = st.columns(2)
    verified.metric("已核验样本", report["verified_count"])
    pending.metric("待核验样本", report["pending_count"])
    if not report["ready"]:
        st.info("每类至少 10 条、总计至少 40 条通过双人复核后生成正式对比结果。")
        return
    st.json({"名称基线": report["baseline"], "证据方案": report["evidence"]})
    if report["cases"]:
        st.dataframe(report["cases"])


st.set_page_config(page_title="中文企业实体对齐", page_icon="🔎", layout="wide")
st.title("中文企业批量对齐与消歧")

try:
    kb = load_course_kb()
except (OSError, ValueError) as exc:
    st.error(f"无法加载课程参考库。{exc}")
    st.stop()

st.sidebar.caption(f"参考库 {kb['snapshot_version']}")
st.sidebar.metric("参考实体", len(kb["entities"]))

batch_tab, single_tab, evaluation_tab, reference_tab = st.tabs(["批量对齐", "单条对齐", "逐条评测", "参考库"])
with batch_tab:
    show_batch(kb)
with single_tab:
    show_single(kb)
with evaluation_tab:
    show_evaluation(kb)
with reference_tab:
    st.dataframe([
        {"实体 ID": entity["entity_id"], "公司全称": entity["standard_name"],
         "证券代码": entity.get("security_code"), "统一社会信用代码": entity.get("unified_social_credit_code"),
         "别名": "、".join(entity.get("aliases", []))}
        for entity in kb["entities"]
    ])
