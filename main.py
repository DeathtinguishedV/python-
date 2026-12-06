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
    sub.add_parser("evaluate", help="评测人工核验样本")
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
    else:
        from src.evaluator import main as run
        sys.argv = ["evaluator.py", *rest]
        run()


if __name__ == "__main__":
    main()
