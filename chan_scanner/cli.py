"""Command line entrypoint, no package installation needed."""

import argparse
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import sys
import time
import unicodedata

from .market import MarketData, normalize_symbol, validate_bars
from .report import DEFAULT_DASHBOARD_PORT, atomic_text, json_text, save_result
from .scanner import CHINA, ScanFailure, Settings, run_scan

ROOT = Path(__file__).resolve().parents[1]


class ConsoleProgress:
    """One animated line on a terminal, plain lines when the output is piped."""

    FRAMES = "|/-\\"

    def __init__(self, stream=None):
        self.stream = stream or sys.stdout
        self.tty = self.stream.isatty()
        self.started = 0.0
        self.frame = 0
        self.dirty = False

    @staticmethod
    def clock(seconds):
        whole = max(0, int(seconds))
        return f"{whole // 60}:{whole % 60:02d}"

    def _line(self, text):
        # Pad by display width: CJK glyphs take two terminal columns, so a
        # str.ljust() would leave the previous frame's tail on screen.
        pad = max(0, 76 - sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text))
        self.stream.write("\r" + text + " " * pad)
        self.stream.flush()
        self.dirty = True

    def stage(self, label):
        self.started = time.monotonic()
        if self.tty:
            self._line(f"{self.FRAMES[self.frame]} {label}…")
        else:
            self.stream.write(label + "…\n")
            self.stream.flush()

    def scan(self, done, total):
        if not self.tty:
            self.stream.write(f"日 K 分析进度：{done}/{total}\n")
            self.stream.flush()
            return
        elapsed = max(1e-6, time.monotonic() - self.started)
        rate = done / elapsed
        left = (total - done) / rate if rate > 0 else 0
        width = 18
        filled = min(width, int(width * done / total)) if total else 0
        bar = "#" * filled + "-" * (width - filled)
        percent = int(done * 100 / total) if total else 0
        self.frame = (self.frame + 1) % len(self.FRAMES)
        self._line(f"{self.FRAMES[self.frame]} [{bar}] {done}/{total} {percent:3d}%  "
                   f"已用 {self.clock(elapsed)}  剩余 {self.clock(left)}")

    def close(self):
        if self.tty and self.dirty:
            self.stream.write("\n")
            self.stream.flush()
            self.dirty = False


def first_run_notice(output_dir, limit=0):
    """Explain the wait before the very first scan."""
    if (Path(output_dir) / "latest.json").exists():
        return
    rule = "─" * 58
    print(rule)
    if limit:
        print(f" 首次试扫：只分析前 {limit} 只个股的日 K（结果会标为限定数量）")
        print(" 扫描只在本机运行，Ctrl+C 可随时中断")
    else:
        print(" 首次扫描：需要联网拉取沪深北 5,500 多只个股的日 K")
        print(" 通常 3–5 分钟；扫描只在本机运行，Ctrl+C 可随时中断")
    print(rule, flush=True)


class FileData:
    """Offline inputs use exactly the same validation, filtering and structures."""
    def __init__(self, rows, demo=False):
        if not isinstance(rows, list) or not rows:
            raise ValueError("离线文件须为非空数组，每项包含 symbol/name/bars")
        self.rows = {}
        for row in rows:
            if not isinstance(row, dict) or "bars" not in row:
                raise ValueError("离线记录须包含 symbol/name/bars")
            symbol = normalize_symbol(row["symbol"])
            if symbol in self.rows:
                raise ValueError("离线数据有重复股票")
            self.rows[symbol] = {**row, "bars": validate_bars(row["bars"])}
        self.provenance = {"provider": "synthetic_demo" if demo else "local_file",
                           "adjustment": "synthetic" if demo else "user_supplied",
                           "period": "day", "volume_unit": "shares"}

    def list_symbols(self):
        return [{"symbol": key, "name": str(row.get("name", key))} for key, row in self.rows.items()]

    def daily_bars(self, symbol, count=120):
        return self.rows[symbol]["bars"][-count:]


def demo_data():
    closes = [10 + 2 * math.sin(i * math.pi / 10) for i in range(200)] + [10.0] * 60 + [20.0] * 10 + [21.0]
    day = datetime.now(CHINA).date() - timedelta(days=1)
    dates = []
    while len(dates) < len(closes):
        if day.weekday() < 5:
            dates.append(int(day.strftime("%Y%m%d")))
        day -= timedelta(days=1)
    dates.reverse()
    bars = [{"date": date, "open": close * 0.998, "high": close * 1.02,
             "low": close * 0.98, "close": close, "volume": 1000000}
            for date, close in zip(dates, closes)]
    return [{"symbol": "sh600000", "name": "合成行情演示（非真实股票结果）", "bars": bars}]


