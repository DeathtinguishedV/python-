"""Windows 桌面入口；离线对齐、评测、查询及公开文本采集。"""
from __future__ import annotations

import csv
import json
import os
import queue
import shutil
import sys
import threading
import traceback
from pathlib import Path


def prepare_home() -> Path:
    """内置数据首次释放到 exe 同级；后续启动保留用户数据。"""
    bundle = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    home = Path(os.environ["FIN_ENTITY_HOME"]) if os.environ.get("FIN_ENTITY_HOME") else (
        Path(sys.executable).resolve().parent / "项目数据" if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent)
    home.mkdir(parents=True, exist_ok=True)
    if home != bundle:
        for directory in ("data", "benchmark"):
            for source in (bundle / directory).rglob("*"):
                destination = home / source.relative_to(bundle)
                if source.is_file() and not destination.exists():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, destination)
    os.environ["FIN_ENTITY_HOME"] = str(home)
    return home


HOME = prepare_home()

from src.aligner_baseline import literal_decision
from src.aligner_improved import align
from src.common import BENCHMARK_PATH, KB_PATH, PROCESSED, RAW, latest_jsonl, read_jsonl, spreadsheet_safe_value, write_json
from src.evaluator import evaluate


def load_kb() -> dict:
    return json.loads(KB_PATH.read_text(encoding="utf-8-sig"))


def load_samples(path: Path = BENCHMARK_PATH) -> list:
    rows = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(rows, list) or not rows:
        raise ValueError("评测文件应为非空 JSON 数组。")
    ids = set()
    for row in rows:
        if not isinstance(row, dict) or not all(k in row for k in ("sample_id", "mention_a", "mention_b", "gold_same")):
            raise ValueError("样本缺少 sample_id、mention_a、mention_b 或 gold_same。")
        if row["sample_id"] in ids:
            raise ValueError(f"重复样本编号：{row['sample_id']}")
        ids.add(row["sample_id"])
        if row["gold_same"] is not None and type(row["gold_same"]) is not bool:
            raise ValueError("gold_same 只接受 true、false、null。")
    return rows


def run_evaluation() -> dict:
    report = evaluate(load_samples(), load_kb())
    write_json(PROCESSED / "evaluation.json", report)
    return report


def self_test() -> dict:
    from src.entity_extractor import extract_mentions
    kb, samples = load_kb(), load_samples()
    company = kb["entities"][0]
    expected = company["entity_id"]
    assert align(company["standard_name"], "", kb)["decision"] == expected
    assert align(company["security_code"], "", kb)["decision"] == expected
    assert align(expected, "", kb)["decision"] == expected
    assert align("", "", kb)["decision"] == "NIL"
    assert align("绝无此企业名称XYZ", "", kb)["decision"] == "NIL"
    assert extract_mentions(company["standard_name"], kb)
    report = run_evaluation()
    assert report["labeled_count"] + report["pending_count"] == report["unique_sample_count"]
    return {"success": True, "frozen": bool(getattr(sys, "frozen", False)),
            "home": str(HOME), "entities": len(kb["entities"]), "samples": len(samples),
            "labeled_count": report["labeled_count"], "pending_count": report["pending_count"],
            "duplicate_count": report["duplicate_count"],
            "baseline": report["baseline"], "improved": report["improved"]}


