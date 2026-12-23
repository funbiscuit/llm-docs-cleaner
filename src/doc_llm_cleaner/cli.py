"""Консольный интерфейс doc-llm-cleaner."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .bundle import decode_bundle_bytes
from .config import discover_config, load_config
from .models import AppError
from .scanner import scan_workspace
from .service import analyze_import, apply_import, create_export
from .state import load_state

STATUS_LABELS = {
    "new": "новый",
    "edited": "отредактирован",
    "changed_after_edit": "изменён после правки",
    "stale": "устарел",
    "changed": "изменён",
    "unchanged": "без изменений",
    "conflict": "конфликт",
    "unknown": "неизвестный",
    "mismatch": "несовпадение",
    "not_found": "не найден",
    "invalid": "ошибка",
}


def _unit_status(unit_id: str, unit_sha: str, state) -> str:
    st = state.units.get(unit_id)
    if st is None:
        return "new"
    return "edited" if st.sha256 == unit_sha else "changed_after_edit"


def _load_config(args: argparse.Namespace):
    return load_config(discover_config(args.config))


def cmd_scan(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    scan = scan_workspace(cfg)
    state = load_state(cfg.state_path)
    print(
        f"Найдено файлов: {scan.files_seen} (с текстами: {scan.files_with_units}), "
        f"юнитов: {len(scan.units)}"
    )
    seen: set[str] = set()
    for unit in scan.units:
        seen.add(unit.id)
        status = _unit_status(unit.id, unit.sha256, state)
        label = STATUS_LABELS.get(status, status)
        anchor = unit.anchor or "файл целиком"
        print(
            f"{label:<20} {unit.id}  {unit.kind:<8}  {unit.file} · {anchor} "
            f"({unit.size} симв.)"
        )
    stale = [st for uid, st in state.units.items() if uid not in seen]
    if stale:
        print(f"Устаревших записей в состоянии: {len(stale)}")
    for warning in scan.warnings:
        print(f"Предупреждение: {warning}", file=sys.stderr)
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    if args.all_units:
        ids = [u.id for u in scan_workspace(cfg).units]
    else:
        ids = list(args.ids)
    if not ids:
        print("Укажите id юнитов или --all", file=sys.stderr)
        return 2
    result = create_export(cfg, ids)
    out_path = result.path
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(result.bundle_text, encoding="utf-8")
        out_path = str(out)
    print(f"Экспортировано юнитов: {len(result.unit_ids)} ({result.chars} символов)")
    print(f"Экспорт: {result.export_id}")
    print(f"Пакет: {out_path}")
    if result.warning:
        print(f"Внимание: {result.warning}", file=sys.stderr)
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    cfg = _load_config(args)
    path = Path(args.bundle)
    if not path.is_file():
        print(f"Файл пакета не найден: {path}", file=sys.stderr)
        return 2
    text = decode_bundle_bytes(path.read_bytes())
    analysis = analyze_import(cfg, text)
    if analysis.export_id:
        state_note = "известен" if analysis.export_known else "не найден в состоянии"
        print(f"Экспорт: {analysis.export_id} ({state_note})")
    print(f"Юнитов в пакете: {len(analysis.units)}")
    for unit in analysis.units:
        label = STATUS_LABELS.get(unit.status, unit.status)
        message = f" — {unit.message}" if unit.message else ""
        print(f"{label:<16} {unit.id}  {unit.file} · {unit.anchor or 'файл целиком'}{message}")
    for warning in analysis.warnings:
        print(f"Предупреждение: {warning}", file=sys.stderr)
    for error in analysis.errors:
        print(f"Ошибка разбора: {error}", file=sys.stderr)
    if analysis.missing_ids:
        print(f"Не вернулись в ответе: {', '.join(analysis.missing_ids)}")

    if not args.apply:
        print("Чтобы применить изменения, запустите с --apply")
        return 0

    accept = args.accept
    report = apply_import(cfg, text, accept)
    for item in report.applied:
        dirty_note = " (файл уже был грязным)" if item.dirty else ""
        print(f"Применено: {item.id}  {item.file} · {item.anchor}{dirty_note}")
    for skipped in report.skipped:
        print(f"Пропущено: {skipped.id} [{skipped.status}] {skipped.message}")
    for error in report.errors:
        print(f"Ошибка: {error}", file=sys.stderr)
    if report.applied:
        commit_note = report.commit[:12] if report.commit else "—"
        print(
            f"Записано файлов: {len(report.files_written)}, юнитов: {len(report.applied)}, "
            f"commit: {commit_note}, время: {report.timestamp}"
        )
    else:
        print("Изменений не применено")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from .web import serve

    cfg = _load_config(args)
    serve(
        cfg.path,
        host=args.host,
        port=args.port,
        open_browser=args.open_browser,
        verbose=args.verbose,
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-c", "--config", default=None, help="путь к textedit.toml")

    parser = argparse.ArgumentParser(
        prog="doc-llm-cleaner",
        description="Редактура javadoc и markdown через чатовую LLM",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_scan = sub.add_parser("scan", parents=[common], help="показать юниты и их статусы")
    p_scan.set_defaults(func=cmd_scan)

    p_export = sub.add_parser("export", parents=[common], help="экспортировать пакет для LLM")
    p_export.add_argument("ids", nargs="*", help="id юнитов")
    p_export.add_argument("--all", action="store_true", dest="all_units", help="все найденные юниты")
    p_export.add_argument("-o", "--out", default=None, help="дополнительно сохранить пакет в файл")
    p_export.set_defaults(func=cmd_export)

    p_import = sub.add_parser("import", parents=[common], help="разобрать ответ LLM и применить")
    p_import.add_argument("bundle", help="файл пакета, возвращённый моделью")
    p_import.add_argument("--apply", action="store_true", help="применить изменения на диск")
    p_import.add_argument(
        "--accept",
        nargs="*",
        default=None,
        metavar="ID",
        help="применить только указанные id (по умолчанию все изменённые)",
    )
    p_import.set_defaults(func=cmd_import)

    p_serve = sub.add_parser("serve", parents=[common], help="запустить локальный web UI")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--open", action="store_true", dest="open_browser", help="открыть браузер")
    p_serve.add_argument("--verbose", action="store_true", help="логировать HTTP-запросы")
    p_serve.set_defaults(func=cmd_serve)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except AppError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
