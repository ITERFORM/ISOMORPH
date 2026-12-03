#!/usr/bin/env python3
"""
Autonomous Quantitative Research Agency - Main Entry Point

Starts the perpetual research loop that lives in
`autonomous_agency/perpetual_loop.py` (hypothesize -> materialize ->
backtest -> evaluate -> evolve -> archive, forever).

The historical `orchestrator.PerpetualOrchestrator` API this file used to
call (`start_perpetual_loop`, `get_system_status`, `_initialize_population`,
`config.deployer`) never existed on the real components; `perpetual_loop.py`
is the authoritative engine, so this entry point drives it directly.

Modes:
    full      detach the perpetual loop and return immediately
    backtest  detach exactly one cycle (hypothesis -> ... -> archive)
    deploy    refuse: live trading is not configured (no broker wiring)
    status    print config, running pids, log tail, artifact counts

The MCP adapter invokes this as `python3 run_agency.py --mode <mode>` with a
30s foreground timeout, so `full`/`backtest` MUST detach instead of blocking.

Interpreter note: the patched backtrader fork (the copy with
`backtrader/strategies/base`, which every generated strategy imports) sits in
the .btq venv site-packages. Plain `python3` loads a stock copy that has no
such module, so this script re-execs itself under the fork interpreter.
"""

import argparse
import asyncio
import importlib.util
import logging
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG_FILE = ROOT / "autonomous_agency.log"
FORK_PYTHON = os.getenv("BTQ_PYTHON", "/home/alca/.btq/bin/python3.14")
PROCESS_PATTERN = "run_agency.py"

# Optional rich rendering with plain fallbacks
try:
    from rich.console import Console
    from rich.panel import Panel

    RICH_AVAILABLE = True
except ImportError:  # pragma: cover the no-rich fallback
    RICH_AVAILABLE = False

    class MockConsole:
        def print(self, *args, **kwargs):
            print(*args)

    class MockPanel:
        @staticmethod
        def fit(text, **kwargs):
            return text

    Console = MockConsole
    Panel = MockPanel


def _has_patched_fork() -> bool:
    """True when the interpreter already resolves the fork's BaseStrategy."""
    try:
        return importlib.util.find_spec("backtrader.strategies.base") is not None
    except Exception:
        return False


def _reexec_under_fork_python() -> None:
    """Re-exec this script with the interpreter that loads the fork.

    `python3` (system) resolves a stock backtrader without
    `backtrader.strategies.base`; the generated strategies import it, so a
    loop started with the wrong interpreter produces strategies that cannot
    even be imported by the loader.
    """
    if _has_patched_fork():
        return
    if not Path(FORK_PYTHON).exists() or not os.access(FORK_PYTHON, os.X_OK):
        sys.stderr.write(
            f"backtrader fork not loaded and BTQ_PYTHON={FORK_PYTHON!r} is not "
            f"executable; generated strategies will fail to import\n"
        )
        return
    os.execv(FORK_PYTHON, [FORK_PYTHON, str(ROOT / "run_agency.py"), *sys.argv[1:]])


def _setup_logging(debug: bool) -> None:
    """Install our root handlers, overriding whatever an import installed.

    Importing the backtrader fork calls bare ``logging.basicConfig()``, which
    leaves a stderr-only root handler; without ``force=True`` our own
    configuration would then be silently dropped and the detached loop would
    log nothing at all (its stdio is DEVNULL).
    """
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        handlers=[
            logging.FileHandler(LOG_FILE, mode="a"),
            logging.StreamHandler(sys.stdout),
        ],
        force=True,
    )


def print_banner() -> None:
    banner = """
    █████╗ ██╗   ██╗████████╗ ██████╗ ███╗   ██╗ ██████╗ ███╗   ██╗ ██████╗ ██╗   ██╗███████╗
   ██╔══██╗██║   ██║╚══██╔══╝██╔═══██╗████╗  ██║██╔═══██╗████╗ ████║██╔═══██╗██║   ██║██╔════╝
   ███████║██║   ██║   ██║   ██║   ██║██╔██╗ ██║██║   ██║██╔████╔██║██║   ██║██║   ██║███████╗
   ██╔══██║██║   ██║   ██║   ██║   ██║██║╚██╗██║██║   ██║██║╚██╔╝██║██║   ██║██║   ██║╚════██║
   ██║  ██║╚██████╔╝   ██║   ╚██████╔╝██║ ╚████║╚██████╔╝██║ ╚═╝ ██║╚██████╔╝╚██████╔╝███████║
   ╚═╝  ╚═╝ ╚═════╝    ╚═╝    ╚═════╝ ╚═╝  ╚═══╝ ╚═════╝ ╚═╝     ╚═╝ ╚═════╝  ╚═════╝ ╚══════╝

                       AUTONOMOUS QUANTITATIVE RESEARCH AGENCY
                            Perpetual Motion Engine
    """
    Console().print(Panel.fit(banner, border_style="blue"))


