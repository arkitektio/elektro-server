from pydantic import BaseModel, Field

from core import enums

from .biophysics import BoundsModel


class FreeValueModel(BaseModel):
    """One config value a fit may change, and the bounds it keeps it in."""

    kind: enums.FitTargetKind = Field(description="Which kind of value it is.")
    cell: str | None = Field(default=None, description="The cell.")
    compartment: str | None = Field(default=None, description="The compartment.")
    mechanism: str | None = Field(default=None, description="The mechanism.")
    param: str | None = Field(default=None, description="The mechanism's parameter.")
    end: enums.LinearEnd | None = Field(
        default=None, description="The end of a linear distribution."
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
    bounds: BoundsModel = Field(description="The range a fit keeps it in.")
