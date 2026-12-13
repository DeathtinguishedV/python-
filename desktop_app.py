"""Windows 桌面端。仅启动程序时初始化独立数据目录，导入模块不会写入文件。"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from datetime import datetime, timedelta
import io
import json
import os
from pathlib import Path
import queue
import shutil
import sys
import threading
import traceback


# Keep the build and the first-run installer on one allowlist.
BUNDLED_FILES = (
    'data/reference_kb.json',
    'data/course_reference_kb.json',
    'data/identity_registry.json',
    'data/social_credit_code_sources.csv',
    'data/raw/企业实体对齐名单筛选.xlsx',
    'data/raw/collection/financial_text_20261205_191701.jsonl',
    'benchmark/alignment_test_set_verified.json',
)


def default_home() -> Path:
    if path := os.environ.get('FIN_ENTITY_HOME'):
        return Path(path).expanduser().resolve()
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent / '项目数据'
    return Path.home() / '金融实体对齐' / '项目数据'


def backup(path: Path, home: Path) -> None:
    destination = home / 'backups' / f'{datetime.now():%Y%m%d_%H%M%S_%f}' / path.relative_to(home)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, destination)


def save_json(path: Path, obj: dict | list) -> None:
    from src.mention_batch import write_atomic_text

    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic_text(path, json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + '\n')


def update_sources(home: Path, bundle: Path) -> None:
    """Only correct a previously misassigned credit code, preserving other user rows."""
    from src.mention_batch import write_atomic_text

    path = home / 'data/social_credit_code_sources.csv'
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
    registry = json.loads((home / 'data/identity_registry.json').read_text(encoding='utf-8'))
    retired = {e['security_code']: e['obsolete_credit_code'] for e in registry['entities'].values()
               if e.get('obsolete_credit_code')}
    corrections = [row for row in rows if row.get('security_code') in retired
                   and row.get('social_credit_code') == retired[row['security_code']]]
    if not corrections:
        return
    with (bundle / 'data/social_credit_code_sources.csv').open(encoding='utf-8-sig', newline='') as stream:
        current = {row['security_code']: row for row in csv.DictReader(stream)}
    for row in corrections:
        replacement = current[row['security_code']]
        row.update({key: replacement[key] for key in row.keys() & replacement.keys()})
    output = io.StringIO(newline='')
    writer = csv.DictWriter(output, fieldnames=reader.fieldnames)
    writer.writeheader()
    writer.writerows(rows)
    backup(path, home)
    write_atomic_text(path, output.getvalue(), encoding='utf-8-sig')


def prepare_home() -> Path:
    """Initialize before importing src.common, whose paths depend on FIN_ENTITY_HOME."""
    bundle = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
    home = default_home()
    if home == bundle:
        raise ValueError('桌面端需要独立的项目数据目录，请修改 FIN_ENTITY_HOME。')
    os.environ['FIN_ENTITY_HOME'] = str(home)
    path = home / 'data/reference_kb.json'
    existing = path.exists()
    for relative in BUNDLED_FILES:
        destination = home / relative
        if not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(bundle / relative, destination)

    from src.knowledge import load_full_kb

    snapshot = load_full_kb(path)
    if snapshot != json.loads(path.read_text(encoding='utf-8-sig')):
        if existing:
            backup(path, home)
        save_json(path, snapshot)
    update_sources(home, bundle)
    return home


def compare_mentions(left: str, right: str, context: str, kb: dict) -> dict:
    from src.aligner_baseline import literal_decision
    from src.resolver import resolve_pair

    pair = resolve_pair(left, right, context, kb)
    labels = {"SAME": "同一主体", "DIFFERENT": "不同主体", "NEEDS_REVIEW": "证据不足，待复核"}
    return {**pair, "mention_a": left, "mention_b": right, "context": context,
            "baseline": literal_decision(left, right), "verdict": labels[pair["verdict"]]}


def batch_file(source: Path, destination: Path, kb: dict) -> str:
    from src.mention_batch import align_records, read_records, render_records, write_atomic_text
    from src.presentation import STATUS
    from src.common import check_export_path

    check_export_path(destination, source)
    with source.open(encoding='utf-8-sig', newline='') as stream:
        rows = align_records(read_records(stream.read(), source.suffix), kb)
    fmt = destination.suffix.lower()
    text = render_records(rows, fmt, spreadsheet_safe=True)
    write_atomic_text(destination, text, encoding='utf-8-sig' if fmt == '.csv' else 'utf-8')
    counts = Counter(row['status'] for row in rows)
    summary = '    '.join(f'{label} {counts[key]}' for key, label in STATUS.items())
    return (f"共 {len(rows)} 条记录    {summary}\n"
            f"参考库：{len(kb['entities'])} 家企业（{kb['snapshot_version']}）\n"
            f"已保存：{destination}")


def comparison_text(report: dict, kb: dict) -> str:
    from src.presentation import STATUS, reason

    base = report['baseline']
    lines = [f"增强方案：{report['verdict']}",
             f"字面基线：{'合并' if base['decision'] else '不合并'}（相似度 {base['score']:.3f}）"]
    entities = {e['entity_id']: e for e in kb['entities']}
    for side in ('a', 'b'):
        result = report[side]
        lines.extend(['', f"实体 {side.upper()}   {STATUS[result['status']]}   {result['canonical_name']}",
                      reason(result)])
        for candidate in result['candidates'][:3]:
            e = entities[candidate['entity_id']]
            lines.extend([f"  {e['standard_name']}   {e['entity_id']}   {e.get('security_code') or '无证券代码'}",
                          f"  信用代码：{e.get('unified_social_credit_code') or '未提供或不适用'}"])
            lines.extend(f"  来源：{s['url']}" for s in e['sources'] if s.get('url'))
    return '\n'.join(lines)


def evaluate_file(kb: dict, path: Path | None = None, *, save: bool = True) -> dict:
    from src.common import BENCHMARK_PATH, PROCESSED
    from src.evaluator import evaluate

    # Earlier EXEs saved imported labels in this file. Never replace the bundled verified set.
    custom = BENCHMARK_PATH.with_name('alignment_test_set.json')
    source = path or (custom if custom.exists() else BENCHMARK_PATH)
    rows = json.loads(source.read_text(encoding='utf-8-sig'))
    if not isinstance(rows, list) or not rows:
        raise ValueError('评测文件应为非空 JSON 数组。')
    report = evaluate(rows, kb)
    if save:
        if path is not None:
            if custom.exists():
                backup(custom, custom.parents[1])
            save_json(custom, rows)
        save_json(PROCESSED / 'evaluation.json', report)
    return report


def self_test(home: Path) -> dict:
    from src.entity_extractor import extract_mentions
    from src.knowledge import load_full_kb

    kb = load_full_kb()
    pair = compare_mentions('通富微电', '002156.SZ', '', kb)
    if pair['verdict'] != '同一主体' or pair['a']['entity_id'] != 'org-0001':
        raise ValueError('对齐自检未通过，请检查参考库。')
    if not extract_mentions('通富微电子股份有限公司', kb):
        raise ValueError('提及抽取自检未通过。')
    report = evaluate_file(kb, save=False)
    if report['labeled_count'] + report['pending_count'] != report['unique_sample_count']:
        raise ValueError('评测样本数校验失败。')
    return {'success': True, 'frozen': bool(getattr(sys, 'frozen', False)), 'home': str(home),
            'entities': len(kb['entities']), 'samples': report['sample_count'],
            'snapshot_version': kb['snapshot_version'],
            **{k: report[k] for k in ('labeled_count', 'pending_count', 'duplicate_count', 'baseline', 'improved')}}


def start_gui(home: Path, smoke: bool = False) -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    from src.common import PROCESSED, RAW, check_export_path, latest_jsonl
    from src.entity_extractor import process, read_documents
    from src.knowledge import load_full_kb
    from src.mention_batch import render_records, write_atomic_text

    class Window(tk.Tk):
        def __init__(self):
            super().__init__()
            self.title("金融实体对齐与消歧系统")
            self.geometry("1160x790")
            self.minsize(960, 650)
            self.configure(bg="#edf2f8")
            self.events = queue.Queue()
            self.busy = False
            self.worker_error = None
            self.kb = load_full_kb()
            style = ttk.Style(self)
            style.theme_use("clam")
            style.configure(".", font=("Microsoft YaHei UI", 10))
            style.configure("TFrame", background="#edf2f8")
            style.configure("TLabel", background="#edf2f8")
            style.configure("Title.TLabel", font=("Microsoft YaHei UI", 21, "bold"), foreground="#16335b")
            style.configure("TButton", padding=(14, 8))
            style.configure("Treeview", rowheight=29)
            style.configure("TNotebook.Tab", padding=(18, 10))
            header = ttk.Frame(self, padding=(24, 18))
            header.pack(fill="x")
            ttk.Label(header, text="金融实体对齐与消歧", style="Title.TLabel").pack(anchor="w")
            count = len(self.kb["entities"])
            ttk.Label(header, text=f"{count} 家参考企业  ·  规则与上下文证据  ·  离线可用",
                      foreground="#516780").pack(anchor="w", pady=(7, 0))
            self.notebook = ttk.Notebook(self)
            self.notebook.pack(fill="both", expand=True, padx=20)
            self.tabs = []
            for title in ("实体对齐", "人工核验评测", "企业知识库", "采集与清洗"):
                tab = ttk.Frame(self.notebook, padding=16)
                self.notebook.add(tab, text=title)
                self.tabs.append(tab)
            self.status = tk.StringVar(value=f"就绪。数据目录：{home}")
            ttk.Label(self, textvariable=self.status, padding=(22, 12), foreground="#516780").pack(fill="x")
            self.build_alignment()
            self.build_evaluation()
            self.build_kb()
            self.build_collection()
            self.after(100, self.poll)

        def textbox(self, parent, height=10):
            box = tk.Text(parent, wrap="word", height=height, font=("Microsoft YaHei UI", 10),
                          padx=12, pady=10, relief="flat", bg="white", fg="#183451")
            scroll = ttk.Scrollbar(parent, command=box.yview)
            box.configure(yscrollcommand=scroll.set)
            scroll.pack(side="right", fill="y")
            box.pack(fill="both", expand=True)
            return box

        def output(self, box, text):
            box.configure(state="normal")
            box.delete("1.0", "end")
            box.insert("1.0", text)
            box.configure(state="disabled")

        def task(self, title, function, callback):
            if self.busy:
                messagebox.showinfo("任务进行中", "当前任务结束后即可继续。")
                return
            self.busy = True
            self.status.set(title + "…")

            def worker():
                try:
                    self.events.put((callback, function(), None))
                except Exception:
                    self.events.put((callback, None, traceback.format_exc()))
            threading.Thread(target=worker, daemon=True).start()

        def poll(self):
            try:
                while True:
                    callback, result, error = self.events.get_nowait()
                    self.busy = False
                    if error and smoke:
                        self.worker_error = error
                        continue
                    if error:
                        (home / "运行错误.log").write_text(error, encoding="utf-8")
                        self.status.set("任务出错，详细信息已保存至运行错误.log")
                        messagebox.showerror("任务出错", error.splitlines()[-1])
                    else:
                        try:
                            callback(result)
                            self.status.set(f"任务完成。数据目录：{home}")
                        except Exception:
                            error = traceback.format_exc()
                            (home / "运行错误.log").write_text(error, encoding="utf-8")
                            if smoke:
                                self.worker_error = error
                            else:
                                messagebox.showerror("显示出错", error.splitlines()[-1])
            except queue.Empty:
                pass
            self.after(100, self.poll)

        def build_alignment(self):
            tab = self.tabs[0]
            batch = ttk.Frame(tab)
            batch.pack(fill="x", pady=(0, 14))
            ttk.Button(batch, text="批量对齐 CSV / JSON", command=self.do_batch).pack(side="left")
            ttk.Label(batch, text="批量参考库").pack(side="left", padx=(16, 8))
            self.batch_kb = ttk.Combobox(
                batch, state="readonly", width=18,
                values=(f"完整库 · {len(self.kb['entities'])} 家", "课程库 · 6 家"),
            )
            self.batch_kb.current(0)
            self.batch_kb.pack(side="left")
            ttk.Label(batch, text="以下单次比较使用完整库。").pack(side="right")
            fields = ttk.Frame(tab)
            fields.pack(fill="x")
            self.left, self.right = tk.StringVar(value="通富微电"), tk.StringVar(value="002156.SZ")
            for column, (label, variable) in enumerate((("实体 A", self.left), ("实体 B", self.right))):
                panel = ttk.Frame(fields)
                panel.grid(row=0, column=column, sticky="ew", padx=(0, 12))
                ttk.Label(panel, text=label).pack(anchor="w")
                ttk.Entry(panel, textvariable=variable).pack(fill="x", pady=6)
                fields.columnconfigure(column, weight=1)
            ttk.Label(tab, text="原文上下文（可为空）").pack(anchor="w", pady=(12, 4))
            self.context = tk.Text(tab, height=4, wrap="word", font=("Microsoft YaHei UI", 10))
            self.context.insert("1.0", "通富微电子股份有限公司从事半导体封装测试，证券代码002156。")
            self.context.pack(fill="x")
            actions = ttk.Frame(tab)
            actions.pack(fill="x", pady=12)
            ttk.Button(actions, text="开始对齐", command=self.do_align).pack(side="left")
            ttk.Button(actions, text="同一主体示例", command=lambda: self.example(True)).pack(side="left", padx=10)
            ttk.Button(actions, text="近名异企示例", command=lambda: self.example(False)).pack(side="left")
            self.align_output = self.textbox(tab)
            self.output(self.align_output, "输入两个名称、证券代码或统一社会信用代码，查看字面基线与知识库增强结果。")

        def do_batch(self):
            if self.busy:
                return
            selected = filedialog.askopenfilename(title="选择企业提及文件", filetypes=[("CSV / JSON", "*.csv *.json")])
            if not selected:
                return
            source = Path(selected)
            target = filedialog.asksaveasfilename(
                title="保存对齐结果", defaultextension=source.suffix,
                initialfile=f"{source.stem}_已对齐{source.suffix}",
            )
            if not target:
                return
            course = self.batch_kb.current() == 1

            def run_batch():
                from src.common import load_course_kb
                return batch_file(source, Path(target), load_course_kb() if course else self.kb)

            self.task("正在批量对齐", run_batch, lambda text: self.output(self.align_output, text))

        def example(self, same):
            self.left.set("通富微电" if same else "长江证券")
            self.right.set("002156.SZ" if same else "长城证券股份有限公司")
            self.context.delete("1.0", "end")
            self.context.insert("1.0", "通富微电：002156。" if same else "分别核对两家券商的发行人名称及代码。")

        def do_align(self):
            left, right = self.left.get().strip(), self.right.get().strip()
            if not left or not right:
                messagebox.showinfo("填写名称", "请填写实体 A 和实体 B。")
                return
            context = self.context.get("1.0", "end").strip()

            def calculate():
                report = compare_mentions(left, right, context, self.kb)
                if not smoke:
                    save_json(PROCESSED / 'last_alignment.json', report)
                return comparison_text(report, self.kb)
            self.task("正在对齐", calculate, lambda text: self.output(self.align_output, text))

        def build_evaluation(self):
            tab = self.tabs[1]
            bar = ttk.Frame(tab)
            bar.pack(fill="x", pady=(0, 10))
            ttk.Button(bar, text="运行人工核验评测", command=self.do_evaluate).pack(side="left")
            ttk.Button(bar, text="导入核验 JSON", command=self.import_benchmark).pack(side="left", padx=10)
            ttk.Button(bar, text="导出结果 CSV", command=self.export_report).pack(side="left")
            ttk.Label(tab, text="空标签不计分。证据不足时保留待复核，单独统计覆盖率。").pack(anchor="w", pady=(0, 10))
            self.eval_output = self.textbox(tab, 18)
            self.output(self.eval_output, "运行评测以查看当前数据的结果。可导入已核验的成对 JSON 文件。")

        def do_evaluate(self, source=None):
            self.task("正在评测", lambda: evaluate_file(self.kb, source), self.show_report)

        def show_report(self, report):
            self.report = report
            lines = [
                f"原始记录 {report['sample_count']} 条，去重后 {report['unique_sample_count']} 条，"
                f"重复项 {report['duplicate_count']} 条",
                f"已核验可计分 {report['labeled_count']} 条，待核验 {report['pending_count']} 条",
                f"同一主体正例 {report.get('positive_count', 0)} 条，不同主体负例 {report.get('negative_count', 0)} 条",
                "",
            ]

            def fmt(value):
                return "不适用" if value is None else f"{value:.2%}"

            accuracy_label = "准确率" if report.get('positive_count') else "负例不合并率"
            for label, key in (("字面基线", "baseline"), ("知识库增强", "improved")):
                m = report.get(key)
                if not m:
                    continue
                lines += [label, f"  {accuracy_label}：{fmt(m['accuracy'])}  |  误合并率：{fmt(m['false_merge_rate'])}",
                          f"  Precision：{fmt(m['precision'])}  Recall：{fmt(m['recall'])}  F1：{fmt(m['f1'])}",
                          f"  TP={m['tp']}  FP={m['fp']}  TN={m['tn']}  FN={m['fn']}", ""]
            lines += [f"增强方案：双侧均解析 {report.get('resolved_pair_count', 0)} 条；弃权 {report.get('abstained_pair_count', 0)} 条",
                      *report.get("limitations", []), "", "待核验记录："]
            for row in report.get("pending_samples", []):
                lines.append(f"  {row['sample_id']}  {row['mention_a']} ↔ {row['mention_b']}")
            lines += ["", "错误案例（任一方法出错）："]
            for row in report.get("bad_cases", []):
                lines.append(f"  {row['sample_id']}  {row['mention_a']} ↔ {row['mention_b']} | 基线={row['baseline']} 增强={row['improved']}")
            self.output(self.eval_output, "\n".join(lines))

        def import_benchmark(self):
            if self.busy:
                return
            selected = filedialog.askopenfilename(title="选择人工核验文件", filetypes=[("JSON", "*.json")])
            if selected:
                self.do_evaluate(Path(selected))

        def export_report(self):
            if self.busy:
                return
            rows = getattr(self, "report", {}).get("predictions", [])
            if not rows:
                messagebox.showinfo("尚无结果", "请先运行评测，检查是否有可计分记录。")
                return
            path = filedialog.asksaveasfilename(title="导出逐条预测", defaultextension=".csv", initialfile="评测逐条结果.csv")
            if path:
                try:
                    check_export_path(Path(path))
                    text = render_records(rows, 'csv', spreadsheet_safe=True)
                    write_atomic_text(Path(path), text, encoding='utf-8-sig')
                    self.status.set(f"已导出：{path}")
                except (OSError, ValueError) as exc:
                    messagebox.showerror("导出失败", str(exc))

        def build_kb(self):
            tab = self.tabs[2]
            self.query = tk.StringVar()
            bar = ttk.Frame(tab)
            bar.pack(fill="x", pady=(0, 12))
            ttk.Label(bar, text="名称 / 证券代码 / 信用代码").pack(side="left")
            ttk.Entry(bar, textvariable=self.query, width=48).pack(side="left", padx=12)
            if hasattr(os, "startfile"):
                ttk.Button(bar, text="打开数据文件夹", command=lambda: os.startfile(str(home))).pack(side="left")
            columns = ("name", "ticker", "credit", "industry")
            self.tree = ttk.Treeview(tab, columns=columns, show="headings", height=12)
            for key, label, width in zip(columns, ("标准名称", "证券代码", "统一社会信用代码", "行业"), (320, 110, 220, 180)):
                self.tree.heading(key, text=label)
                self.tree.column(key, width=width, minwidth=80)
            scroll = ttk.Scrollbar(tab, command=self.tree.yview)
            self.tree.configure(yscrollcommand=scroll.set)
            scroll.pack(side="right", fill="y")
            self.tree.pack(fill="both", expand=True)
            self.kb_detail = self.textbox(tab, 5)
            self.tree.bind("<<TreeviewSelect>>", self.show_entity)
            self.query.trace_add("write", lambda *_: self.search())
            self.search()

        def search(self):
            self.tree.delete(*self.tree.get_children())
            query = self.query.get().strip().lower()
            for i, e in enumerate(self.kb["entities"]):
                terms = [e["standard_name"], e["entity_id"], e.get("security_code"),
                         e.get("unified_social_credit_code"), *e["aliases"], *e["historical_names"]]
                if any(query in value.lower() for value in terms if value):
                    self.tree.insert("", "end", iid=str(i), values=(e["standard_name"],
                                     e.get("security_code") or "—", e.get("unified_social_credit_code") or "未提供或不适用", e.get("industry", "")))

        def show_entity(self, _=None):
            selected = self.tree.selection()
            if selected:
                e = self.kb["entities"][int(selected[0])]
                self.output(self.kb_detail, f"{e['standard_name']}   {e['entity_id']}\n别名：{'、'.join(e.get('aliases', []))}\n"
                            f"来源：{e.get('entity_id_source_url', '')}\n"
                            f"核验日期：{e.get('entity_id_verified_at', '')}  {e.get('entity_id_note', '')}")

        def build_collection(self):
            tab = self.tabs[3]
            ttk.Label(tab, text="公开公告 / 新闻采集 → 去噪与去重 → 实体和上下文特征", font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w")
            ttk.Label(tab, text="联网采集可能受来源网站响应影响。现有数据可直接离线重新清洗和抽取。").pack(anchor="w", pady=10)
            bar = ttk.Frame(tab)
            bar.pack(fill="x", pady=10)
            self.days, self.limit = tk.StringVar(value="30"), tk.StringVar(value="3")
            ttk.Label(bar, text="回溯天数").pack(side="left")
            ttk.Entry(bar, textvariable=self.days, width=6).pack(side="left", padx=8)
            ttk.Label(bar, text="每企业公告数").pack(side="left")
            ttk.Entry(bar, textvariable=self.limit, width=6).pack(side="left", padx=8)
            ttk.Button(bar, text="联网采集", command=self.do_collect).pack(side="left", padx=8)
            ttk.Button(bar, text="清洗与实体抽取", command=self.do_extract).pack(side="left")
            ttk.Button(bar, text="导入文本 JSONL", command=self.import_text).pack(side="left", padx=8)
            self.collect_output = self.textbox(tab)
            latest = latest_jsonl(RAW / "collection")
            self.output(self.collect_output, f"最新文件：{latest}\n清洗后数据：{PROCESSED}")

        def do_collect(self):
            try:
                days, limit = int(self.days.get()), int(self.limit.get())
                if not (1 <= days <= 3650 and 1 <= limit <= 100):
                    raise ValueError()
            except ValueError:
                messagebox.showinfo("检查参数", "回溯天数应为 1–3650；公告数应为 1–100。")
                return

            def collect_work():
                from src.data_collector import collect
                workbook = next(RAW.glob("*.xlsx"), None)
                if workbook is None:
                    raise ValueError("数据目录中缺少输入名单工作簿。")
                return collect(workbook, days, limit)
            self.task("正在联网采集（全部企业可能需要数分钟）", collect_work,
                      lambda path: self.output(self.collect_output, f"采集完成：{path}\n点击“清洗与实体抽取”更新处理数据。"))

        def do_extract(self):
            def work():
                latest = latest_jsonl(RAW / "collection")
                if latest is None:
                    raise ValueError("请先采集或导入 JSONL 文本。")
                results = process(read_documents(latest), self.kb)
                if not results:
                    raise ValueError("没有可用的文本，已有结果未修改。")
                output = PROCESSED / "entity_mentions.jsonl"
                if not smoke:
                    output.parent.mkdir(parents=True, exist_ok=True)
                    write_atomic_text(output, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in results))
                return f"清洗去重后 {len(results)} 条文本；实体提及 {sum(len(r['mentions']) for r in results)} 处。\n已保存：{output}"
            self.task("正在清洗并抽取", work, lambda text: self.output(self.collect_output, text))

        def import_text(self):
            if self.busy:
                return
            selected = filedialog.askopenfilename(title="选择文本 JSONL", filetypes=[("JSONL", "*.jsonl")])
            if selected:
                try:
                    records = read_documents(Path(selected))
                    if not records or not all(
                        any(isinstance(r.get(k), str) and r[k].strip() for k in ("content", "clean_text", "title"))
                        for r in records
                    ):
                        raise ValueError("每行需有 content、clean_text 或 title 文本字段。")
                    destination = RAW / "collection" / f"import_{datetime.now():%Y%m%d_%H%M%S_%f}.jsonl"
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    write_atomic_text(destination, Path(selected).read_text(encoding="utf-8-sig"))
                    self.do_extract()
                except Exception as exc:
                    messagebox.showerror("导入失败", str(exc))

    window = Window()
    if smoke:
        import time
        started = time.monotonic()
        checks = {}
        window.smoke_error = "界面检查未完成。"

        def finish(error=None):
            window.smoke_error = error
            save_json(home / "gui_smoke_test.json", {"success": error is None, "tabs": 4,
                       "knowledge_base_rows": len(window.tree.get_children()),
                       "checks": checks, "error": error})
            window.destroy()

        def check(phase=0):
            try:
                if time.monotonic() - started > 55:
                    raise TimeoutError("界面测试超时。")
                if window.worker_error:
                    finish(window.worker_error)
                    return
                if window.busy:
                    window.after(200, lambda: check(phase))
                    return
                if phase == 0:
                    assert len(window.tabs) == 4
                    assert len(window.tree.get_children()) == len(window.kb["entities"])
                    window.show_report(evaluate_file(window.kb, save=False))
                    window.tree.selection_set("0")
                    window.show_entity()
                    checks["render_and_evaluate"] = True
                    window.do_align()
                    window.after(200, lambda: check(1))
                elif phase == 1:
                    text = window.align_output.get("1.0", "end")
                    assert "增强方案：同一主体" in text, text
                    checks["alignment_button"] = True
                    window.do_extract()
                    window.after(200, lambda: check(2))
                else:
                    text = window.collect_output.get("1.0", "end")
                    assert "清洗去重后" in text, text
                    checks["extraction_button"] = True
                    window.query.set("002156")
                    assert len(window.tree.get_children()) == 1
                    window.query.set("")
                    checks["knowledge_base_search"] = True
                    finish()
            except Exception:
                finish(traceback.format_exc())
        window.after(700, check)
    window.mainloop()
    if smoke and window.smoke_error:
        raise RuntimeError(window.smoke_error)


def main() -> int:
    parser = argparse.ArgumentParser(description='中文金融实体对齐桌面版')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--self-test', action='store_true', help='执行离线自检')
    mode.add_argument('--smoke-gui', action='store_true', help='检查四个桌面页面及交互')
    mode.add_argument('--check-crawler', action='store_true', help='联网检查一份公告')
    args = parser.parse_args()
    home = default_home()
    try:
        prepare_home()
        if args.self_test:
            save_json(home / 'exe_self_test.json', self_test(home))
        elif args.check_crawler:
            from financial_text_pipeline import cninfo_org_map, fetch_cninfo

            today = datetime.now()
            records = fetch_cninfo('002156', cninfo_org_map().get('002156', ''), '通富微电',
                                   f'{today - timedelta(days=60):%Y-%m-%d}', f'{today:%Y-%m-%d}', 1)
            success = bool(records) and records[0]['content_status'] == 'pdf_text'
            save_json(home / 'exe_crawler_check.json', {
                'success': success, 'record_count': len(records),
                'statuses': [r['content_status'] for r in records], 'urls': [r['url'] for r in records],
            })
            return 0 if success else 1
        else:
            start_gui(home, args.smoke_gui)
    except Exception as exc:
        error = traceback.format_exc()
        if home.is_dir():
            (home / '启动错误.log').write_text(error, encoding='utf-8')
            if args.self_test:
                save_json(home / 'exe_self_test.json', {'success': False, 'error': str(exc)})
        if sys.stderr is not None:
            print(error, file=sys.stderr)
        elif sys.platform == 'win32' and not any(vars(args).values()):
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, f'请检查数据目录 {home}\n{exc}', '启动失败', 0x10)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
