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
    batch = sub.add_parser("align-batch", help="使用课程参考库对齐 CSV 并导出结果")
    batch.add_argument("--input", type=Path, required=True)
    batch.add_argument("--output", type=Path, required=True)
    batch.add_argument("--spreadsheet-safe", action="store_true", help="转义以 = + - @ 开头的单元格")
    sub.add_parser("evaluate", help="评测旧版成对样本")
    mention_eval = sub.add_parser("evaluate-mentions", help="评测逐条提及的名称和证据方案")
    mention_eval.add_argument("--input", type=Path, default=MENTION_BENCHMARK_PATH)
    mention_eval.add_argument("--output", type=Path, required=True)
    args, rest = parser.parse_known_args()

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
        from src.common import KB_PATH
        kb = json.loads(KB_PATH.read_text(encoding="utf-8"))
        print(json.dumps(align(args.mention, args.context, kb), ensure_ascii=False, indent=2))
    elif args.command == "evaluate":
        from src.evaluator import main as run
        sys.argv = ["evaluator.py", *rest]
        run()
    else:
        from src.mention_batch import align_csv, render_csv, write_atomic_text
        from src.mention_evaluation import evaluate_mentions

        if rest:
            parser.error("无法识别的参数 " + " ".join(rest))
        try:
            kb = load_course_kb()
            with args.input.open(encoding="utf-8-sig", newline="") as stream:
                text = stream.read()
            if args.command == "align-batch":
                columns, rows = align_csv(text, kb)
                write_atomic_text(args.output, render_csv(columns, rows, spreadsheet_safe=args.spreadsheet_safe), encoding="utf-8-sig")
                print(f"已导出 {len(rows)} 条记录至 {args.output}")
            else:
                report = evaluate_mentions(text, kb)
                result = json.dumps(report, ensure_ascii=False, indent=2)
                write_atomic_text(args.output, result + "\n")
                print(result)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))


if __name__ == "__main__":
    main()
