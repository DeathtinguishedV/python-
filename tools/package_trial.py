"""Assemble a classroom kit without bundling user uploads, caches, or review sheets."""
from __future__ import annotations

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "README.md", "app.py", "main.py", "desktop_app.py", "build_windows.py", "build_windows.ps1",
    "requirements.txt", "requirements-build.txt", "financial_text_pipeline.py",
    ".streamlit/config.toml", "金融文本采集与实体特征说明.md",
    "data/reference_kb.json", "data/course_reference_kb.json", "data/identity_registry.json",
    "data/social_credit_code_sources.csv", "data/raw/企业实体对齐名单筛选.xlsx",
    "data/raw/collection/financial_text_20261205_191701.jsonl",
    "benchmark/ANNOTATION_GUIDE.md", "benchmark/REVIEW_WORKFLOW.md",
    "benchmark/mention_eval.csv", "benchmark/alignment_test_set_verified.json",
    "benchmark/alignment_test_set.json", "benchmark/full_out_of_kb_candidates.csv",
    "benchmark/positive_pair_candidates.json", "demo/template.csv", "demo/template.json",
    "demo/agent.jsonl", "demo/mentions.csv", "demo/announcements.json", "demo/generate_announcements.py",
    "tools/review_mentions.py", "tools/smoke_browser.py", "tools/package_trial.py", "src/interface.css",
    "docs/agent.md", "docs/experiments.md", "docs/试用指南.md", "docs/维护与验收.md",
)
START = """企业名称对齐 · 课堂试用

如果演示组已经提供了网址，直接打开网页，点击“立即体验示例”。
试用说明在“试用指南.txt”中。模板和样例位于 demo 文件夹。

在自己的电脑运行网页
1. 解压整个文件夹，在解压目录打开终端。推荐 Python 3.12。
2. 首次运行请安装网页依赖   python -m pip install "streamlit>=1.56,<2"
3. 输入   python -m streamlit run app.py --server.address 127.0.0.1
4. 在浏览器中打开 http://127.0.0.1:8501
按 Ctrl+C 可停止服务。解析过程无需外网。

请使用公开或虚构的数据。试用结束后点击“重新开始”，并把体验反馈交给演示组。
"""
WINDOWS = """
Windows 免安装体验
解压到可写目录，双击“金融实体对齐系统.exe”。程序会在同级创建“项目数据”。
在“实体对齐”页面选用 6 家课程库进行批量对齐，导入 demo 文件夹中的 mentions.csv。
51 家完整库也收录了北方华创，切换后结果会变化。桌面和网页的布局不同。
"""


def build(include_exe: bool) -> Path:
    destination = ROOT / "dist"
    destination.mkdir(exist_ok=True)
    out = destination / ("课堂试用包.zip" if include_exe else "网页试用包.zip")
    files = [ROOT / path for path in FILES]
    files.extend(sorted(ROOT.glob("src/*.py")))
    files.extend(sorted(ROOT.glob("tests/test_*.py")))
    with TemporaryDirectory(dir=destination) as staging:
        temp = Path(staging) / out.name
        with ZipFile(temp, "w", compression=ZIP_DEFLATED) as archive:
            for path in files:
                archive.write(path, path.relative_to(ROOT))
            archive.writestr("先读我.txt", (START + (WINDOWS if include_exe else "")).encode("utf-8-sig"))
            archive.writestr("试用指南.txt", (ROOT / "docs/试用指南.md").read_text(encoding="utf-8").encode("utf-8-sig"))
            if include_exe:
                exe = destination / "金融实体对齐系统.exe"
                archive.write(exe, exe.name)
                archive.writestr("SHA256.txt", f"{sha256(exe.read_bytes()).hexdigest()}  {exe.name}\n")
        temp.replace(out)
    return out


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--with-exe", action="store_true", help="包含 dist 下已构建并自测的 Windows EXE")
    print(build(parser.parse_args().with_exe))
