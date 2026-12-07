"""兼容旧入口。运动试验统一交由 probe_hold_test，--status 仍为只读。"""

import argparse

from agd_link import Link
from probe_hold_test import main as hold_test


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lift", type=int, default=-3000)
    parser.add_argument("--travel", type=int, default=3000)
    parser.add_argument("--speed", type=int, default=200)
    parser.add_argument("--watch", type=float, default=120)
    parser.add_argument("--hold", type=float, default=30)
    parser.add_argument("--down-limit", type=int)
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args(argv)
    if args.status:
        with Link() as link:
            for key in ("APos", "AMotorOn", "AMotionMode", "APTPKeepMoving",
                        "AProgStat[1]", "AProgError[1]", "AAInPort[1]",
                        "AGenData[8]", "AGenData[9]", "AGenData[10]",
                        "AGenData[17]", "AGenData[18]", "AGenData[33]", "AGenData[34]"):
                print(f"{key:<16} {link.rd(key)}")
        return 0
    if args.down_limit is None:
        parser.error("运动试验需提供 --down-limit")
    return hold_test([
        "--lift", str(args.lift), "--travel", str(args.travel), "--speed", str(args.speed),
        "--timeout", str(args.watch), "--hold", str(args.hold),
        "--down-limit", str(args.down_limit),
    ])


if __name__ == "__main__":
    raise SystemExit(main())
