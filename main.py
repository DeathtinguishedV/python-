"""课程项目统一命令入口。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> None:
    from src.common import MENTION_BENCHMARK_PATH, load_course_kb

    parser = argparse.ArgumentParser(description="中文金融实体对齐与消歧系统")
    sub = parser.add_subparsers(dest="command", required=True)
    collect = sub.add_parser("collect", help="采集多源公开金融文本并构建参考知识库")
    collect.add_argument("--workbook", type=Path, required=True)
    collect.add_argument("--days", type=int, default=365)
    collect.add_argument("--per-entity", type=int, default=30)
    collect.add_argument("--skip-collection", action="store_true")
    sub.add_parser("extract", help="抽取采集文本中的实体与上下文")
    align_cmd = sub.add_parser("align", help="对名称与上下文执行改进方案对齐")
    align_cmd.add_argument("--mention", required=True)
    align_cmd.add_argument("--context", default="")
    batch = sub.add_parser("align-batch", help="按文件扩展名读取并导出 CSV 或 JSON")
    documents = sub.add_parser("align-documents", help="从 JSONL 文档提取企业提及并对齐到文件")
    for command, default in ((batch, "course"), (documents, "full")):
        command.add_argument("--input", type=Path, required=True)
        command.add_argument("--output", type=Path, required=True)
        command.add_argument("--snapshot", choices=("course", "full"), default=default)
        command.add_argument("--spreadsheet-safe", action="store_true", help="转义可能成为公式的单元格")
    sub.add_parser("evaluate", help="对核验过的成对样本去重并评测")
    mention_eval = sub.add_parser("evaluate-mentions", help="评测逐条提及的名称和证据方案")
    mention_eval.add_argument("--input", type=Path, default=MENTION_BENCHMARK_PATH)
    mention_eval.add_argument("--output", type=Path, required=True)
    mention_eval.add_argument("--snapshot", choices=("course", "full"), default="course")
    args, rest = parser.parse_known_args()

    if rest and args.command not in ("evaluate", "extract"):
        parser.error("无法识别的参数 " + " ".join(rest))
    if args.command == "collect":
        from src.data_collector import main as run
        sys.argv = ["data_collector.py", "--workbook", str(args.workbook),
                    "--days", str(args.days), "--per-entity", str(args.per_entity)]
        if args.skip_collection:
            sys.argv.append("--skip-collection")
        run()
    elif args.command == "extract":
        from src.entity_extractor import main as run
        sys.argv = ["entity_extractor.py", *rest]
        run()
    elif args.command == "align":
        from src.aligner_improved import align
        from src.knowledge import load_full_kb
        kb = load_full_kb()
        print(json.dumps(align(args.mention, args.context, kb), ensure_ascii=False, indent=2))
    elif args.command == "evaluate":
        from src.evaluator import main as run
        sys.argv = ["evaluator.py", *rest]
        run()
    else:
        from src.mention_batch import align_records, read_records, render_records, write_atomic_text
        from src.mention_evaluation import evaluate_mentions

        from src.knowledge import load_full_kb

        try:
            if args.input.resolve() == args.output.resolve():
                parser.error("请为结果选择其他路径，避免覆盖输入文件")
            kb = load_full_kb() if args.snapshot == "full" else load_course_kb()
            if args.command == "align-documents":
                from src.entity_extractor import document_mentions, read_documents
                records = document_mentions(read_documents(args.input), kb)
            else:
                with args.input.open(encoding="utf-8-sig", newline="") as stream:
                    text = stream.read()
                if args.command == "evaluate-mentions":
                    report = evaluate_mentions(text, kb)
                    result = json.dumps(report, ensure_ascii=False, indent=2)
                    write_atomic_text(args.output, result + "\n")
                    print(result)
                    return
                records = read_records(text, args.input.suffix)

            rows = align_records(records, kb)
            fmt = args.output.suffix.lower()
            result = render_records(rows, fmt, spreadsheet_safe=args.spreadsheet_safe)
            write_atomic_text(args.output, result, encoding="utf-8-sig" if fmt == ".csv" else "utf-8")
            print(f"已导出 {len(rows)} 条记录至 {args.output}，参考库 {kb['snapshot_version']}")
        except (OSError, ValueError) as exc:
            parser.error(str(exc))


if __name__ == "__main__":
    main()
