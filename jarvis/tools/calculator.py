"""Обчислення без помилок: модель рахує в умі неточно."""

import ast
import math
import operator

from pydantic import Field

from jarvis.executor import Tool, ToolArgs, ToolError
from jarvis.text import number

_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_LIMIT = 1e15


def calculate(expression: str) -> float:
    """Лише числа, дужки, дії та sqrt; жодного коду Python."""
    text = expression.replace("^", "**").replace("×", "*").replace("÷", "/").replace(",", ".")
    try:
        value = _value(ast.parse(text.strip(), mode="eval").body)
    except ZeroDivisionError as error:
        raise ToolError("На нуль ділити не можна.") from error
    except (SyntaxError, ValueError, TypeError, OverflowError, RecursionError) as error:
        raise ToolError(f"Не вдалося обчислити: {expression}") from error
    return value


def _value(node: ast.AST) -> float:
    match node:
        case ast.Constant(value=int() | float() as value) if not isinstance(value, bool):
            result = value
        case ast.BinOp(left, op, right) if type(op) in _BINARY:
            first, second = _value(left), _value(right)
            if isinstance(op, ast.Pow) and abs(second) > 100:
                raise ValueError("завеликий степінь")
            result = _BINARY[type(op)](first, second)
        case ast.UnaryOp(op, operand) if type(op) in _UNARY:
            result = _UNARY[type(op)](_value(operand))
        case ast.Call(ast.Name("sqrt"), [argument], []):
            result = math.sqrt(_value(argument))
        case _:
            raise ValueError("недозволений вираз")
    if isinstance(result, complex) or abs(result) > _LIMIT:
        raise ValueError("завелике число")
    return result


class CalculateArgs(ToolArgs):
    expression: str = Field(
        min_length=1, max_length=200, description="Вираз, наприклад (120 + 80) * 0.15"
    )


def calculate_tool() -> Tool:
    async def run(args: CalculateArgs) -> str:
        return f"Результат: {number(calculate(args.expression), 6)}"

    return Tool(
        name="calculate",
        title="Калькулятор",
        description="Точно обчислює арифметичний вираз, зокрема відсотки.",
        args=CalculateArgs,
        run=run,
    )
