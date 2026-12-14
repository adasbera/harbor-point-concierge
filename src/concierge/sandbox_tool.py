"""folio_math: the Front Desk's calculator for bills and stays.

The model writes short Python that prints one number. SANDBOX_MODE=remote runs it in a
CoreWeave Sandbox with no secrets or env vars. SANDBOX_MODE=local never runs the code: it
parses it with ast and evaluates a small arithmetic allow-list, so anyone without Sandbox
access gets the same tool, safely.
"""

import ast
import operator
import time
from collections.abc import Callable
from typing import Any

import weave
from agents import RunContextWrapper, function_tool

from concierge import config
from concierge.session import GuestSession
from concierge.tools import tool_error_message

MAX_CODE_CHARS = 500
MAX_AST_NODES = 200
MAX_EXPONENT = 100
MAX_POW_BASE = 10**6
MAX_RESULT = 10**12
REMOTE_TIMEOUT_SECONDS = 10

Number = int | float

# Keyed by AST class name, not class object: Weave's code capture for run_folio_code
# can serialize string keys but not type objects.
_BINARY_OPS: dict[str, Callable[[Number, Number], Number]] = {
    "Add": operator.add,
    "Sub": operator.sub,
    "Mult": operator.mul,
    "Div": operator.truediv,
    "FloorDiv": operator.floordiv,
    "Mod": operator.mod,
    "Pow": operator.pow,
}
_FUNCTIONS: dict[str, Callable[..., Number]] = {"round": round, "min": min, "max": max, "abs": abs}


class FolioRejected(Exception):
    """The code uses something outside the local allow-list or its limits."""


class FolioError(Exception):
    """Allowed code that failed while evaluating, for example division by zero."""


class _ArithmeticEvaluator:
    def __init__(self) -> None:
        self.names: dict[str, Number] = {}
        self.output: list[str] = []

    def run(self, tree: ast.Module) -> str:
        for statement in tree.body:
            self._statement(statement)
        return "".join(self.output)

    def _statement(self, node: ast.stmt) -> None:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            self.names[node.targets[0].id] = self._number(node.value)
        elif isinstance(node, ast.Expr) and _is_call_to(node.value, "print"):
            self._print(node.value)
        elif isinstance(node, ast.Expr):
            self._number(node.value)
        else:
            raise FolioRejected(f"{type(node).__name__} statements are not allowed")

    def _print(self, node: ast.Call) -> None:
        if node.keywords:
            raise FolioRejected("print() keyword arguments are not allowed")
        values = [self._number(arg) for arg in node.args]
        self.output.append(" ".join(str(value) for value in values) + "\n")

    def _number(self, node: ast.expr) -> Number:
        if isinstance(node, ast.Constant):
            # type() rather than isinstance(): bool is an int subclass and is not a number here.
            if type(node.value) not in (int, float):
                raise FolioRejected("only numeric literals are allowed")
            return _within_limit(node.value)
        if isinstance(node, ast.Name):
            if node.id not in self.names:
                raise FolioRejected(f"name {node.id!r} is not assigned")
            return self.names[node.id]
        if isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, ast.USub):
                raise FolioRejected(f"unary {type(node.op).__name__} is not allowed")
            return _within_limit(-self._number(node.operand))
        if isinstance(node, ast.BinOp):
            return self._binary(node)
        if isinstance(node, ast.Call):
            return self._call(node)
        raise FolioRejected(f"{type(node).__name__} is not allowed")

    def _binary(self, node: ast.BinOp) -> Number:
        op = _BINARY_OPS.get(type(node.op).__name__)
        if op is None:
            raise FolioRejected(f"operator {type(node.op).__name__} is not allowed")
        left, right = self._number(node.left), self._number(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > MAX_EXPONENT or abs(left) > MAX_POW_BASE):
            # Checked before computing: 9 ** 9 ** 9 would hang the process, not just exceed the limit.
            raise FolioRejected(f"** needs exponent <= {MAX_EXPONENT} and base <= {MAX_POW_BASE}")
        try:
            result = op(left, right)
        except ZeroDivisionError as error:
            raise FolioError("division by zero") from error
        except OverflowError as error:
            raise FolioRejected(f"result exceeds {MAX_RESULT}") from error
        if isinstance(result, complex):
            raise FolioError("result is not a real number")
        return _within_limit(result)

    def _call(self, node: ast.Call) -> Number:
        if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCTIONS:
            if _is_call_to(node, "print"):
                raise FolioRejected("print() can only be used as a statement")
            raise FolioRejected("only round(), min(), max(), abs() and print() calls are allowed")
        if node.keywords:
            raise FolioRejected(f"{node.func.id}() keyword arguments are not allowed")
        name = node.func.id
        args = [self._number(arg) for arg in node.args]
        if name == "abs" and len(args) != 1:
            raise FolioRejected("abs() takes one number")
        if name == "round" and not (len(args) == 1 or (len(args) == 2 and type(args[1]) is int)):
            raise FolioRejected("round() takes a number and optional integer digits")
        if name in ("min", "max") and len(args) < 2:
            raise FolioRejected(f"{name}() takes two or more numbers")
        return _within_limit(_FUNCTIONS[name](*args))


