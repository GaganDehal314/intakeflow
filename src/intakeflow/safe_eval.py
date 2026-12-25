"""Evaluate the small expression language used by `expression` rules.

Looks like Python, but only a whitelist of syntax is allowed: values,
comparisons, arithmetic, boolean logic, comprehensions, and a fixed set of
functions and read-only methods. There is no way to reach attributes, imports
or the interpreter, so a rule can never run code on the server.
"""

from __future__ import annotations

import ast
import operator
from functools import lru_cache
from typing import Any

from .check_digits import check_digit

FUNCTIONS = {"abs": abs, "min": min, "max": max, "sum": sum, "len": len, "round": round, "float": float,
             "int": int, "str": str, "bool": bool, "any": any, "all": all, "sorted": sorted, "list": list,
             "set": set, "digits": lambda v: "".join(c for c in str(v or "") if c.isdigit()),
             "check_digit": check_digit}
METHODS = {
    dict: {"get", "values", "keys", "items"},
    str: {"strip", "lower", "upper", "startswith", "endswith", "split", "isdigit"},
}
_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
_CMP = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
        ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Is: operator.is_, ast.IsNot: operator.is_not,
        ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}
_UNARY = {ast.Not: operator.not_, ast.USub: operator.neg, ast.UAdd: operator.pos}
_ALLOWED = (ast.Expression, ast.Constant, ast.Name, ast.Load, ast.Store, ast.BoolOp, ast.And, ast.Or, ast.BinOp,
            ast.UnaryOp, ast.Compare, ast.IfExp, ast.Call, ast.Attribute, ast.Subscript, ast.Slice, ast.List, ast.Tuple,
            ast.Set, ast.Dict, ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.comprehension,
            *_BIN, *_CMP, *_UNARY)


@lru_cache(maxsize=512)
def check_expression(source: str) -> ast.expr:
    """Parse and vet an expression. Raises ValueError naming what is not allowed."""
    try:
        tree = ast.parse(source.strip(), mode="eval")
    except SyntaxError as e:
        raise ValueError(f"expression is not valid: {e.msg}") from e
    method_calls = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED):
            raise ValueError(f"{type(node).__name__} is not allowed in an expression")
        if isinstance(node, ast.Attribute):
            if id(node) not in method_calls or not any(node.attr in m for m in METHODS.values()):
                raise ValueError(f".{node.attr} is not allowed in an expression; use .get('{node.attr}')")
        if isinstance(node, ast.Call):
            if node.keywords:
                raise ValueError("named arguments are not allowed in an expression")
            if isinstance(node.func, ast.Name) and node.func.id not in FUNCTIONS:
                raise ValueError(f"{node.func.id}() is not allowed in an expression")
            if not isinstance(node.func, (ast.Name, ast.Attribute)):
                raise ValueError("only named functions can be called in an expression")
    return tree.body


def safe_eval(source: str, env: dict[str, Any]) -> Any:
    return _ev(check_expression(source), env)


def _ev(n: ast.AST, env: dict[str, Any]) -> Any:  # noqa: C901 - one branch per syntax node
    if isinstance(n, ast.Constant):
        return n.value
    if isinstance(n, ast.Name):
        if n.id in env:
            return env[n.id]
        raise NameError(f"unknown name {n.id!r}")
    if isinstance(n, ast.BoolOp):
        v: Any = None
        for part in n.values:
            v = _ev(part, env)
            if isinstance(n.op, ast.And) != bool(v):
                return v
        return v
    if isinstance(n, ast.UnaryOp):
        return _UNARY[type(n.op)](_ev(n.operand, env))
    if isinstance(n, ast.BinOp):
        a, b = _ev(n.left, env), _ev(n.right, env)
        if isinstance(n.op, (ast.Mult, ast.Mod)) and not all(isinstance(x, (int, float)) for x in (a, b)):
            raise TypeError("* and % work on numbers only")
        return _BIN[type(n.op)](a, b)
    if isinstance(n, ast.Compare):
        left = _ev(n.left, env)
        for op, right_n in zip(n.ops, n.comparators):
            right = _ev(right_n, env)
            if not _CMP[type(op)](left, right):
                return False
            left = right
        return True
    if isinstance(n, ast.IfExp):
        return _ev(n.body if _ev(n.test, env) else n.orelse, env)
    if isinstance(n, ast.Subscript):
        return _ev(n.value, env)[_ev(n.slice, env)]
    if isinstance(n, ast.Slice):
        return slice(*(None if x is None else _ev(x, env) for x in (n.lower, n.upper, n.step)))
    if isinstance(n, (ast.List, ast.Tuple, ast.Set)):
        vals = [_ev(e, env) for e in n.elts]
        return vals if isinstance(n, ast.List) else tuple(vals) if isinstance(n, ast.Tuple) else set(vals)
    if isinstance(n, ast.Dict):
        return {_ev(k, env): _ev(v, env) for k, v in zip(n.keys, n.values) if k is not None}
    if isinstance(n, (ast.GeneratorExp, ast.ListComp, ast.SetComp)):
        out: list[Any] = []
        _loop(n.generators, 0, dict(env), n.elt, out)
        return set(out) if isinstance(n, ast.SetComp) else out
    if isinstance(n, ast.Call):
        args = [_ev(a, env) for a in n.args]
        if isinstance(n.func, ast.Name):
            return FUNCTIONS[n.func.id](*args)
        assert isinstance(n.func, ast.Attribute)
        obj = _ev(n.func.value, env)
        for kind, names in METHODS.items():
            if isinstance(obj, kind) and n.func.attr in names:
                return getattr(obj, n.func.attr)(*args)
        raise TypeError(f"{type(obj).__name__} has no .{n.func.attr}() in expressions")
    raise ValueError(f"{type(n).__name__} is not allowed in an expression")


def _loop(gens: list[ast.comprehension], i: int, env: dict[str, Any], elt: ast.expr, out: list[Any]) -> None:
    if i == len(gens):
        out.append(_ev(elt, env))
        return
    for item in _ev(gens[i].iter, env):
        _bind(gens[i].target, item, env)
        if all(_ev(c, env) for c in gens[i].ifs):
            _loop(gens, i + 1, env, elt, out)


def _bind(target: ast.AST, value: Any, env: dict[str, Any]) -> None:
    if isinstance(target, ast.Name):
        env[target.id] = value
    elif isinstance(target, (ast.Tuple, ast.List)):
        for t, v in zip(target.elts, value):
            _bind(t, v, env)
    else:
        raise ValueError("unsupported loop target")