def start_gui(smoke: bool = False) -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    class Window(tk.Tk):
        def __init__(self):
            super().__init__()
            self.title("金融实体对齐与消歧系统")
            self.geometry("1160x790")
            self.minsize(960, 650)
            self.configure(bg="#edf2f8")
            self.events = queue.Queue()
            self.busy = False
            self.kb = load_kb()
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
            self.status = tk.StringVar(value=f"就绪。数据目录：{HOME}")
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
                    if error:
                        (HOME / "运行错误.log").write_text(error, encoding="utf-8")
                        self.status.set("任务出错，详细信息已保存至运行错误.log")
                        messagebox.showerror("任务出错", error.splitlines()[-1])
                    else:
                        try:
                            callback(result)
                            self.status.set(f"任务完成。结果目录：{PROCESSED}")
                        except Exception:
                            error = traceback.format_exc()
                            (HOME / "运行错误.log").write_text(error, encoding="utf-8")
                            messagebox.showerror("显示出错", error.splitlines()[-1])
            except queue.Empty:
                pass
            self.after(100, self.poll)

        def build_alignment(self):
            tab = self.tabs[0]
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
                a, b = align(left, context, self.kb), align(right, context, self.kb)
                base = literal_decision(left, right)
                resolved = all(x["decision"] not in (None, "NIL") for x in (a, b))
                verdict = ("同一主体" if a["decision"] == b["decision"] else "不同主体") if resolved else "证据不足，待复核"
                lines = [f"增强方案：{verdict}", f"字面基线：{'合并' if base['decision'] else '不合并'}（相似度 {base['score']:.3f}）", ""]
                for name, result in (("实体 A", a), ("实体 B", b)):
                    lines += [f"{name} → {result['decision']}", f"阶段：{result['stage']}  |  分数：{result['confidence']:.3f}"]
                    for candidate in result.get("candidates", [])[:3]:
                        e = candidate["entity"]
                        lines += [f"  {e['standard_name']}  [{e.get('security_code') or '非上市主体'}]",
                                  f"  信用代码：{e.get('entity_id') or '境外主体，不适用'}",
                                  f"  证据：{'；'.join(candidate['evidence'])}",
                                  f"  来源：{e.get('entity_id_source_url', '')}"]
                    lines.append("")
                write_json(PROCESSED / "last_alignment.json", {"mention_a": left, "mention_b": right,
                           "context": context, "baseline": base, "a": a, "b": b, "verdict": verdict})
                return "\n".join(lines)
            self.task("正在对齐", calculate, lambda text: self.output(self.align_output, text))

        def build_evaluation(self):
            tab = self.tabs[1]
            bar = ttk.Frame(tab)
            bar.pack(fill="x", pady=(0, 10))
            ttk.Button(bar, text="运行人工核验评测", command=self.do_evaluate).pack(side="left")
            ttk.Button(bar, text="导入核验 JSON", command=self.import_benchmark).pack(side="left", padx=10)
            ttk.Button(bar, text="导出结果 CSV", command=self.export_report).pack(side="left")
            ttk.Label(tab, text="null 标签不计分；NIL 不合并，同时单独统计覆盖率。").pack(anchor="w", pady=(0, 10))
            self.eval_output = self.textbox(tab, 18)
            report_path = PROCESSED / "evaluation.json"
            if report_path.exists():
                self.show_report(json.loads(report_path.read_text(encoding="utf-8")))

        def do_evaluate(self):
            self.task("正在评测", run_evaluation, self.show_report)

        def show_report(self, report):
            self.report = report
            lines = [
                     f"原始记录：{report.get('sample_count', report['labeled_count'] + report['pending_count'])} 条；去重后：{report.get('unique_sample_count', report['labeled_count'] + report['pending_count'])} 条；重复项：{report.get('duplicate_count', 0)} 条",
                     f"已核验可计分：{report['labeled_count']} 条；待核验：{report['pending_count']} 条",
                     f"同一主体正例：{report.get('positive_count', 0)}；不同主体负例：{report.get('negative_count', 0)}", ""]
            for label, key in (("字面基线", "baseline"), ("知识库增强", "improved")):
                m = report.get(key)
                if not m:
                    continue
                fmt = lambda v: "不适用" if v is None else f"{v:.2%}"
                lines += [label, f"  准确率：{fmt(m['accuracy'])}  |  误合并率：{fmt(m['false_merge_rate'])}",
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
            if not selected:
                return
            try:
                rows = load_samples(Path(selected))
                from datetime import datetime
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                if BENCHMARK_PATH.exists():
                    shutil.copy2(BENCHMARK_PATH, BENCHMARK_PATH.with_name(f"backup_{stamp}.json"))
                write_json(BENCHMARK_PATH, rows)
                self.do_evaluate()
            except Exception as exc:
                messagebox.showerror("导入失败", str(exc))

        def export_report(self):
            report = getattr(self, "report", {})
            path = filedialog.asksaveasfilename(title="导出逐条预测", defaultextension=".csv", initialfile="评测逐条结果.csv")
            if path:
                rows = report.get("predictions", [])
                if not rows:
                    messagebox.showinfo("尚无结果", "请先运行评测。")
                    return
                with open(path, "w", encoding="utf-8-sig", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                    writer.writeheader()
                    writer.writerows(
                        {key: spreadsheet_safe_value(value) for key, value in row.items()}
                        for row in rows
                    )
                self.status.set(f"已导出：{path}")

        def build_kb(self):
            tab = self.tabs[2]
            self.query = tk.StringVar()
            bar = ttk.Frame(tab)
            bar.pack(fill="x", pady=(0, 12))
            ttk.Label(bar, text="名称 / 证券代码 / 信用代码").pack(side="left")
            ttk.Entry(bar, textvariable=self.query, width=48).pack(side="left", padx=12)
            ttk.Button(bar, text="打开数据文件夹", command=lambda: os.startfile(str(HOME))).pack(side="left")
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
                if query in json.dumps(e, ensure_ascii=False).lower():
                    self.tree.insert("", "end", iid=str(i), values=(e["standard_name"],
                                     e.get("security_code") or "—", e.get("entity_id") or "境外注册，不适用", e.get("industry", "")))

        def show_entity(self, _=None):
            selected = self.tree.selection()
            if selected:
                e = self.kb["entities"][int(selected[0])]
                self.output(self.kb_detail, f"{e['standard_name']}\n别名：{'、'.join(e.get('aliases', []))}\n"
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
            rows = read_jsonl(latest) if latest else []
            self.output(self.collect_output, f"已内置原始文本 {len(rows)} 条。\n最新文件：{latest}\n清洗后数据：{PROCESSED}")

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
                from src.entity_extractor import process
                latest = latest_jsonl(RAW / "collection")
                if latest is None:
                    raise ValueError("请先采集或导入 JSONL 文本。")
                results = process(read_jsonl(latest), self.kb)
                output = PROCESSED / "entity_mentions.jsonl"
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in results), encoding="utf-8")
                return f"清洗去重后 {len(results)} 条文本；实体提及 {sum(len(r['mentions']) for r in results)} 处。\n已保存：{output}"
            self.task("正在清洗并抽取", work, lambda text: self.output(self.collect_output, text))

        def import_text(self):
            if self.busy:
                return
            selected = filedialog.askopenfilename(title="选择文本 JSONL", filetypes=[("JSONL", "*.jsonl")])
            if selected:
                try:
                    records = read_jsonl(Path(selected))
                    if not records or not all(isinstance(r, dict) and any(isinstance(r.get(k), str) and r[k].strip() for k in ("content", "clean_text", "title")) for r in records):
                        raise ValueError("每行需有 content、clean_text 或 title 文本字段。")
                    from datetime import datetime
                    destination = RAW / "collection" / f"import_{datetime.now():%Y%m%d_%H%M%S_%f}.jsonl"
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(selected, destination)
                    self.do_extract()
                except Exception as exc:
                    messagebox.showerror("导入失败", str(exc))

    window = Window()
    if smoke:
        import time
        started = time.monotonic()
        checks = {}
        def finish(error=None):
            write_json(HOME / "gui_smoke_test.json", {"success": error is None, "tabs": 4,
                       "knowledge_base_rows": len(window.tree.get_children()),
                       "checks": checks, "error": error})
            window.destroy()

        def check(phase=0):
            try:
                if time.monotonic() - started > 55:
                    raise TimeoutError("界面测试超时。")
                if window.busy:
                    window.after(200, lambda: check(phase))
                    return
                if phase == 0:
                    assert len(window.tabs) == 4
                    assert len(window.tree.get_children()) == len(window.kb["entities"])
                    window.show_report(run_evaluation())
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


if __name__ == "__main__":
    try:
        if "--self-test" in sys.argv:
            write_json(HOME / "exe_self_test.json", self_test())
        elif "--check-crawler" in sys.argv:
            from datetime import datetime, timedelta
            from financial_text_pipeline import cninfo_org_map, fetch_cninfo
            today = datetime.now()
            records = fetch_cninfo("002156", cninfo_org_map().get("002156", ""), "通富微电",
                                   f"{today - timedelta(days=60):%Y-%m-%d}", f"{today:%Y-%m-%d}", 1)
            write_json(HOME / "exe_crawler_check.json",
                       {"success": bool(records) and records[0]["content_status"] == "pdf_text",
                        "record_count": len(records),
                        "statuses": [r["content_status"] for r in records],
                        "urls": [r["url"] for r in records]})
        else:
            start_gui("--smoke-gui" in sys.argv)
    except Exception:
        error = traceback.format_exc()
        (HOME / "启动错误.log").write_text(error, encoding="utf-8")
        if "--self-test" in sys.argv:
            write_json(HOME / "exe_self_test.json", {"success": False, "error": error})
        else:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, f"请查看 {HOME / '启动错误.log'}\n{error.splitlines()[-1]}", "启动失败", 0x10)
        sys.exit(1)
