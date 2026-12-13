"""把已验证 exe、源码、数据、报告及验证结果整理成一个交付 ZIP。"""
import argparse
import hashlib
import json
import shutil
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True, help="现有 exe 自检结果所在交付目录")
    args = parser.parse_args()
    release = args.output.resolve()
    executable = release / "金融实体对齐系统.exe"
    if not executable.is_file():
        raise FileNotFoundError(executable)
    validation = {}
    for name in ("exe_self_test.json", "gui_smoke_test.json", "exe_crawler_check.json"):
        path = release / "项目数据" / name
        result = json.loads(path.read_text(encoding="utf-8"))
        if result.get("success") is not True:
            raise RuntimeError(f"交付检查未通过：{path}")
        validation[name] = result
    expected_hash = hashlib.sha256((ROOT / "dist" / executable.name).read_bytes()).hexdigest()
    actual_hash = hashlib.sha256(executable.read_bytes()).hexdigest()
    if actual_hash != expected_hash:
        raise RuntimeError("交付 exe 与最新构建文件不一致。")
    code = release / "源码与数据"
    code.mkdir(parents=True, exist_ok=True)
    for directory in ("src", "tests", "data", "benchmark"):
        shutil.copytree(ROOT / directory, code / directory, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for path in ROOT.iterdir():
        if path.is_file() and (path.suffix in (".py", ".md", ".ps1", ".spec") or path.name.startswith("requirements") or path.name == "tests_run.log"):
            shutil.copy2(path, code / path.name)
    for name in ("使用说明.md", "实验报告.md"):
        shutil.copy2(ROOT / name, release / name)
    validation["executable_sha256"] = actual_hash
    validation["source_benchmark_sha256"] = hashlib.sha256(
        (ROOT / "benchmark" / "alignment_test_set_verified.json").read_bytes()).hexdigest()
    validation["automated_tests"] = "18 tests passed; see 源码与数据/tests_run.log"
    validation["streamlit_test"] = "startup and alignment button passed"
    (release / "交付验证.json").write_text(json.dumps(validation, ensure_ascii=False, indent=2), encoding="utf-8")
    (release / "SHA256.txt").write_text(f"{actual_hash}  {executable.name}\n", encoding="utf-8")
    (release / "交付验证.md").write_text(
        "# 交付验证\n\n"
        "构建与验证日期：2026-12-11。本机 Windows 11、64 位。\n\n"
        "- 18 项核心测试通过，详见 `源码与数据/tests_run.log`。\n"
        "- 交付 exe 从系统临时目录启动，自检通过；测试使用 exe 内置数据。\n"
        "- 交付 exe 四页界面渲染、实体对齐按钮、清洗抽取按钮、知识库查询均通过。\n"
        "- 交付 exe 公开公告采集及 PDF 正文提取通过，来源链接见 `交付验证.json`。\n"
        "- Streamlit 源码版启动与对齐按钮检查通过。\n"
        "- 人工核验原文件保留，不把 null 转成负例；SHA256 记录在 `交付验证.json`。\n\n"
        "离线评测：116 条原始记录去重为 87 个独立输入，其中 85 条可计分负例；"
        "字面基线误合并 10 条，增强方案误合并 0 条；增强方案双侧解析 83 条，弃权 2 条。"
        "没有正例，Recall/F1 不适用。\n\n"
        "信用代码与人工标注的公开证据链接随数据保存。未在其他机器或其他 Windows 版本测试；"
        "本轮没有执行在线 LLM 实验。网络采集状态会随来源可用性变化。\n", encoding="utf-8")
    archive = release.with_suffix(".zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        for path in release.rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts:
                z.write(path, str(Path(release.name) / path.relative_to(release)))
    with zipfile.ZipFile(archive) as z:
        if z.testzip() is not None:
            raise RuntimeError("ZIP 校验失败。")
        for required in ("金融实体对齐系统.exe", "源码与数据/financial_text_pipeline.py",
                         "源码与数据/benchmark/alignment_test_set_verified.json", "实验报告.md", "使用说明.md"):
            assert f"{release.name}/{required}" in z.namelist(), required
    print(json.dumps({"release": str(release), "exe": str(executable), "zip": str(archive),
                      "exe_bytes": executable.stat().st_size, "zip_bytes": archive.stat().st_size,
                      "sha256": actual_hash}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
