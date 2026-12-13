"""Streamlit 交互演示：比较基线与参考知识库增强对齐。"""
from __future__ import annotations

import json
from pathlib import Path

import streamlit as st

from src.aligner_baseline import literal_decision, llm_decision
from src.aligner_improved import align
from src.common import BENCHMARK_PATH, KB_PATH
from src.evaluator import evaluate

st.set_page_config(page_title="中文金融实体对齐", page_icon="🔎", layout="wide")
st.title("中文金融实体对齐与消歧系统")
st.caption("对比字面基线与外部参考知识库增强方案；结果展示候选证据，需结合原文核验。")

if not KB_PATH.exists():
    st.warning("尚未构建参考知识库。请先运行 `python main.py collect --workbook 企业实体对齐名单筛选.xlsx`。")
    st.stop()
kb = json.loads(KB_PATH.read_text(encoding="utf-8"))
with st.sidebar:
    st.subheader("知识库概况")
    st.metric("参考实体", len(kb.get("entities", [])))
    st.metric("配对案例", len(kb.get("relations", [])))
    st.caption("信用代码已附公开来源；境外主体标记不适用。评测使用人工核验文件。")

tab_align, tab_eval, tab_data = st.tabs(["实体对齐演示", "评测结果", "知识库"])
with tab_align:
    col1, col2 = st.columns(2)
    with col1:
        mention = st.text_input("待对齐名称或提及", value="通富微电")
    with col2:
        compare = st.text_input("比较名称（基线使用）", value="通富微电子股份有限公司")
    context = st.text_area("原文上下文", value="通富微电子股份有限公司从事半导体封装测试业务，证券代码002156。", height=130)
    run_llm = st.checkbox("同时运行纯 LLM 基线（需要 OPENAI_API_KEY）", value=False)
    rerank_llm = st.checkbox("改进方案使用候选证据进行 LLM 精排（需要 OPENAI_API_KEY）", value=False)
    if st.button("开始对齐", type="primary"):
        baseline = literal_decision(mention, compare)
        proposed = align(mention, context, kb, use_llm=rerank_llm)
        a, b = st.columns(2)
        with a:
            st.subheader("字面相似度基线")
            st.write(f"相似度：{baseline['score']:.3f}；是否合并：{baseline['decision']}")
        with b:
            st.subheader("参考知识库增强方案")
            st.write(f"判定：{proposed['decision']}；状态：{proposed['status']}；阶段：{proposed['stage']}")
            st.write(f"置信分：{proposed['confidence']:.3f}")
            st.json(proposed.get("candidates", []))
        if run_llm:
            st.subheader("纯 LLM 基线")
            st.json(llm_decision(mention, compare, context))
with tab_eval:
    if BENCHMARK_PATH.exists():
        samples = json.loads(BENCHMARK_PATH.read_text(encoding="utf-8"))
        report = evaluate(samples, kb)
        if report["labeled_count"] == 0:
            st.info(f"{report['message']} 当前 {report['pending_count']} 条样本待人工标注。")
        else:
            st.metric("去重后已标注样本", report["labeled_count"])
            st.caption(
                f"原始 {report.get('sample_count', report['labeled_count'] + report['pending_count'])} 条，"
                f"去重 {report.get('duplicate_count', 0)} 条，"
                f"待核验 {report['pending_count']} 条。重复输入仅计一次。"
            )
            for limitation in report.get("limitations", []):
                st.info(limitation)
            st.json({"baseline": report["baseline"], "improved": report["improved"]})
            st.write(f"增强方案双侧解析覆盖率：{report.get('coverage', 0):.2%}；待核验：{report['pending_count']} 条")
            st.dataframe(report["bad_cases"], width="stretch")
    else:
        st.info("评测集尚未创建。")
with tab_data:
    st.dataframe([{"统一社会信用代码": e.get("entity_id") or "境外注册，不适用",
                   "公司全称": e["standard_name"], "证券代码": e.get("security_code"),
                   "别名": "、".join(e.get("aliases", [])), "行业": e.get("industry"),
                   "业务环节": e.get("business_segment")} for e in kb.get("entities", [])],
                 width="stretch")
