import strawberry
from strawberry.experimental import pydantic

from core.enums import InputPortKind, ModelField
from kanne_server import scalars as quantities

from ..model import (
    InputPortInputModel,
    MechanismRefInputModel,
    ModelConfigInputModel,
    ModelTrainableInputModel,
)
from .biophysics import BoundsInput, IonInput, MechanismParamInput
from .cell import CellInput


@pydantic.input(
    MechanismRefInputModel,
    description="A mechanism the model pins: its name and definition hash.",
)
class MechanismRefInput:
    name: str = strawberry.field(
        description="The name compartments and params refer to."
    )
    hash: str = strawberry.field(description="The definition hash of the mechanism.")


@pydantic.input(
    InputPortInputModel, description="A place a waveform is played into the model."
)
class InputPortInput:
    id: strawberry.ID = strawberry.field(
        description="The unique identifier of the port within the model."
    )
    kind: InputPortKind = strawberry.field(
        default=InputPortKind.CURRENT, description="What the port injects."
    )
    cell: str = strawberry.field(description="The ID of the cell the port is on.")
    location: str = strawberry.field(description="The section the port is on.")
    position: float = strawberry.field(
        default=0.5, description="The position along the section, 0 to 1."
    )


@pydantic.input(
    ModelTrainableInputModel, description="A model-wide value a fit may change."
)
class ModelTrainableInput:
    field: ModelField = strawberry.field(description="Which value is trainable.")
    bounds: BoundsInput = strawberry.field(description="The range a fit keeps it in.")


@pydantic.input(
    ModelConfigInputModel, description="Input for the configuration of a model."
)
class ModelConfigInput:
    cells: list[CellInput] = strawberry.field(
        description="The list of cells in the model."
    )
    mechanisms: list[MechanismRefInput] | None = strawberry.field(
        default_factory=list,
        description="The mechanism definitions the model pins, by name. Every mechanism a compartment uses is one of them.",
    )
    inputs: list[InputPortInput] | None = strawberry.field(
        default_factory=list, description="Where stimuli are played into the model."
    )
    ions: list[IonInput] | None = strawberry.field(
        default_factory=list,
        description="Model-wide default ion settings (reversal potentials / concentrations). A compartment's own ions override these by ion name.",
    )
    mechanism_params: list[MechanismParamInput] | None = strawberry.field(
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
        description="Initial membrane potential."
    )
    temperature: quantities.Temperature = strawberry.field(
        description="Simulation bath temperature."
    )
    label: str | None = strawberry.field(
        default=None, description="An optional label for the model configuration."
    )
    trainables: list[ModelTrainableInput] = strawberry.field(
        default_factory=list,
        description="The model-wide values a fit may change: ra and cm (set ones, where a section has none of its own), temperature, v_init.",
    )