def parser():
    ap = argparse.ArgumentParser(description="沪深北日K扫描：金叉或MA5/MA10差价不超过1元 + 均线多头 + MA5/MA20最新斜率为正 + MA60向上；只算笔与中枢")
    source = ap.add_mutually_exclusive_group()
    source.add_argument("--codes", help="只分析指定代码，逗号分隔；不设则获取沪深北全市场")
    source.add_argument("--input", type=Path, help="离线JSON文件 [{symbol,name,bars}, ...]")
    source.add_argument("--demo", action="store_true", help="使用明确标注的合成行情，不联网")
    ap.add_argument("--count", type=int, default=120, help="每只股票日K数量，默认120")
    ap.add_argument("--workers", type=int, default=8, help="取数并发，1..32，默认8")
    ap.add_argument("--cross-lookback", type=int, default=1, help="最近N根内发生金叉，默认1（最新完成K）")
    ap.add_argument("--trend-bars", type=int, default=3, help="MA60连续上升次数，默认3")
    ap.add_argument("--bullish-periods", default="5,10,20,60", help="多头均线周期，严格升序，至少含5/10/60")
    ap.add_argument("--near-ma-gap", type=float, default=1.0, help="MA5与MA10近距支路的最大绝对差价（元），默认1.0")
    ap.add_argument("--strict-cross", action="store_true", help="禁用均线近距支路，仅保留原金叉筛选")
    ap.add_argument("--min-gap", type=int, default=4, help="笔端点最小合并K线间距，默认4，沿用原仓库")
    ap.add_argument("--include-forming", action="store_true", help="包含当日盘中未完成日K，并在报告标记")
    ap.add_argument("--limit", type=int, default=0, help="仅试扫前N只；默认0扫全市场")
    ap.add_argument("--timeout", type=float, default=15, help="单次网络请求超时秒数")
    ap.add_argument("--retries", type=int, default=2, help="网络失败最大重试次数，默认2")
    ap.add_argument("--output-dir", type=Path, default=ROOT / "results",
                    help="结果文件夹，默认仓库内的 results/（与看板共用）")
    ap.add_argument("--port", type=int, default=DEFAULT_DASHBOARD_PORT,
                    help=f"--open 时使用的看板端口，默认{DEFAULT_DASHBOARD_PORT}")
    ap.add_argument("--open", action="store_true", help="完成后启动可重新扫描的本机页面，并保持服务运行")
    return ap


def main(argv=None):
    ap = parser()
    args = ap.parse_args(argv)
    try:
        periods = tuple(int(p.strip()) for p in args.bullish_periods.split(","))
        settings = Settings(count=args.count, workers=args.workers,
                            cross_lookback=args.cross_lookback, trend_bars=args.trend_bars,
                            bullish_periods=periods, include_forming=args.include_forming,
                            near_ma_gap=None if args.strict_cross else args.near_ma_gap,
                            min_gap=args.min_gap, limit=args.limit).validate()
        symbols = None
        if args.demo or args.input:
            rows = demo_data() if args.demo else json.loads(args.input.read_text(encoding="utf-8-sig"))
            provider = FileData(rows, demo=args.demo)
            symbols = provider.list_symbols()
        else:
            provider = MarketData(timeout=args.timeout, retries=args.retries)
            if args.codes is not None:
                codes = [code.strip() for code in args.codes.split(",")]
                if not codes or any(not code for code in codes):
                    raise ValueError("--codes 必须为非空股票代码列表")
                symbols = [{"symbol": normalize_symbol(code), "name": normalize_symbol(code)} for code in codes]

        console = ConsoleProgress()
        if not (args.demo or args.input):
            first_run_notice(args.output_dir, args.limit)

        def progress(stage, done, total):
            if stage == "list":
                console.stage("正在读取沪深北股票列表与交易日")
            else:
                console.scan(done, total)

        try:
            result = run_scan(provider=provider, symbols=symbols, settings=settings, progress=progress)
        finally:
            console.close()
        directory = save_result(result, args.output_dir, dashboard_port=args.port)
        print(f"数据日期 {result['market_date']}；分析 {result['success']}/{result['requested']}；命中 {result['hits']}；失败 {len(result['errors'])}；旧日期 {result['stale']}；历史不足 {result['insufficient']}")
        for warning in result["warnings"]:
            print("提示：" + warning)
        print(f"K 线报告：{directory / 'report.html'}")
        print(f"命中列表：{directory / 'matches.csv'}")
        print(f"全量结构：{directory / 'structures.jsonl'}")
        if args.open:
            from .server import main as serve_main
            serve_args = ["--output-dir", str(args.output_dir.resolve()), "--port", str(args.port)]
            if args.demo:
                serve_args.append("--demo")
            # The scan already succeeded; a dashboard port clash must not
            # turn a finished scan into a failed one.
            serve_main(serve_args)
        return 0
    except ScanFailure as exc:
        atomic_text(args.output_dir / "attempt.json", json_text(exc.diagnostic))
        print(f"扫描失败：{exc}。诊断：{args.output_dir / 'attempt.json'}", file=sys.stderr)
        return 1
    except (ValueError, KeyError, OSError) as exc:
        print(f"参数或文件错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
