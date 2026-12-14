import strawberry
from strawberry.experimental import pydantic

from core import enums

from ..fit import FreeValueModel
from .biophysics import Bounds


@pydantic.type(FreeValueModel, description="One config value a fit may change")
class FreeValue:
    kind: enums.FitTargetKind
    bounds: Bounds
    cell: str | None = strawberry.field(default=None)
    compartment: str | None = strawberry.field(default=None)
    mechanism: str | None = strawberry.field(default=None)
    param: str | None = strawberry.field(default=None)
    end: enums.LinearEnd | None = strawberry.field(default=None)
    section: str | None = strawberry.field(default=None)
    section_field: enums.SectionField | None = strawberry.field(default=None)
    model_field: enums.ModelField | None = strawberry.field(default=None)
    ion: str | None = strawberry.field(default=None)
    ion_field: enums.IonField | None = strawberry.field(default=None)
