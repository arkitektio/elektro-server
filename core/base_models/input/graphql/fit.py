import strawberry
from strawberry.experimental import pydantic

from core import enums

from ..fit import FreeValueInputModel
from .biophysics import BoundsInput


@pydantic.input(
    FreeValueInputModel,
    description="One config value a fit may change: `kind` says which fields name it",
)
class FreeValueInput:
    kind: enums.FitTargetKind = strawberry.field(
        description="Which kind of value it is"
    )
    bounds: BoundsInput = strawberry.field(description="The range a fit keeps it in")
    cell: str | None = strawberry.field(default=None, description="The cell")
    compartment: str | None = strawberry.field(
        default=None, description="The compartment"
    )
    mechanism: str | None = strawberry.field(default=None, description="The mechanism")
    param: str | None = strawberry.field(
        default=None, description="The mechanism's parameter"
    )
    end: enums.LinearEnd | None = strawberry.field(
        default=None, description="The end of a linear distribution; required for one"
    )
    section: str | None = strawberry.field(default=None, description="The section")
    section_field: enums.SectionField | None = strawberry.field(
        default=None, description="Which value of the section"
    )
    model_field: enums.ModelField | None = strawberry.field(
        default=None, description="Which model-wide value"
    )
    ion: str | None = strawberry.field(default=None, description="The ion species")
    ion_field: enums.IonField | None = strawberry.field(
        default=None, description="Which value of the ion"
    )
