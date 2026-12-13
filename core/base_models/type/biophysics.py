import uuid

from pydantic import BaseModel, Field

from core import enums
from kanne_server import quantities as pq


class DistributionModel(BaseModel):
    """How a section parameter is distributed along a section (NEURON range variable).

    - ``uniform``: a single ``value`` applied to every segment (default).
    - ``linear``: linear interpolation from ``proximal_value`` (path distance 0,
      i.e. the soma) to ``distal_value`` (the most distal segment).
    - ``expression``: ``expression`` evaluated per segment as a function of the
      normalized position ``x`` (0-1 along the section) and the path distance
      ``d`` from the soma.
    """

    kind: enums.DistributionKind = Field(
        default=enums.DistributionKind.UNIFORM,
        description="The kind of spatial distribution.",
    )
    value: pq.GenericQuantity | None = Field(
        default=None,
        description="The uniform value applied to every segment (required for 'uniform'). A unit-bearing quantity, e.g. '0.12 S/cm2'.",
    )
    proximal_value: pq.GenericQuantity | None = Field(
        default=None,
        description="The value at path distance 0 (required for 'linear'). A unit-bearing quantity.",
    )
    distal_value: pq.GenericQuantity | None = Field(
        default=None,
        description="The value at the most distal segment (required for 'linear'). A unit-bearing quantity.",
    )
    expression: str | None = Field(
        default=None,
        description="An expression in `x` (normalized position) and `d` (path distance) (required for 'expression').",
    )


class BoundsModel(BaseModel):
    """The range a trainable parameter is fitted in."""

    lower: pq.GenericQuantity = Field(description="The lower bound.")
    upper: pq.GenericQuantity = Field(description="The upper bound.")
    transform: enums.BoundsTransform = Field(
        default=enums.BoundsTransform.LOG,
        description="The space the parameter is optimized in.",
    )


class SectionParamMapModel(BaseModel):
    """A mechanism parameter set on the sections of a compartment."""

    param: str = Field(description="The name of the parameter to set.")
    mechanism: str = Field(description="The governing mechanism")
    distribution: DistributionModel = Field(
        description="How the parameter is distributed along the section (uniform by default)."
    )
    description: str | None = Field(
        default=None, description="Description of the parameter"
    )
    trainable: bool = Field(default=False, description="Whether a fit may change it.")
    bounds: BoundsModel | None = Field(
        default=None, description="The range a fit keeps it in."
    )


class MechanismParamModel(BaseModel):
    """A mechanism parameter set for every instance of the mechanism in the model."""

    mechanism: str = Field(description="The mechanism that owns the parameter.")
    param: str = Field(description="The name of the parameter.")
    value: pq.GenericQuantity = Field(
        description="The value, as a unit-bearing quantity."
    )
    description: str | None = Field(
        default=None, description="Description of the parameter"
    )
    trainable: bool = Field(default=False, description="Whether a fit may change it.")
    bounds: BoundsModel | None = Field(
        default=None, description="The range a fit keeps it in."
    )


class IonTrainableModel(BaseModel):
    """An ion value a fit may change."""

    field: enums.IonField = Field(description="Which value is trainable.")
    bounds: BoundsModel = Field(description="The range a fit keeps it in.")


class IonModel(BaseModel):
    """An ion species' intrinsic properties on a compartment (NEURON per-section ion settings).

    Maps to NEURON's per-ion range variables: for ion ``na`` these are the
    reversal potential ``ena`` and the internal/external concentrations
    ``nai``/``nao``. Leave a field unset to keep NEURON's default (or let an
    accumulation mechanism compute it, e.g. Nernst).
    """

    ion: str = Field(
        description="The ion species name as NEURON knows it (e.g. 'na', 'k', 'ca'). Custom ions declared by mechanisms are allowed."
    )
    style: enums.IonStyle = Field(
        default=enums.IonStyle.FIXED_REVERSAL,
        description="How the reversal potential and concentrations are treated (NEURON ion_style): a fixed reversal parameter, computed from fixed concentrations via Nernst, or with concentrations as states advanced by an accumulation mechanism.",
    )
    reversal_potential: pq.ElectricPotential | None = Field(
        default=None,
        description="The reversal potential for this ion (NEURON e<ion>, e.g. ena). Unset leaves NEURON's default.",
    )
    internal_concentration: pq.Concentration | None = Field(
        default=None,
        description="The intracellular concentration for this ion (NEURON <ion>i, e.g. nai).",
    )
    external_concentration: pq.Concentration | None = Field(
        default=None,
        description="The extracellular concentration for this ion (NEURON <ion>o, e.g. nao).",
    )
    trainables: list[IonTrainableModel] = Field(
        default_factory=list, description="The values a fit may change."
    )


class CompartmentModel(BaseModel):
    """A compartment in a biophysics model."""

    id: str = Field(
        default_factory=lambda: str(uuid.uuid4()),
        description="The unique identifier of the compartment within the model.",
    )
    mechanisms: set[str] = Field(
        default_factory=set,
        description="The set of mechanisms active in this compartment.",
    )
    section_params: list[SectionParamMapModel] = Field(
        default_factory=list,
        description="The mechanism-specific parameters applied to the sections of this compartment.",
    )
    ions: list[IonModel] = Field(
        default_factory=list,
        description="Ion species settings (reversal potentials and concentrations) applied to this compartment.",
    )
    color: list[int] | None = Field(
        default=None,
        description="An optional RGBA color (list of 4 values) used to render this compartment in the UI.",
    )

    def section_param_for_key(self, name: str) -> SectionParamMapModel | None:
        """Get the section parameter for a given param name."""
        return next(
            (param for param in self.section_params if param.param == name), None
        )


class BiophysicsModel(BaseModel):
    """A biophysics model for a neuron, consisting of compartments with mechanisms and parameters."""

    compartments: list[CompartmentModel] = Field(default_factory=list)

    def add_compartment(self, compartment: CompartmentModel) -> None:
        """Add a compartment to the biophysics model."""
        assert self.compartment_for_key(compartment.id) is None, (
            f"Compartment with id {compartment.id} already exists."
        )
        self.compartments.append(compartment)

    def compartment_for_key(self, name: str) -> CompartmentModel | None:
        """Get the compartment for a given key."""
        return next((comp for comp in self.compartments if comp.id == name), None)
