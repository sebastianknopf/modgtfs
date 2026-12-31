"""Safe evaluation of the Python expressions in values like "DE-{stop_name[:-5]}".

Expressions are never passed to eval. Their syntax tree is translated into functions, and anything not
explicitly allowed here is rejected.
"""
import ast
import math
import operator
from collections.abc import Callable, Iterator, Mapping
from decimal import Decimal
from typing import Any

# limits which prevent expressions from exhausting memory or time
MAXIMUM_EXPRESSION_LENGTH = 500
MAXIMUM_TEXT_LENGTH = 100_000
MAXIMUM_NUMBER_BITS = 1_000
MAXIMUM_ROUND_DIGITS = 20

# methods which can be called on texts, format and format_map would give access to Python internals
TEXT_METHODS = frozenset({
    "capitalize", "casefold", "center", "count", "endswith", "find", "index", "isalnum", "isalpha", "isdigit",
    "islower", "isnumeric", "isspace", "istitle", "isupper", "join", "ljust", "lower", "lstrip", "partition",
    "removeprefix", "removesuffix", "replace", "rfind", "rindex", "rjust", "rpartition", "rsplit", "rstrip",
    "split", "splitlines", "startswith", "strip", "swapcase", "title", "upper", "zfill",
})

Evaluate = Callable[[Mapping[str, str]], Any]


def _check_length(length: int) -> None:
    if length > MAXIMUM_TEXT_LENGTH:
        raise ValueError(f"texts are limited to {MAXIMUM_TEXT_LENGTH} characters")


def _number(value: Any) -> int | float:
    if not isinstance(value, (int, float)):
        raise ValueError(f"arithmetic needs numbers, convert {value!r} with int() or float()")

    return value


def _limited(number: int | float) -> int | float:
    if isinstance(number, int) and number.bit_length() > MAXIMUM_NUMBER_BITS:
        raise ValueError("number is too large")

    return number


def _arithmetic(operation: Callable) -> Callable[[Any, Any], Any]:
    # only numbers, so that % cannot format texts and * cannot repeat them
    return lambda left, right: _limited(operation(_number(left), _number(right)))


def _add(left: Any, right: Any) -> Any:
    if isinstance(left, str) and isinstance(right, str):
        _check_length(len(left) + len(right))
        return left + right

    return _limited(_number(left) + _number(right))


def _round(value: Any, digits: int | None = None) -> int | float:
    if digits is not None and abs(digits) > MAXIMUM_ROUND_DIGITS:
        raise ValueError(f"round is limited to {MAXIMUM_ROUND_DIGITS} digits")

    return round(value, digits)


def _str(value: Any) -> str:
    # the representation of nested lists escapes itself again on each level and would grow exponentially
    if not isinstance(value, (str, int, float)):
        raise ValueError(f"str can only convert texts and numbers, not {value!r}")

    return str(value)


BINARY_OPERATORS = {
    ast.Add: _add,
    ast.Sub: _arithmetic(operator.sub),
    ast.Mult: _arithmetic(operator.mul),
    ast.Div: _arithmetic(operator.truediv),
    ast.FloorDiv: _arithmetic(operator.floordiv),
    ast.Mod: _arithmetic(operator.mod),
}

UNARY_OPERATORS = {
    ast.UAdd: lambda value: +_number(value),
    ast.USub: lambda value: -_number(value),
    ast.Not: operator.not_,
}

COMPARISONS = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda item, container: item in container,
    ast.NotIn: lambda item, container: item not in container,
}

FUNCTIONS = {
    "abs": abs, "float": float, "int": int, "len": len, "max": max, "min": min, "round": _round, "str": _str,
}


def _call_method(target: Any, name: str, arguments: list) -> Any:
    if not isinstance(target, str):
        raise ValueError(f"{name} can only be called on texts")

    # check the length of results which can be much longer than their input before creating them
    if name == "replace" and len(arguments) >= 2:
        old, new = arguments[:2]
        _check_length(len(target) + target.count(old) * (len(new) - len(old)))
    elif name == "join" and arguments:
        parts = arguments[0]
        if not isinstance(parts, (list, tuple)):
            raise ValueError("join needs a list of texts")
        
        _check_length(sum(len(part) for part in parts) + len(target) * len(parts))
    elif name in ("center", "ljust", "rjust", "zfill") and arguments:
        _check_length(arguments[0])

    result = getattr(target, name)(*arguments)
    
    if isinstance(result, str):
        _check_length(len(result))

    return result


