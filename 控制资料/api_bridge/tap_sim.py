"""离线逐轮执行 probe_tap.pup2 的语法子集。轴反馈、时钟和运动均由测试提供。"""
import ast
import operator
import re
from pathlib import Path


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Eq: operator.eq,
        ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
        ast.Gt: operator.gt, ast.GtE: operator.ge}


def _key(node):
    name = ast.unparse(node)
    if re.fullmatch(r"AGenData\[\d+\]", name):
        index = int(name[9:-1])
        if 1 <= index <= 1000:
            return index
    elif not name.startswith("AGenData") and re.fullmatch(r"A\w+(?:\[\d+\])?", name):
        return name
    raise ValueError(f"不支持的变量 {name}")


class TapSim:
    """构造时执行初始化。tick() 执行一轮主循环，writes 保留该轮按序写出的轴指令。"""

    def __init__(self, source: Path):
        self.g = [0] * 1001
        self.axis: dict[str, int] = {}
        self.writes: list[tuple[str, int]] = []
        self.source = Path(source)
        lines = [(i, s.partition("//")[0].strip())
                 for i, s in enumerate(self.source.read_text(encoding="utf-8-sig").splitlines(), 1)]
        lines = [(i, s) for i, s in lines if s]
        loops = [k for k, (_, s) in enumerate(lines) if re.fullmatch(r"while\s*\(1\)", s)]
        if (len(loops) != 1 or not re.fullmatch(r"main\([\d, \[\]]*\)", lines[0][1])
                or [s for _, s in lines[-2:]] != ["end", "endofmain"]):
            raise ValueError(f"{source} 需要 main、单个 while (1)、end 和 endofmain")
        self._loop = self._parse(lines[loops[0] + 1:-2])
        self._run(self._parse(lines[1:loops[0]]))

    def _reader(self, node):
        # 仅将白名单中的表达式节点转为取值函数，不执行源码中的 Python 调用。
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return lambda: node.value
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            value = self._reader(node.operand)
            return lambda: -value()
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            left, op, right = node.left, node.ops[0], node.comparators[0]
        elif isinstance(node, ast.BinOp):
            left, op, right = node.left, node.op, node.right
        else:
            key = _key(node)
            return (lambda: self.g[key]) if isinstance(key, int) else (lambda: self.axis[key])
        a, b, fn = self._reader(left), self._reader(right), _OPS[type(op)]
        return lambda: fn(a(), b())

    def _parse(self, lines):
        root, stack = [], []
        block = root
        for i, line in lines:
            try:
                if line == "end":
                    block = stack.pop()
                elif re.fullmatch(r"AWaitTime,\s*1", line):
                    continue
                elif match := re.fullmatch(r"if\s*\((.+)\)", line):
                    condition = self._reader(ast.parse(match[1].strip(), mode="eval").body)
                    child = []
                    block.append((i, line, child, condition))
                    stack.append(block)
                    block = child
                else:
                    stmt, = ast.parse(line).body
                    if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
                        raise ValueError("仅支持单目标赋值")
                    block.append((i, line, _key(stmt.targets[0]), self._reader(stmt.value)))
            except (ValueError, IndexError, KeyError, SyntaxError) as exc:
                raise ValueError(f"{self.source}:{i} {line} — {exc}") from exc
        if stack:
            raise ValueError(f"{self.source}:{stack[-1][-1][0]} if 缺少 end")
        return root

    def _run(self, block):
        for i, line, target, read in block:
            try:
                value = read()
            except KeyError as exc:
                raise ValueError(f"{self.source}:{i} {line} 缺少轴输入 {exc}") from exc
            if isinstance(target, list):
                if value:
                    self._run(target)
            elif isinstance(target, int):
                self.g[target] = value
            else:
                self.axis[target] = value
                self.writes.append((target, value))

    def tick(self):
        self.writes = []
        self._run(self._loop)
