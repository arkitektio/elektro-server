from pydantic import BaseModel, Field

from core import enums
from kanne_server import quantities as pq

from .biophysics import BoundsModel, IonModel, MechanismParamModel
from .cell import CellModel


class ModelTrainableModel(BaseModel):
    """A model-wide value a fit may change."""

    field: enums.ModelField = Field(description="Which value is trainable.")
    bounds: BoundsModel = Field(description="The range a fit keeps it in.")


class MechanismRefModel(BaseModel):
    """A mechanism the model pins: the name its compartments use, and the exact definition."""

    name: str = Field(description="The name compartments and params refer to.")
    hash: str = Field(description="The definition hash of the mechanism.")


class InputPortModel(BaseModel):
    """A place a waveform is played into."""

    id: str = Field(description="The unique identifier of the port within the model.")
    kind: enums.InputPortKind = Field(
        default=enums.InputPortKind.CURRENT, description="What the port injects."
    )
    cell: str = Field(description="The ID of the cell the port is on.")
    location: str = Field(description="The section the port is on.")
    position: float = Field(
        default=0.5, description="The position along the section, 0 to 1."
    )


class ModelConfigModel(BaseModel):
    """Configuration for a model."""

    cells: list[CellModel] = Field(
        default_factory=list, description="The list of cells in the model."
    )
    mechanisms: list[MechanismRefModel] = Field(
        default_factory=list,
        description="The mechanism definitions the model pins, by name.",
    )
    inputs: list[InputPortModel] = Field(
        default_factory=list, description="Where stimuli are played into the model."
    )
    ions: list[IonModel] = Field(
        default_factory=list,
        description="Model-wide default ion settings (reversal potentials / concentrations). A compartment's own ions override these by ion name.",
    )
    mechanism_params: list[MechanismParamModel] = Field(
        default_factory=list,
        description="Mechanism parameters set for every instance of the mechanism in the model.",
    )
    ra: pq.Resistivity | None = Field(
        default=None,
        description="Model-wide default axial resistivity (NEURON Ra). A section's own ra overrides this; unset falls back to NEURON's built-in 35.4 Ω·cm.",
    )
    cm: pq.SpecificCapacitance | None = Field(
        default=None,
        description="Model-wide default specific membrane capacitance (NEURON cm). A section's own cm overrides this; unset falls back to NEURON's built-in 1 µF/cm².",
    )
    v_init: pq.ElectricPotential = Field(
        default=-67_000_000_000_000, description="Initial membrane potential."
    )  # -67 mV
    temperature: pq.Temperature = Field(
        default=309_150_000_000, description="Simulation bath temperature."
    )  # 36 °C
    label: str | None = Field(
        default=None, description="An optional label for the model configuration."
    )
    trainables: list[ModelTrainableModel] = Field(
        default_factory=list, description="The model-wide values a fit may change."
    )