def _compile(node: ast.expr, names: dict[str, None]) -> Evaluate:
    """Translate a syntax tree into a function of a row, collecting the names of the used columns."""
    def compile_all(nodes: list[ast.expr]) -> list[Evaluate]:
        return [_compile(child, names) for child in nodes]

    match node:
        case ast.Constant(value=constant) if type(constant) in (str, int, float, bool):
            return lambda row: constant
        case ast.Name(id=name):
            names[name] = None
            return lambda row: row[name]
        case ast.BinOp(left=left, op=op, right=right) if type(op) in BINARY_OPERATORS:
            combine, first, second = BINARY_OPERATORS[type(op)], _compile(left, names), _compile(right, names)
            return lambda row: combine(first(row), second(row))
        case ast.UnaryOp(op=op, operand=operand) if type(op) in UNARY_OPERATORS:
            apply, value = UNARY_OPERATORS[type(op)], _compile(operand, names)
            return lambda row: apply(value(row))
        case ast.BoolOp(op=op, values=values):
            operands, stop_at = compile_all(values), isinstance(op, ast.Or)

            def boolean(row):
                for operand in operands:
                    result = operand(row)
                    if bool(result) is stop_at:
                        break

                return result

            return boolean
        case ast.Compare(left=left, ops=ops, comparators=comparators) if all(type(op) in COMPARISONS for op in ops):
            first, others = _compile(left, names), compile_all(comparators)

            def compare(row):
                value = first(row)
                for op, other in zip(ops, others):
                    next_value = other(row)
                    if not COMPARISONS[type(op)](value, next_value):
                        return False
                    
                    value = next_value

                return True

            return compare
        case ast.IfExp(test=test, body=body, orelse=orelse):
            condition, then, otherwise = compile_all([test, body, orelse])
            return lambda row: then(row) if condition(row) else otherwise(row)
        case ast.Tuple(elts=elements) | ast.List(elts=elements):
            items = compile_all(elements)
            return lambda row: [item(row) for item in items]
        case ast.Subscript(value=target, slice=ast.Slice(lower=lower, upper=upper, step=step)):
            value = _compile(target, names)
            bounds = [_compile(bound, names) if bound else lambda row: None for bound in (lower, upper, step)]
            return lambda row: value(row)[slice(*(bound(row) for bound in bounds))]
        case ast.Subscript(value=target, slice=index):
            value, position = compile_all([target, index])
            return lambda row: value(row)[position(row)]
        case ast.Call(func=ast.Name(id=name), args=args, keywords=[]) if name in FUNCTIONS:
            function, arguments = FUNCTIONS[name], compile_all(args)
            return lambda row: function(*(argument(row) for argument in arguments))
        case ast.Call(func=ast.Attribute(value=target, attr=name), args=args, keywords=[]) if name in TEXT_METHODS:
            value, arguments = _compile(target, names), compile_all(args)
            return lambda row: _call_method(value(row), name, [argument(row) for argument in arguments])
        case _:
            raise ValueError(f"{ast.unparse(node)} is not allowed")


def _closing_brace(text: str, start: int) -> int:
    """Position of the brace closing the expression opened at start, skipping braces in texts and brackets."""
    quote, depth, index = "", 0, start + 1
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\":
                index += 1
            elif char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            if not depth:
                return index
            
            depth -= 1
        
        index += 1

    raise ValueError(f"missing '}}' in value {text!r}, write '{{{{' for a literal brace")


def _split(text: str) -> Iterator[tuple[bool, str]]:
    """Parts of a template, being either an expression or literal text."""
    literal, index = "", 0
    while index < len(text):
        char = text[index]
        if char in "{}" and text[index + 1:index + 2] == char:
            literal += char
            index += 2
        elif char == "{":
            end = _closing_brace(text, index)
            yield False, literal
            yield True, text[index + 1:end].strip()
            literal, index = "", end + 1
        elif char == "}":
            raise ValueError(f"single '}}' in value {text!r}, write '}}}}' for a literal brace")
        else:
            literal += char
            index += 1

    yield False, literal


def _as_text(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(f"the result needs to be a text or a number, not {value!r}")
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"the result is not a finite number: {value}")
        
        # never use the scientific notation
        return format(Decimal(repr(value)), "f")

    return str(value)


class Template:
    """A value which may contain expressions in braces, referring to the columns of a row by their names."""

    def __init__(self, text: str) -> None:
        """Parse the value, raising ValueError if it contains an invalid or not allowed expression."""
        self.text = text
        names: dict[str, None] = {}
        self._parts: list[str | tuple[str, Evaluate]] = []
        for is_expression, part in _split(text):
            if not is_expression:
                self._parts.append(part)
                continue

            if len(part) > MAXIMUM_EXPRESSION_LENGTH:
                raise ValueError(f"expressions are limited to {MAXIMUM_EXPRESSION_LENGTH} characters")
            try:
                self._parts.append((part, _compile(ast.parse(part, mode="eval").body, names)))
            except (SyntaxError, ValueError, RecursionError) as exc:
                raise ValueError(f"invalid expression {{{part}}}: {exc}") from exc

        self.names = tuple(names)
        self.is_literal = all(isinstance(part, str) for part in self._parts)

    def render(self, row: Mapping[str, str]) -> str:
        """The value for a row, which needs to provide all columns in names."""
        results = []
        for part in self._parts:
            if isinstance(part, str):
                results.append(part)
                continue

            source, evaluate = part
            try:
                results.append(_as_text(evaluate(row)))
            except (ValueError, TypeError, IndexError, ArithmeticError) as exc:
                used = {name: row[name] for name in self.names}
                raise ValueError(f"expression {{{source}}} failed for {used}: {exc}") from exc

        _check_length(sum(len(result) for result in results))

        return "".join(results)
