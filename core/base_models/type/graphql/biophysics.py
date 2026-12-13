import uuid

import strawberry
from strawberry.experimental import pydantic

from core import scalars
from core.enums import BoundsTransform, DistributionKind, IonField, IonStyle
from kanne_server import scalars as quantities

from ..biophysics import (
    BiophysicsModel,
    BoundsModel,
    CompartmentModel,
    DistributionModel,
    IonModel,
    IonTrainableModel,
    MechanismParamModel,
    SectionParamMapModel,
)


@pydantic.type(
    DistributionModel,
    description="Represents how a section parameter is distributed along a section (NEURON range variable).",
)
class Distribution:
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


@pydantic.type(BoundsModel, description="The range a trainable parameter is fitted in.")
class Bounds:
    lower: quantities.GenericQuantity
    upper: quantities.GenericQuantity
    transform: BoundsTransform


@pydantic.type(
    SectionParamMapModel,
    description="Represents a section parameter mapping for a biophysics model. (this will be set on the mechanisms of the compartments of the model)",
)
class SectionParamMap:
    param: str
    mechanism: str = strawberry.field(description="The governing mechanism")
    distribution: Distribution = strawberry.field(
        description="How the parameter is distributed along the section (uniform by default)."
    )
    description: str | None = strawberry.field(
        default=None, description="Description of the parameter"
    )
    trainable: bool = strawberry.field(description="Whether a fit may change it.")
    bounds: Bounds | None = strawberry.field(description="The range a fit keeps it in.")


@pydantic.type(
    MechanismParamModel,
    description="A mechanism parameter set for every instance of the mechanism in the model.",
)
class MechanismParam:
    mechanism: str = strawberry.field(
        description="The mechanism that owns the parameter."
    )
    param: str
    value: quantities.GenericQuantity
    description: str | None = strawberry.field(
        default=None, description="Description of the parameter"
    )
    trainable: bool = strawberry.field(description="Whether a fit may change it.")
    bounds: Bounds | None = strawberry.field(description="The range a fit keeps it in.")


@pydantic.type(IonTrainableModel, description="An ion value a fit may change.")
class IonTrainable:
    field: IonField = strawberry.field(description="Which value is trainable.")
    bounds: Bounds = strawberry.field(description="The range a fit keeps it in.")


@pydantic.type(
    IonModel,
    description="Represents an ion species' intrinsic properties on a compartment (NEURON per-section ion settings, e.g. ena/nai/nao).",
)
class Ion:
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
    trainables: list[IonTrainable] = strawberry.field(
        default_factory=list, description="The values a fit may change."
    )


@pydantic.type(
    CompartmentModel, description="Represents a compartment in a biophysics model."
)
class Compartment:
    id: str = strawberry.field(default_factory=lambda: str(uuid.uuid4()))
    mechanisms: list[str] = strawberry.field(default_factory=set)
    section_params: list[SectionParamMap]
    ions: list[Ion] = strawberry.field(
        default_factory=list,
        description="Ion species settings (reversal potentials and concentrations) applied to this compartment.",
    )
    color: scalars.RGBAColor | None = strawberry.field(
        default=None,
        description="An optional RGBA color (list of 4 values) used to render this compartment in the UI.",
    )


@pydantic.type(
    BiophysicsModel,
    description="Represents a biophysics model, which consists of compartments, each with their own mechanisms and parameters.",
)
class Biophysics:
    compartments: list[Compartment] = strawberry.field(
        default_factory=list,
        description="The list of compartments in the biophysics model.",
    )
