"""请求体模型。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


def _clean_terminal(v: str) -> str:
    v = v.strip()
    if not v:
        raise ValueError("端子名不能为空")
    return v


class GroupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100, description="端子组名，如 L（火线）")
    terminals: list[str] = Field(min_length=1, description="按图应相通的端子清单")

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, v: str) -> str:
        return _clean_terminal(v)

    @field_validator("terminals")
    @classmethod
    def terminals_clean(cls, v: list[str]) -> list[str]:
        terminals = [_clean_terminal(t) for t in v]
        if len(set(terminals)) != len(terminals):
            raise ValueError("组内端子重复")
        return terminals


class ReadingCreate(BaseModel):
    terminal_a: str = Field(description="端子甲")
    terminal_b: str = Field(description="端子乙")
    result: Literal["connected", "disconnected"] = Field(
        description="connected=实测相通；disconnected=实测断开"
    )
    note: str | None = Field(default=None, description="备注（仪表、测量人等）")

    @field_validator("terminal_a", "terminal_b")
    @classmethod
    def terminal_not_blank(cls, v: str) -> str:
        return _clean_terminal(v)

    @model_validator(mode="after")
    def terminals_distinct(self):
        if self.terminal_a == self.terminal_b:
            raise ValueError("两端子不能相同")
        return self