def _running_pids() -> list:
    """Pids of detached loops (matches `pkill -f run_agency.py`).

    pgrep -f also matches this very process (its cmdline carries the script
    name) and any sibling `--mode status` probe, so both are filtered out.
    """
    try:
        out = subprocess.run(["pgrep", "-af", PROCESS_PATTERN],
                             capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return []
    me = str(os.getpid())
    pids = []
    for line in out.splitlines():
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        pid, cmd = parts
        if pid == me or "--mode status" in cmd:
            continue
        pids.append(pid)
    return pids


def _detach(mode: str, interval_s: float, hypotheses: int, max_cycles) -> int:
    """Spawn the loop as a detached child and return its pid."""
    cmd = [sys.executable, str(ROOT / "run_agency.py"), "--mode", mode, "--foreground"]
    if interval_s is not None:
        cmd += ["--interval", str(interval_s)]
    cmd += ["--hypotheses", str(hypotheses)]
    if max_cycles is not None:
        cmd += ["--max", str(max_cycles)]
    proc = subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)
    # pgrep right away so the operator can attach even in the first second.
    pids = [str(proc.pid)] + _running_pids()
    Console().print(f"[bold green]🛰  Detached loop:[/bold green] {' '.join(cmd)}")
    Console().print(f"[dim]pid: {' '.join(dict.fromkeys(pids))} — log: {LOG_FILE}[/dim]")
    return proc.pid


async def _run_foreground(interval_s: float, hypotheses: int, max_cycles) -> None:
    """Run the perpetual loop in this process (the detached child)."""
    from autonomous_agency.perpetual_loop import LoopConfig, PerpetualLoop

    cfg = LoopConfig(
        cycle_interval_seconds=interval_s,
        max_cycles=max_cycles,
        hypotheses_per_cycle=hypotheses,
        max_strategies_per_cycle=hypotheses,
    )
    loop = PerpetualLoop(cfg)

    def _handler(signum, frame):
        logging.getLogger("run_agency").info("Signal %d received, shutting down…", signum)
        loop.request_shutdown()

    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)

    try:
        await loop.run()
    finally:
        logging.getLogger("run_agency").info("Final stats: %s", loop.stats.as_dict())


def print_status(cfg) -> None:
    """Config + live process + newest artifacts (no orchestrator fiction)."""
    pids = _running_pids()
    strategies = (ROOT / "autonomous_agency" / "strategies")
    results = (ROOT / "autonomous_agency" / "results")
    reports = (ROOT / "autonomous_agency" / "archive" / "reports")
    counts = {}
    for label, d in (("strategies", strategies), ("results", results), ("reports", reports)):
        counts[label] = len([f for f in d.iterdir() if f.is_file()]) if d.is_dir() else 0

    Console().print(f"[bold]Agency status[/bold]  running: {'yes' if pids else 'no'} "
                    f"(pids: {', '.join(pids) or 'none'})")
    Console().print(f"[dim]engine: {cfg.ai_model_name} @ {cfg.ai_model_endpoint}  "
                    f"hypotheses/cycle: {cfg.max_hypotheses_per_cycle}  "
                    f"cycle interval: {cfg.cycle_interval_hours}h  "
                    f"min sharpe: {cfg.min_sharpe_ratio}  max drawdown: {cfg.max_drawdown_limit}[/dim]")
    Console().print(f"[dim]artifacts: {counts['strategies']} strategies, "
                    f"{counts['results']} results, {counts['reports']} reports[/dim]")
    if LOG_FILE.exists():
        tail = LOG_FILE.read_text().splitlines()[-15:]
        Console().print("[dim]last log lines:[/dim]")
        for line in tail:
            Console().print(f"  {line}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Autonomous Quantitative Research Agency")
    parser.add_argument("--mode", choices=["full", "backtest", "deploy", "status"],
                        default="full",
                        help="full (perpetual, detached), backtest (one cycle), "
                             "deploy (live trading gate), status (report)")
    parser.add_argument("--interval", type=float, default=None,
                        help="seconds between cycles (default: config cycle_interval_hours)")
    parser.add_argument("--hypotheses", type=int, default=None,
                        help="hypotheses per cycle (default: config max_hypotheses_per_cycle)")
    parser.add_argument("--max", type=int, default=None,
                        help="max cycles before exit (default: forever)")
    parser.add_argument("--foreground", action="store_true",
                        help="run the loop in this process instead of detaching")
    parser.add_argument("--debug", action="store_true", help="DEBUG-level logging")

    args = parser.parse_args()

    _reexec_under_fork_python()
    _setup_logging(args.debug)

    from autonomous_agency.config import AgencyConfig

    cfg = AgencyConfig()
    interval_s = args.interval if args.interval is not None else cfg.cycle_interval_hours * 3600
    hypotheses = args.hypotheses if args.hypotheses is not None else cfg.max_hypotheses_per_cycle

    if args.mode == "status":
        print_status(cfg)
        return 0

    if args.mode == "deploy":
        if not cfg.enable_live_trading:
            Console().print("[bold red]🚫 Live trading is not configured "
                            "(enable_live_trading=False, no broker wiring); "
                            "the research loop publishes strategies to the archive only.[/bold red]")
            return 2
        Console().print("[bold red]🚫 Live deployment is out of scope for the perpetual "
                        "research loop; promotion is a manual promote_to_live() step.[/bold red]")
        return 2

    print_banner()

    if args.foreground:
        max_cycles = 1 if args.mode == "backtest" else args.max
        Console().print(f"[bold blue]🚀 Perpetual loop (mode: {args.mode}, "
                        f"interval {interval_s}s, {hypotheses} hypotheses/cycle)[/bold blue]")
        try:
            asyncio.run(_run_foreground(interval_s, hypotheses, max_cycles))
        except KeyboardInterrupt:
            Console().print("\n[bold yellow]👋 Interrupted[/bold yellow]")
        return 0

    # Detached: the MCP adapter runs this with a 30s foreground timeout, so the
    # parent must exit immediately and let the child run the loop.
    max_cycles = 1 if args.mode == "backtest" else args.max
    _detach(args.mode, interval_s, hypotheses, max_cycles)
    return 0


if __name__ == "__main__":
    sys.exit(main())