def _is_call_to(node: ast.expr, name: str) -> bool:
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == name


def _within_limit(value: Number) -> Number:
    if abs(value) > MAX_RESULT:
        raise FolioRejected(f"result exceeds {MAX_RESULT}")
    return value


def evaluate_arithmetic(python_code: str) -> str:
    """Stdout of python_code, computed from its AST. Never execs. Raises FolioRejected or FolioError."""
    if len(python_code) > MAX_CODE_CHARS:
        raise FolioRejected(f"code is longer than {MAX_CODE_CHARS} characters")
    try:
        tree = ast.parse(python_code, mode="exec")
    except SyntaxError as error:
        raise FolioRejected(f"syntax error: {error.msg}") from error
    node_count = sum(1 for _ in ast.walk(tree))
    if node_count > MAX_AST_NODES:
        raise FolioRejected(f"code has {node_count} syntax nodes, more than {MAX_AST_NODES}")
    return _ArithmeticEvaluator().run(tree)


def _run_local(python_code: str) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        stdout = evaluate_arithmetic(python_code)
    except FolioRejected as error:
        return {"status": "rejected", "reason": str(error)}
    except FolioError as error:
        return {"status": "error", "reason": str(error)}
    return {"stdout": stdout, "returncode": 0, "duration_s": round(time.perf_counter() - started, 4), "mode": "local"}


async def _run_remote(python_code: str, version: str) -> dict[str, Any]:
    # Imported here so local mode works without Sandbox access or credentials.
    import cwsandbox
    from cwsandbox import AuthStrategy, Sandbox

    # No environment_variables, secrets or mounts: the sandbox sees only the code.
    sandbox = Sandbox(
        auth=AuthStrategy.WANDB,
        container_image="python:3.11",
        max_lifetime_seconds=60,
        resources={"cpu": "1", "memory": "512Mi"},
        tags=["harbor-point", version],
    )
    try:
        # Async API: construct, then async with; never Sandbox.run() or .result() in an event loop.
        async with sandbox as running:
            started = time.perf_counter()
            result = await running.exec(["python", "-c", python_code], timeout_seconds=REMOTE_TIMEOUT_SECONDS)
            duration_s = round(time.perf_counter() - started, 4)
    except cwsandbox.SandboxTimeoutError:
        return {"status": "timeout", "reason": f"code ran longer than {REMOTE_TIMEOUT_SECONDS} s"}
    except cwsandbox.CWSandboxError as error:
        return {"status": "error", "reason": f"sandbox failed: {type(error).__name__}"}
    if result.returncode != 0:
        last_line = (result.stderr or "").strip().splitlines()[-1:] or [""]
        return {"status": "error", "reason": f"exit code {result.returncode}: {last_line[0]}"}
    return {"stdout": result.stdout, "returncode": result.returncode, "duration_s": duration_s, "mode": "remote"}


@weave.op(name="run_folio_code")
async def run_folio_code(question: str, python_code: str, mode: str, version: str) -> dict[str, Any]:
    # question isn't used here: it's a traced input, so the Weave span reads in plain words.
    if mode == "remote":
        return await _run_remote(python_code, version)
    return _run_local(python_code)


@function_tool(failure_error_function=tool_error_message)
async def folio_math(ctx: RunContextWrapper[GuestSession], question: str, python_code: str) -> dict:
    """Calculate bill splits, tips, multi-night totals, taxes and fees by running short Python.

    Get rates, fees and the tax rate from property_info_specialist first; never guess them.
    The code may use only numbers, + - * / // % **, parentheses, name = expression,
    round(), min(), max(), abs() and print(). No imports, strings, loops or attributes.

    Args:
        question: the calculation in plain words, for example "split $186.40 three ways with a 20% tip".
        python_code: Python that prints one number, for example "total = 186.40 * 1.20\\nprint(round(total / 3, 2))".
    """
    guest = ctx.context
    result = await run_folio_code(question, python_code, config.sandbox_mode(), guest.version)
    guest.events.append(
        {
            "system": "sandbox",
            "action": "folio_math",
            "args": {"question": question, "python_code": python_code},
            "result": result,
        }
    )
    return result
