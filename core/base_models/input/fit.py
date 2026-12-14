from pydantic import Field, model_validator

from core import enums

from .base import BaseConfig
from .biophysics import BoundsInputModel

#: Per kind, the target fields it needs; ``end`` and a model-wide ion's place are optional.
_NEEDS: dict[enums.FitTargetKind, set[str]] = {
    enums.FitTargetKind.SECTION_PARAM: {"cell", "compartment", "mechanism", "param"},
    enums.FitTargetKind.MECHANISM_PARAM: {"mechanism", "param"},
    enums.FitTargetKind.SECTION: {"cell", "section", "section_field"},
    enums.FitTargetKind.MODEL: {"model_field"},
    enums.FitTargetKind.ION: {"ion", "ion_field"},
}
_MAY: dict[enums.FitTargetKind, set[str]] = {
    enums.FitTargetKind.SECTION_PARAM: {"end"},
    enums.FitTargetKind.ION: {"cell", "compartment"},
}
_TARGET = (
    "cell",
    "compartment",
    "mechanism",
    "param",
    "end",
    "section",
    "section_field",
    "model_field",
    "ion",
    "ion_field",
)


class FreeValueInputModel(BaseConfig):
    """One config value a fit may change, and the bounds it keeps it in."""

    kind: enums.FitTargetKind = Field(description="Which kind of value it is.")
    cell: str | None = Field(default=None, description="The cell.")
    compartment: str | None = Field(default=None, description="The compartment.")
    mechanism: str | None = Field(default=None, description="The mechanism.")
    param: str | None = Field(default=None, description="The mechanism's parameter.")
    end: enums.LinearEnd | None = Field(
        default=None, description="The end of a linear distribution; required for one."
    )
    section: str | None = Field(default=None, description="The section.")
    section_field: enums.SectionField | None = Field(
        default=None, description="Which value of the section."
    )
    model_field: enums.ModelField | None = Field(
        default=None, description="Which model-wide value."
    )
    ion: str | None = Field(default=None, description="The ion species.")
    ion_field: enums.IonField | None = Field(
        default=None, description="Which value of the ion."
    )
    bounds: BoundsInputModel = Field(description="The range a fit keeps it in.")

    @model_validator(mode="after")
    def check_shape(self) -> "FreeValueInputModel":
        kind = enums.FitTargetKind(self.kind)
        needs, may = _NEEDS[kind], _MAY.get(kind, set())
        missing = sorted(f for f in needs if getattr(self, f) is None)
        if missing:
            raise ValueError(f"A {kind.value} free value needs {', '.join(missing)}.")
        extra = sorted(
            f for f in _TARGET if f not in needs | may and getattr(self, f) is not None
        )
        if extra:
            raise ValueError(f"A {kind.value} free value takes no {', '.join(extra)}.")
        if kind == enums.FitTargetKind.ION and (self.cell is None) != (
            self.compartment is None
        ):
            raise ValueError("A compartment's ion needs both cell and compartment.")
        return self

    def target(self) -> tuple[str | None, ...]:
        """What it names, to find one named twice."""
        return (self.kind, *(getattr(self, f) for f in _TARGET))
