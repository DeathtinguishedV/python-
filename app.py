"""Guided, session-local interface to the offline enterprise resolver."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import streamlit as st

from src.common import BENCHMARK_PATH, DEMO_MENTIONS_PATH, MENTION_BENCHMARK_PATH, load_course_kb
from src.knowledge import load_full_kb
from src.mention_batch import align_records, read_records, render_records
from src.mention_evaluation import evaluate_mentions
from src.presentation import FIELDS, SIGNALS, STATUS, group_view, reason, result_view
from src.resolver import resolve_mention

DEMO = DEMO_MENTIONS_PATH.parent


def reset():
    generation = st.session_state.get("generation", 0)
    st.session_state.clear()
    st.session_state.generation = generation + 1


def guide():
    with st.expander("使用说明 · 怎样准备自己的数据？"):
        st.write("每行填写一处企业名称。同一家公司出现在两篇文档中，请写两行，使用不同编号。")
        st.table([{"字段": name, "含义": label, "填写要求": "必填" if i < 3 else "选填"}
                  for i, (name, label) in enumerate(FIELDS.items())])
        st.write("用 UTF-8 保存。JSON 使用对象数组。编号、代码和名称都按文本填写，"
                 "例如证券代码 `002156`。交易对方的代码只放在原文上下文里。")
        st.write("建议先下载模板，将“三环集团”的地区从武汉改为潮州，再比较结果。"
                 "地区与上下文相互矛盾时，系统会提示复核。")
        st.caption("上传内容仅用于当前会话。需要修正时请修改原文件再上传，勿上传敏感数据。")


def decode_records(data, fmt):
    try:
        return read_records(data.decode("utf-8-sig"), fmt)
    except UnicodeDecodeError as exc:
        raise ValueError("无法读取文件编码，请另存为 UTF-8 格式再上传。") from exc


def show_table(rows):
    # Streamlit's toolbar can export any displayed table independently of our full download.
    from src.common import spreadsheet_safe_value

    cells = [{key: spreadsheet_safe_value(value) for key, value in row.items()} for row in rows]
    st.dataframe(cells, hide_index=True, width="stretch")


def input_panel():
    with st.container(key="work", border=True):
        left, right = st.columns(2, gap="large")
        with left:
            st.subheader("第一次使用")
            st.caption("7 条记录，体验同企归一、同名消歧和证据冲突。")
            demo = st.button("立即体验示例", type="primary", width="stretch")
            real = st.button("查看两份真实公告的对齐结果", width="stretch")
        with right:
            st.subheader("上传自己的文件")
            uploaded = st.file_uploader("选择 CSV 或 JSON 文件", type=["csv", "json"],
                                        label_visibility="collapsed", key=f"input_{st.session_state.get('generation', 0)}")
            with st.container(horizontal=True):
                for fmt in ("csv", "json"):
                    template = (DEMO / f"template.{fmt}").read_text(encoding="utf-8")
                    st.download_button(f"下载 {fmt.upper()} 模板", template.encode("utf-8-sig" if fmt == "csv" else "utf-8"),
                                       file_name=f"template.{fmt}", on_click="ignore")
        guide()
        if demo or real:
            file = DEMO / "announcements.json" if real else DEMO_MENTIONS_PATH
            return ("公告原文示例" if real else "内置示例", file.suffix[1:], file.read_bytes())
        if uploaded is not None:
            fmt = Path(uploaded.name).suffix[1:].lower()
            data = uploaded.getvalue()
            rows = decode_records(data, fmt)
            st.subheader(f"预览 · 共 {len(rows)} 条记录")
            st.caption("显示前 5 条，文件中的其他列也会保留。")
            show_table([{label: r[k] for k, label in FIELDS.items() if k in r} for r in rows[:5]])
            if st.button("开始对齐", type="primary"):
                return uploaded.name, fmt, data
    return None


def details(row, kb):
    st.text(f"{row['mention']}  →  {row['canonical_name'] or STATUS[row['status']]}")
    st.info(reason(row))
    if "source_doc" in row:
        st.text(f"来源文档  {row['source_doc']}")
    if "source_field" in row and "start" in row and "end" in row:
        st.text(f"原文位置  {row['source_field']} 的字符区间 [{row['start']}, {row['end']})")
    if row.get("context"):
        st.text(row["context"])
    by_id = {e["entity_id"]: e for e in kb["entities"]}
    for candidate in row["candidates"]:
        key = candidate["entity_id"]
        hits = dict.fromkeys(
            f"{SIGNALS[e['kind']]}“{e['value']}”" for e in row["evidence"]
            if e["entity_id"] == key and e["kind"] in SIGNALS
        )
        st.text(f"{key}  {candidate['canonical_name']}\n" + ("、".join(hits) or "名称相近"))
        sources = by_id[key].get("sources", [])
        if sources:
            st.link_button("查看参考资料 · " + sources[0]["title"], sources[0]["url"])
    with st.expander("查看原始字段与完整证据"):
        st.json(row)


def results(label, fmt, rows, kb):
    with st.container(key="results", border=True):
        with st.container(horizontal=True, vertical_alignment="center"):
            st.subheader(f"对齐完成 · {len(rows)} 条记录")
            st.button("重新开始", on_click=reset)
        st.text(label)
        counts = Counter(row["status"] for row in rows)
        st.html('<div class="counts">' + "".join(
            f"<div><b>{counts[key]}</b>{value}</div>" for key, value in STATUS.items()
        ) + "</div>")
        st.caption("待复核表示证据不足或冲突。未匹配表示当前参考库中没有合适的候选。")
        view = st.pills("查看结果", ["全部", *STATUS.values(), "按法人分组"], default="全部",
                        required=True, label_visibility="collapsed", key="view")
        if view == "按法人分组":
            st.caption("只汇总已对齐的记录。每家法人占一行，下载仍保留所有原始记录。")
            shown = [r for r in rows if r["status"] == "ALIGNED"]
            table = group_view(shown)
        else:
            shown = [r for r in rows if view == "全部" or STATUS[r["status"]] == view]
            table = result_view(shown)
        if table:
            show_table(table)
        else:
            st.info("当前没有这类记录。请切换到其他分类。")
        output = render_records(rows, fmt, spreadsheet_safe=True)
        st.download_button(f"下载完整结果 · {fmt.upper()}（{len(rows)} 条）",
                           output.encode("utf-8-sig" if fmt == "csv" else "utf-8"),
                           file_name=f"aligned.{fmt}", mime="text/csv" if fmt == "csv" else "application/json",
                           type="primary", on_click="ignore")
        if fmt == "csv":
            st.caption("CSV 下载会转义可能被表格软件当作公式的内容。")
        if shown:
            st.divider()
            idx = st.selectbox("查看一条记录的判断依据", range(len(shown)),
                               format_func=lambda i: f"{shown[i]['mention_id']} · {shown[i]['mention']}",
                               key=f"detail_{view}")
            details(shown[idx], kb)


def batch_page(kb):
    if "batch" not in st.session_state:
        st.html("""
        <div class="intro">
          <div><div class="title">同一个简称，哪一家企业？</div>
          <p>结合名称、地区和代码，为每条记录找到对应的法人。</p></div>
          <div class="fork"><b>三环集团</b><span></span><div><em>潮州</em>潮州三环（集团）股份有限公司</div>
          <span></span><div><em>武汉</em>三环集团有限公司</div></div>
        </div>""")
    steps = ("选择数据", "开始对齐", "查看与下载")
    uploader_key = f"input_{st.session_state.get('generation', 0)}"
    active = 3 if "batch" in st.session_state else 2 if st.session_state.get(uploader_key) else 1
    st.html('<div class="steps">' + "".join(
        f"<div><small>0{i}</small>{'<strong>' if i == active else ''}{name}{'</strong>' if i == active else ''}</div>"
        for i, name in enumerate(steps, 1)) + "</div>")
    try:
        if "batch" not in st.session_state:
            source = input_panel()
            if source:
                label, fmt, data = source
                with st.spinner("正在核对名称与证据…"):
                    rows = align_records(decode_records(data, fmt), kb)
                    render_records(rows, fmt, spreadsheet_safe=True)
                    st.session_state.batch = (label, fmt, rows)
                st.rerun()
        else:
            results(*st.session_state.batch, kb)
    except (OSError, ValueError) as exc:
        st.error(f"暂时无法完成对齐。{exc}")
        st.button("重新选择文件", on_click=reset)


def single_page(kb):
    with st.form("single"):
        name = st.text_input("企业名称或简称", "三环集团")
        context = st.text_area("原文上下文", "公司注册地址位于武汉市。")
        submit = st.form_submit_button("查看判断依据", type="primary")
    if submit:
        if not name.strip():
            st.warning("请先输入企业名称。")
            return
        baseline = resolve_mention(name, context, kb, use_evidence=False)
        decision = resolve_mention(name, context, kb)
        st.write("仅用名称", STATUS[baseline["status"]], "· 结合证据", STATUS[decision["status"]])
        details(dict(decision, mention=name, context=context), kb)


def evaluation_page(kb):
    st.subheader("逐条核验进度 · 课程库")
    with st.expander("用已完成的双人复核表评测"):
        st.caption("仅上传按盲审流程生成的共识 CSV。文件只在当前会话中使用。")
        upload = st.file_uploader("选择共识表", type=["csv"], key="consensus")
    try:
        text = (upload.getvalue() if upload else MENTION_BENCHMARK_PATH.read_bytes()).decode("utf-8-sig")
        report = evaluate_mentions(text, kb)
    except (OSError, ValueError) as exc:
        st.error(f"无法读取复核表。{exc}")
        return
    st.write(f"已核验 {report['verified_count']} 条，待核验 {report['pending_count']} 条。")
    if not report["ready"]:
        st.info("同一法人、同名消歧、待复核和库外企业四类样本，每类至少完成 10 条双人核验后显示正式成绩。")
        st.write("可回到批量对齐体验示例。示例只展示行为，不参与评分。")
        return
    titles = {"count": "样本", "correct_links": "正确链接", "wrong_links": "错链",
              "unsafe_auto_links": "错误自动链接", "precision": "精确率", "coverage": "覆盖率",
              "review_rate": "待复核率", "unmatched_rate": "未匹配率"}
    st.table([{"方案": name, **{label: report[key]["overall"][k] for k, label in titles.items()}}
              for name, key in (("仅用名称", "baseline"), ("结合证据", "evidence"))])
    with st.expander("分场景指标与错误案例"):
        st.json(report)


def pair_evaluation_page():
    from src.evaluator import evaluate

    st.subheader("成对评测 · 51 家完整库")
    st.caption("核对两条名称是否属于同一法人。该评测与六家课程库的逐条链接评测独立。")
    if st.button("查看成对评测结果"):
        try:
            report = evaluate(json.loads(BENCHMARK_PATH.read_bytes()), load_full_kb())
        except (ValueError, OSError) as exc:
            st.error(f"无法生成报告。{exc}")
            return
        st.write(f"原始 {report['sample_count']} 条，去重后 {report['unique_sample_count']} 条，"
                 f"计分 {report['labeled_count']} 条，待核验 {report['pending_count']} 条。")
        if not report["labeled_count"]:
            return
        st.table([{"方案": title, "负例误合并数": report[key]["fp"],
                   "误合并率": report[key]["false_merge_rate"]} for title, key in
                  (("仅用名称", "baseline"), ("结合证据", "improved"))])
        st.write(f"两侧均已确定 {report['resolved_pair_count']} 条，仍需复核 {report['abstained_pair_count']} 条。")
        st.info(" ".join(report["limitations"]))


def main():
    st.set_page_config(page_title="企业名称对齐", layout="wide")
    st.html("<style>" + (Path(__file__).parent / "src/interface.css").read_text(encoding="utf-8") + "</style>")
    try:
        kb = load_course_kb()
    except (ValueError, OSError):
        st.error("无法载入课程参考库，请检查数据文件是否完整。")
        return
    st.html(f'<div class="brand"><span class="badge">企</span><strong>企业名称对齐</strong>'
            f'<code>课程参考库 · {len(kb["entities"])} 家</code></div>')
    page = st.pills("页面", ["批量对齐", "单条分析", "参考库", "评测"], default="批量对齐",
                    required=True, label_visibility="collapsed")
    if page == "批量对齐":
        batch_page(kb)
    else:
        with st.container(key="info", border=True):
            if page == "单条分析":
                single_page(kb)
            elif page == "评测":
                evaluation_page(kb)
                st.divider()
                pair_evaluation_page()
            else:
                st.subheader("课程参考库")
                st.write("可以用这些企业的全称、简称和曾用名试试对齐。")
                st.dataframe([{"法人 ID": e["entity_id"], "标准法人名称": e["standard_name"],
                               "简称与曾用名": "、".join(e["aliases"] + e.get("historical_names", [])),
                               "证券代码": e.get("security_code") or "—",
                               "统一社会信用代码": e.get("unified_social_credit_code") or "—"}
                              for e in kb["entities"]], width="stretch", hide_index=True)
    st.caption(f"当前只匹配课程库中的 {len(kb['entities'])} 家企业　·　版本 {kb['snapshot_version']}　·　离线解析")


if __name__ == "__main__":
    main()
