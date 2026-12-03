import argparse
import sqlite3
import sys
from datetime import date
from pathlib import Path

from drill import __version__
from drill.config import ConfigError, load_config
from drill.deck import DeckReadError, check_deck
from drill.fsrs import DEFAULT_WEIGHTS


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="drill",
        description="Spaced repetition for markdown notes.",
    )
    parser.add_argument("--version", action="version", version=f"drill {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    init = sub.add_parser("init", help="create a folder with an example deck")
    init.add_argument("dir", type=Path, help="folder for markdown decks")

    check = sub.add_parser("check", help="check decks for empty cards and duplicates")
    check.add_argument("dir", type=Path, help="folder of markdown decks")

    stats = sub.add_parser("stats", help="show card states, due count and retention")
    stats.add_argument("dir", type=Path, help="folder of markdown decks")
    stats.add_argument("--db", type=Path, metavar="FILE", help="review history file")

    forecast = sub.add_parser("forecast", help="show scheduled cards for the next 14 days")
    forecast.add_argument("dir", type=Path, help="folder of markdown decks")
    forecast.add_argument("--db", type=Path, metavar="FILE", help="review history file")

    cards = sub.add_parser("cards", help="list cards and their schedules")
    cards.add_argument("dir", type=Path, help="folder of markdown decks")
    cards.add_argument("--due", action="store_true", help="only scheduled cards due today or overdue")
    cards.add_argument("--db", type=Path, metavar="FILE", help="review history file")

    review = sub.add_parser("review", help="review the cards that are due")
    review.add_argument("dir", type=Path, help="folder of markdown decks or a .md file")
    review.add_argument(
        "--only", metavar="PATTERN", help="case-sensitive glob on deck names without .md"
    )
    review.add_argument("--tag", metavar="NAME", help="review decks with this exact, case-sensitive tag")
    review.add_argument(
        "--new", type=int, metavar="N", help="new cards per day (config or default 10)"
    )
    review.add_argument(
        "--limit", type=int, metavar="N", help="maximum cards per session (positive integer)"
    )
    review.add_argument(
        "--order", choices=("due", "random", "deck"),
        help="review queue order (config or default: due, oldest first)",
    )
    review.add_argument(
        "--db", type=Path, metavar="FILE",
        help="state file (config or default: deck folder/.drill.db)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help(sys.stderr)
        return 2
    if args.command == "init":
        example = args.dir / "example.md"
        try:
            args.dir.mkdir(parents=True, exist_ok=True)
            with example.open("x", encoding="utf-8") as deck:
                deck.write(
                    "# Example deck\n\n"
                    "## What is the derivative of x^2?\n\n"
                    "2x.\n\n"
                    "## When is a square matrix invertible?\n\n"
                    "When its determinant is nonzero.\n"
                )
        except OSError as exc:
            print(
                f"drill: cannot create {exc.filename or args.dir}: {exc.strerror or exc}",
                file=sys.stderr,
            )
            return 2
        print(f"Created {example}: each ## heading is a question.")
        print("The text below it is the answer, ending at the next ## or # heading.")
        print("Save decks as UTF-8 .md files; # titles and text before cards are ignored.")
        return 0
    if args.command == "check":
        if not args.dir.is_dir():
            print(f"drill: not a directory: {args.dir}", file=sys.stderr)
            return 2
        try:
            issues = check_deck(args.dir)
        except DeckReadError as exc:
            print(f"drill: {exc}", file=sys.stderr)
            return 2
        for issue in issues:
            print(issue)
        if not issues:
            print("No issues found.")
        return int(bool(issues))
    if args.command in ("stats", "forecast", "cards"):
        from drill.stats import print_cards, print_forecast, print_stats
        from drill.store import UnsupportedSchemaError

        if not args.dir.is_dir():
            print(f"drill: not a directory: {args.dir}", file=sys.stderr)
            return 2
        try:
            settings = load_config(args.dir)
        except ConfigError as exc:
            print(f"drill: {exc}", file=sys.stderr)
            return 2
        db_path = args.db if args.db is not None else settings.get("db", args.dir / ".drill.db")
        try:
            if args.command == "cards":
                print_cards(args.dir, db_path, date.today(), due_only=args.due)
            else:
                report = print_stats if args.command == "stats" else print_forecast
                report(args.dir, db_path, date.today())
            return 0
        except (DeckReadError, UnsupportedSchemaError) as exc:
            print(f"drill: {exc}", file=sys.stderr)
        except sqlite3.Error as exc:
            print(f"drill: cannot use database {db_path}: {exc}", file=sys.stderr)
        except KeyboardInterrupt:
            print("drill: stopped.", file=sys.stderr)
            return 130
        return 2
    if args.command == "review":
        from drill.session import run_review
        from drill.store import UnsupportedSchemaError
        from drill.term import system_terminal

        if args.limit is not None and args.limit <= 0:
            parser.error("--limit must be a positive integer")
        is_file = args.dir.is_file() and args.dir.suffix == ".md"
        if not args.dir.is_dir() and not is_file:
            print(f"drill: not a directory or .md file: {args.dir}", file=sys.stderr)
            return 2
        folder = args.dir.parent if is_file else args.dir
        try:
            settings = load_config(folder)
        except ConfigError as exc:
            print(f"drill: {exc}", file=sys.stderr)
            return 2
        db_path = args.db if args.db is not None else settings.get("db", folder / ".drill.db")
        new_per_day = args.new if args.new is not None else settings.get("new_per_day", 10)
        order = args.order if args.order is not None else settings.get("order", "due")
        deck_rules = settings.get("deck", {})
        if args.new is not None:
            deck_rules = {pattern: {k: v for k, v in values.items() if k != "new_per_day"}
                          for pattern, values in deck_rules.items()}
        try:
            return run_review(
                args.dir, db_path, max(0, new_per_day), system_terminal(), date.today(),
                limit=args.limit, only=args.only, tag=args.tag, order=order,
                retention=settings.get("retention", 0.9),
                weights=settings.get("weights", DEFAULT_WEIGHTS),
                deck_rules=deck_rules,
            )
        except (DeckReadError, UnsupportedSchemaError) as exc:
            print(f"drill: {exc}", file=sys.stderr)
        except sqlite3.Error as exc:
            print(f"drill: cannot use database {db_path}: {exc}", file=sys.stderr)
        except KeyboardInterrupt:
            print("drill: stopped.", file=sys.stderr)
            return 130
        return 2
    return 0
