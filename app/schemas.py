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


# ---------- 转接板排线 ----------


class TestPointCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100, description="测孔名，如 TP1")
    group: str = Field(min_length=1, max_length=100, description="该测孔要测的端子组名")

    @field_validator("name", "group")
    @classmethod
    def not_blank(cls, v: str) -> str:
        return _clean_terminal(v)


class RelayHolesCreate(BaseModel):
    names: list[str] = Field(min_length=1, description="中转孔名清单")

    @field_validator("names")
    @classmethod
    def names_clean(cls, v: list[str]) -> list[str]:
        names = [_clean_terminal(n) for n in v]
        if len(set(names)) != len(names):
            raise ValueError("中转孔名重复")
        return names


class PairIn(BaseModel):
    hole_a: str = Field(description="孔甲（测孔/中转孔/线束针）")
    hole_b: str = Field(description="孔乙（测孔/中转孔/线束针）")

    @field_validator("hole_a", "hole_b")
    @classmethod
    def hole_not_blank(cls, v: str) -> str:
        return _clean_terminal(v)

    @model_validator(mode="after")
    def holes_distinct(self):
        if self.hole_a == self.hole_b:
            raise ValueError("孔对两端不能相同")
        return self


class JumperPairIn(PairIn):
    in_stock: bool = Field(default=False, description="是否已有成品跳线（免现压）")


def _unique_pairs(v: list[PairIn]) -> list[PairIn]:
    seen = set()
    for p in v:
        k = tuple(sorted((p.hole_a, p.hole_b)))
        if k in seen:
            raise ValueError(f"孔对重复: {list(k)}")
        seen.add(k)
    return v


class JumpersRegister(BaseModel):
    pairs: list[JumperPairIn] = Field(min_length=1, description="跳线能接的孔对")

    @field_validator("pairs")
    @classmethod
    def pairs_unique(cls, v: list[JumperPairIn]) -> list[JumperPairIn]:
        return _unique_pairs(v)


class CrimpReportCreate(BaseModel):
    pairs: list[PairIn] = Field(min_length=1, description="现场已压接的跳线孔对")

    @field_validator("pairs")
    @classmethod
    def pairs_unique(cls, v: list[PairIn]) -> list[PairIn]:
        return _unique_pairs(v)
