import strawberry
from strawberry.experimental import pydantic

from core.enums import InputPortKind, ModelField
from kanne_server import scalars as quantities

from ..model import (
    InputPortModel,
    MechanismRefModel,
    ModelConfigModel,
    ModelTrainableModel,
)
from .biophysics import Bounds, Ion, MechanismParam
from .cell import Cell


@pydantic.type(
    MechanismRefModel,
    description="A mechanism the model pins, by name and definition hash.",
)
class MechanismRef:
    name: str
    hash: str


@pydantic.type(
    InputPortModel, description="A place a waveform is played into the model."
)
class InputPort:
    id: strawberry.ID
    kind: InputPortKind
    cell: str
    location: str
    position: float


@pydantic.type(ModelTrainableModel, description="A model-wide value a fit may change.")
class ModelTrainable:
    field: ModelField = strawberry.field(description="Which value is trainable.")
    bounds: Bounds = strawberry.field(description="The range a fit keeps it in.")


@pydantic.type(
    ModelConfigModel, description="Represents the configuration for the model."
)
class ModelConfig:
    cells: list[Cell] = strawberry.field(
        default_factory=list, description="The list of cells in the model."
    )
    mechanisms: list[MechanismRef] = strawberry.field(
        description="The mechanism definitions the model pins, by name."
    )
    inputs: list[InputPort] = strawberry.field(
        description="Where stimuli are played into the model."
    )
    ions: list[Ion] = strawberry.field(
        default_factory=list,
        description="Model-wide default ion settings (reversal potentials / concentrations). A compartment's own ions override these by ion name.",
    )
    mechanism_params: list[MechanismParam] = strawberry.field(
        default_factory=list,
        description="Mechanism parameters set for every instance of the mechanism in the model.",
    )
    ra: quantities.Resistivity | None = strawberry.field(
        default=None,
        description="Model-wide default axial resistivity (NEURON Ra). A section's own ra overrides this; unset falls back to NEURON's built-in 35.4 Ω·cm.",
    )
    cm: quantities.SpecificCapacitance | None = strawberry.field(
        default=None,
        description="Model-wide default specific membrane capacitance (NEURON cm). A section's own cm overrides this; unset falls back to NEURON's built-in 1 µF/cm².",
    )
    v_init: quantities.ElectricPotential = strawberry.field(
        description="Initial membrane potential"
    )
    temperature: quantities.Temperature = strawberry.field(
        description="Simulation bath temperature"
    )
    label: str | None = strawberry.field(
        description="An optional label for the model configuration."
    )
    trainables: list[ModelTrainable] = strawberry.field(
        default_factory=list, description="The model-wide values a fit may change."
    )
