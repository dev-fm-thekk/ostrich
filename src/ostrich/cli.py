"""Interactive CLI chat interface for Ostrich."""

from __future__ import annotations

import argparse
import sys

from agents.workflow import Workflow


def _print_help() -> None:
    print("Commands:")
    print("  /help   Show this help message")
    print("  /exit   Exit the chat")
    print("  /quit   Exit the chat")


def _run_turn(workflow: Workflow, query: str) -> None:
    """Execute a single user query through the workflow and print the outcome."""
    try:
        state = workflow.run(query)
        print(f"Ostrich [{state.tool}]: {state.result}")
    except Exception as exc:  # noqa: BLE001
        print(f"Error: {exc}", file=sys.stderr)


def chat_loop(model: str = "Qwen2.5-1.5B-Instruct") -> None:
    """Start an interactive chat session."""
    workflow = Workflow(model=model)
    print("Ostrich CLI Chat (type /help for commands, /exit to quit)")

    while True:
        try:
            query = input("\nYou: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break

        if not query:
            continue
        if query in ("/exit", "/quit"):
            print("Goodbye!")
            break
        if query == "/help":
            _print_help()
            continue

        _run_turn(workflow, query)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for Ostrich."""
    parser = argparse.ArgumentParser(
        prog="ostrich",
        description="Ostrich desktop assistant CLI chat interface.",
    )
    parser.add_argument(
        "-q",
        "--query",
        type=str,
        default=None,
        help="Run a single query and exit instead of starting interactive chat.",
    )
    parser.add_argument(
        "-m",
        "--model",
        type=str,
        default="Qwen2.5-1.5B-Instruct",
        help="Model name for the orchestrator.",
    )
    args = parser.parse_args(argv)

    if args.query:
        _run_turn(Workflow(model=args.model), args.query)
        return 0

    chat_loop(model=args.model)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
