"""CET-6 vocabulary review tool."""
from __future__ import annotations

import csv
import random
import re
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
VOCAB_PATH = ROOT / "cet6_vocabulary.csv"
MISSED_PATH = ROOT / "cet6_unknown_words.txt"
POS = r"(?:n|v|vt|vi|a|ad|adv|prep|conj|pron|num|int|art|aux|abbr)\."


def extract_words(pdf_path: Path) -> list[dict[str, str]]:
    from pypdf import PdfReader

    text = "\n".join(page.extract_text() or "" for page in PdfReader(pdf_path).pages)
    found = set(re.findall(rf"\b([A-Za-z][A-Za-z'-]{{1,}})\s*{POS}", text, re.I))
    return [{"word": word.lower(), "meaning": ""} for word in sorted(found, key=str.lower)]


def load_words() -> list[dict[str, str]]:
    if not VOCAB_PATH.exists():
        return []
    with VOCAB_PATH.open(encoding="utf-8-sig", newline="") as f:
        return [
            {"word": row.get("word", "").strip(), "meaning": row.get("meaning", "").strip()}
            for row in csv.DictReader(f)
            if row.get("word", "").strip()
        ]


def save_words(words: list[dict[str, str]]) -> None:
    with VOCAB_PATH.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["word", "meaning"])
        writer.writeheader()
        writer.writerows(words)


def merge_online_dictionary(dictionary_path: Path) -> tuple[int, int]:
    meanings: dict[str, str] = {}
    for line in dictionary_path.read_text(encoding="utf-8-sig").splitlines():
        parts = line.split("\t", 1)
        if len(parts) == 2 and parts[0].strip() and parts[1].strip():
            meanings[parts[0].strip().casefold()] = parts[1].strip()
    aliases = {
        "iinfinitely": "infinitely",
        "ile": "tile",
        "mishief": "mischief",
        "ndefinite": "indefinite",
        "outeintegral": "integral",
        "rmost": "outermost",
        "twatt": "watt",
    }
    extra_meanings = {
        "antarctic": "adj. 南极的 n. 南极区",
        "by-product": "n. 副产品；意外结果，副作用",
        "first-rate": "adj. 第一流的；优秀的",
        "second-hand": "adj. 旧的；二手的；间接得来的",
        "sitting-room": "n. 客厅；起居室",
    }
    merged: dict[str, dict[str, str]] = {}
    for item in load_words():
        word = aliases.get(item["word"].casefold(), item["word"].casefold())
        meaning = meanings.get(word) or extra_meanings.get(word) or item["meaning"]
        merged[word] = {"word": word, "meaning": meaning}
    words = sorted(merged.values(), key=lambda item: item["word"])
    save_words(words)
    return sum(bool(item["meaning"]) for item in words), len(words)


class VocabApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.words = load_words()
        self.missed: dict[str, str] = {}
        self.queue: list[dict[str, str]] = []
        self.current: dict[str, str] | None = None
        self.known: bool | None = None
        root.title("CET-6 词汇复习")
        root.geometry("650x440")
        root.minsize(520, 360)

        bar = ttk.Frame(root, padding=12)
        bar.pack(fill="x")
        ttk.Button(bar, text="从 PDF 导入词头", command=self.import_pdf).pack(side="left")
        ttk.Button(bar, text="开始 / 重新开始", command=self.start).pack(side="left", padx=8)
        ttk.Button(bar, text="导出不会的词", command=self.export).pack(side="left")
        self.count = ttk.Label(bar, text="")
        self.count.pack(side="right")

        body = ttk.Frame(root, padding=(24, 28))
        body.pack(fill="both", expand=True)
        self.word_label = ttk.Label(body, text="先导入 PDF 词头，或打开词库 CSV 添加词汇。", font=("Segoe UI", 25))
        self.word_label.pack(pady=(20, 24))
        self.meaning_label = ttk.Label(body, text="", font=("Microsoft YaHei UI", 15), wraplength=560)
        self.meaning_label.pack(pady=10)
        self.status = ttk.Label(body, text="词库会保存在程序同目录的 cet6_vocabulary.csv")
        self.status.pack(pady=8)

        actions = ttk.Frame(body)
        actions.pack(pady=15)
        self.yes_btn = ttk.Button(actions, text="认识", command=lambda: self.answer(True), state="disabled")
        self.yes_btn.pack(side="left", padx=8)
        self.no_btn = ttk.Button(actions, text="不认识", command=lambda: self.answer(False), state="disabled")
        self.no_btn.pack(side="left", padx=8)
        self.confirm_btn = ttk.Button(actions, text="确认释义 / 下一词", command=self.next_word, state="disabled")
        self.confirm_btn.pack(side="left", padx=8)
        self.correction_btn = ttk.Button(actions, text="其实不会 / 下一词", command=self.mark_missed, state="disabled")
        self.correction_btn.pack(side="left", padx=8)
        self.refresh_count()
        if self.words:
            self.start()

    def refresh_count(self) -> None:
        self.count.config(text=f"词库 {len(self.words)}  |  本轮不会 {len(self.missed)}")

    def import_pdf(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("PDF 文件", "*.pdf")])
        if not path:
            return
        try:
            extracted = extract_words(Path(path))
        except Exception as exc:
            messagebox.showerror("导入失败", str(exc))
            return
        existing = {x["word"].lower(): x for x in self.words}
        for item in extracted:
            existing.setdefault(item["word"].lower(), item)
        self.words = sorted(existing.values(), key=lambda x: x["word"].lower())
        save_words(self.words)
        self.start()
        missing = sum(not item["meaning"] for item in self.words)
        messagebox.showinfo("导入完成", f"提取到 {len(extracted)} 个英文词头，保留已有释义。\n尚有 {missing} 条释义待补充。\n选择认识或不认识后会自动显示释义。")

    def start(self) -> None:
        if not self.words:
            messagebox.showinfo("词库为空", "请先导入 PDF 或编辑 cet6_vocabulary.csv。")
            return
        self.queue = self.words.copy()
        random.shuffle(self.queue)
        self.missed = {}
        self.next_word()

    def answer(self, known: bool) -> None:
        if not self.current or self.known is not None:
            return
        self.known = known
        if not known:
            self.missed[self.current["word"]] = self.current["meaning"]
        self.yes_btn.config(state="disabled")
        self.no_btn.config(state="disabled")
        self.reveal()
        self.refresh_count()

    def reveal(self) -> None:
        if not self.current:
            return
        self.meaning_label.config(text=self.current["meaning"] or "（词库尚未填写该词释义）")
        self.confirm_btn.config(state="normal")
        self.correction_btn.config(state="normal")
        self.status.config(text="请核对释义；若刚才记错了，点击“其实不会 / 下一词”。")

    def mark_missed(self) -> None:
        if not self.current or self.known is None:
            return
        self.missed[self.current["word"]] = self.current["meaning"]
        self.next_word()

    def next_word(self) -> None:
        if self.confirm_btn["state"] == "normal":
            self.confirm_btn.config(state="disabled")
        self.correction_btn.config(state="disabled")
        if not self.queue:
            self.current = None
            self.word_label.config(text="本轮完成")
            self.meaning_label.config(text=f"本轮记录不会的词：{len(self.missed)} 个")
            self.status.config(text="点击“导出不会的词”保存记录，或重新开始复习。")
            for button in (self.yes_btn, self.no_btn, self.confirm_btn, self.correction_btn):
                button.config(state="disabled")
            self.refresh_count()
            return
        self.current = self.queue.pop()
        self.known = None
        self.word_label.config(text=self.current["word"])
        self.meaning_label.config(text="")
        self.status.config(text=f"剩余 {len(self.queue) + 1} 词")
        self.yes_btn.config(state="normal")
        self.no_btn.config(state="normal")
        self.refresh_count()

    def export(self) -> None:
        if not self.missed:
            messagebox.showinfo("没有记录", "本轮还没有记录不会的词。")
            return
        groups: dict[str, list[tuple[str, str]]] = {}
        for word, meaning in self.missed.items():
            groups.setdefault(word[0].upper(), []).append((word, meaning))
        lines = ["CET-6 不会的词记录", ""]
        for letter in sorted(groups):
            lines.extend([f"[{letter}]", *[
                f"{word}\t{meaning}" if meaning else word
                for word, meaning in sorted(groups[letter])
            ], ""])
        MISSED_PATH.write_text("\n".join(lines), encoding="utf-8-sig")
        messagebox.showinfo("已导出", f"记录已保存：\n{MISSED_PATH}")


if __name__ == "__main__":
    app_root = tk.Tk()
    VocabApp(app_root)
    app_root.mainloop()
