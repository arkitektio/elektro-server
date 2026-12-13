import uuid

import strawberry
from strawberry.experimental import pydantic

from core import scalars
from core.enums import BoundsTransform, DistributionKind, IonField, IonStyle
from kanne_server import scalars as quantities

from ..biophysics import (
    BiophysicsInputModel,
    BoundsInputModel,
    CompartmentInputModel,
    DistributionInputModel,
    IonInputModel,
    IonTrainableInputModel,
    MechanismParamInputModel,
    SectionParamMapInputModel,
)


@pydantic.input(
    DistributionInputModel,
    description="Input for how a section parameter is distributed along a section (NEURON range variable). Supply the fields matching the chosen kind: 'uniform' -> value; 'linear' -> proximal_value & distal_value; 'expression' -> expression.",
)
class DistributionInput:
    kind: DistributionKind = strawberry.field(
        default=DistributionKind.UNIFORM,
        description="The kind of spatial distribution.",
    )
    value: quantities.GenericQuantity | None = strawberry.field(
        default=None,
        description="The uniform value applied to every segment (required for 'uniform'). A unit-bearing quantity, e.g. '0.12 S/cm2'.",
    )
    proximal_value: quantities.GenericQuantity | None = strawberry.field(
        default=None,
        description="The value at path distance 0 (required for 'linear'). A unit-bearing quantity.",
    )
    distal_value: quantities.GenericQuantity | None = strawberry.field(
        default=None,
        description="The value at the most distal segment (required for 'linear'). A unit-bearing quantity.",
    )
    expression: str | None = strawberry.field(
        default=None,
        description="An expression in `x` (normalized position) and `d` (path distance) (required for 'expression').",
    )


@pydantic.input(
    BoundsInputModel, description="The range a trainable parameter is fitted in."
)
class BoundsInput:
    lower: quantities.GenericQuantity = strawberry.field(description="The lower bound.")
    upper: quantities.GenericQuantity = strawberry.field(description="The upper bound.")
    transform: BoundsTransform = strawberry.field(
        default=BoundsTransform.LOG,
        description="The space the parameter is optimized in. LOG needs lower > 0.",
    )


@pydantic.input(
    SectionParamMapInputModel,
    description="Input for a section parameter mapping of a biophysics model. (this will be set on the mechanisms of the compartments of the model)",
)
class SectionParamMapInput:
    param: str = strawberry.field(description="The name of the parameter to set.")
    mechanism: str = strawberry.field(description="The governing mechanism")
    distribution: DistributionInput = strawberry.field(
        description="How the parameter is distributed along the section (uniform by default)."
    )
    description: str | None = strawberry.field(
        default=None, description="Description of the parameter"
    )
    trainable: bool = strawberry.field(
        default=False,
        description="Whether a fit may change this parameter (a linear one: both ends, within the same bounds).",
    )
    bounds: BoundsInput | None = strawberry.field(
        default=None,
        description="The range a fit keeps it in. Required when trainable.",
    )


@pydantic.input(
    MechanismParamInputModel,
    description="A mechanism parameter set for every instance of the mechanism in the model.",
)
class MechanismParamInput:
    mechanism: str = strawberry.field(
        description="The mechanism that owns the parameter."
    )
    param: str = strawberry.field(description="The name of the parameter.")
    value: quantities.GenericQuantity = strawberry.field(
        description="The value, as a unit-bearing quantity (e.g. '2 dimensionless', '10 mV')."
    )
    description: str | None = strawberry.field(
        default=None, description="Description of the parameter"
    )
    trainable: bool = strawberry.field(
        default=False,
        description="Whether a fit may change it (where no compartment sets it itself).",
    )
    bounds: BoundsInput | None = strawberry.field(
        default=None,
        description="The range a fit keeps it in. Required when trainable.",
    )


@pydantic.input(IonTrainableInputModel, description="An ion value a fit may change.")
class IonTrainableInput:
    field: IonField = strawberry.field(description="Which value is trainable.")
    bounds: BoundsInput = strawberry.field(description="The range a fit keeps it in.")


@pydantic.input(
    IonInputModel,
    description="Input for an ion species' intrinsic properties on a compartment (NEURON per-section ion settings, e.g. ena/nai/nao).",
)
class IonInput:
    ion: str = strawberry.field(
        description="The ion species name as NEURON knows it (e.g. 'na', 'k', 'ca'). Custom ions declared by mechanisms are allowed."
    )
    style: IonStyle = strawberry.field(
        default=IonStyle.FIXED_REVERSAL,
        description="How the reversal potential and concentrations are treated (NEURON ion_style): a fixed reversal parameter, computed from fixed concentrations via Nernst, or with concentrations as states advanced by an accumulation mechanism.",
    )
    reversal_potential: quantities.ElectricPotential | None = strawberry.field(
        default=None,
        description="The reversal potential for this ion (NEURON e<ion>, e.g. ena). Unset leaves NEURON's default.",
    )
    internal_concentration: quantities.Concentration | None = strawberry.field(
        default=None,
        description="The intracellular concentration for this ion (NEURON <ion>i, e.g. nai).",
    )
    external_concentration: quantities.Concentration | None = strawberry.field(
        default=None,
        description="The extracellular concentration for this ion (NEURON <ion>o, e.g. nao).",
    )
    trainables: list[IonTrainableInput] = strawberry.field(
        default_factory=list,
        description="The values a fit may change: set ones only; a reversal under FIXED_REVERSAL, an internal concentration not under ACCUMULATED.",
    )


@pydantic.input(
    CompartmentInputModel, description="Input for a compartment in a biophysics model."
)
class CompartmentInput:
    id: str = strawberry.field(
        default_factory=lambda: str(uuid.uuid4()),
        description="The unique identifier of the compartment within the model.",
    )
    mechanisms: list[str] = strawberry.field(
        default_factory=set,
        description="The set of mechanisms active in this compartment.",
    )
    section_params: list[SectionParamMapInput] | None = strawberry.field(
        default_factory=list,
        description="The mechanism-specific parameters applied to the sections of this compartment.",
    )
    ions: list[IonInput] | None = strawberry.field(
        default_factory=list,
        description="Ion species settings (reversal potentials and concentrations) applied to this compartment.",
    )
    color: scalars.RGBAColor | None = strawberry.field(
        default=None,
        description="An optional RGBA color (list of 4 values) used to render this compartment in the UI.",
    )


@pydantic.input(
    BiophysicsInputModel,
    description="Input for a biophysics model, which consists of compartments, each with their own mechanisms and parameters.",
)
class BiophysicsInput:
    compartments: list[CompartmentInput] = strawberry.field(
        default_factory=list,
        description="The list of compartments in the biophysics model.",
    )
