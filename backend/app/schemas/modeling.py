from typing import Literal

from pydantic import BaseModel, Field, model_validator


class TableRef(BaseModel):
    dataset_id: int = Field(gt=0)
    table_name: str = Field(min_length=1, max_length=120)


class TableSelection(BaseModel):
    tables: list[TableRef] = Field(min_length=2)
    primary: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def check_tables(self):
        if self.primary >= len(self.tables):
            raise ValueError("主表不在所选数据表中")
        if len({(t.dataset_id, t.table_name) for t in self.tables}) != len(self.tables):
            raise ValueError("请勿重复选择同一张数据表")
        return self


class JoinRule(BaseModel):
    left: int = Field(ge=0)
    right: int = Field(ge=0)
    left_key: str
    right_key: str
    kind: Literal["left", "inner"] = "left"
    strategy: Literal["auto", "first", "latest", "sum", "avg", "detail"] = "auto"
    order_by: str = ""
    aggregate_columns: list[str] = Field(default_factory=list)


class CleaningRules(BaseModel):
    trim: bool = False
    deduplicate: bool = False
    drop_empty_keys: bool = False
    fill_text: bool = False
    fill_numeric: bool = False


class OutputColumn(BaseModel):
    table: int = Field(ge=0)
    column: str
    description: str | None = Field(default=None, max_length=500)


class DerivedColumn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    kind: Literal["month", "formula"]
    expression: str = Field(min_length=1, max_length=250)
    description: str = Field(default="", max_length=500)


class ModelingConfig(TableSelection):
    mode: Literal["dwd", "union"] = "dwd"
    joins: list[JoinRule] = Field(min_length=1)
    cleaning: CleaningRules | None = None
    columns: list[OutputColumn] | None = None
    derived: list[DerivedColumn] = Field(default_factory=list, max_length=20)
    grain: str = Field(default="", max_length=500)


class BuildRequest(ModelingConfig):
    name: str = Field(min_length=1, max_length=120)
    confirmed: bool = False
