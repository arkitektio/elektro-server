from pydantic import BaseModel, Field, model_validator

from core import enums
from kanne_server import quantities as pq

from .base import BaseConfig


class DistributionInputModel(BaseConfig):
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

    @model_validator(mode="after")
    def check_kind(self) -> "DistributionInputModel":
        """after validation, check that the required fields for the given kind are present"""
        if self.kind == enums.DistributionKind.UNIFORM and self.value is None:
            raise ValueError("A 'uniform' distribution requires a value.")
        if self.kind == enums.DistributionKind.LINEAR and (
            self.proximal_value is None or self.distal_value is None
        ):
            raise ValueError(
                "A 'linear' distribution requires both proximal_value and distal_value."
            )
        if self.kind == enums.DistributionKind.EXPRESSION and self.expression is None:
            raise ValueError("An 'expression' distribution requires an expression.")
        return self


class BoundsInputModel(BaseConfig):
    """The range a trainable parameter is fitted in."""

    def check(
        self, where: str, unit: str, starts: list[float], log: bool = True
    ) -> None:
        """Refuse bounds not in ``unit``'s dimension, empty, LOG through 0, or around no start."""
        from core import units

        dim = units.dimensionality_of(unit)
        if any(units.quantity_dimension(q) != dim for q in (self.lower, self.upper)):
            raise ValueError(f"Bounds of {where} must be in {unit}.")
        lower = units.magnitude_in(self.lower, unit)
        upper = units.magnitude_in(self.upper, unit)
        if not lower < upper:
            raise ValueError(f"Bounds of {where}: lower must be < upper.")
        if self.transform == enums.BoundsTransform.LOG and not log:
            raise ValueError(f"{where} cannot have LOG bounds.")
        if self.transform == enums.BoundsTransform.LOG and lower <= 0:
            raise ValueError(f"LOG bounds of {where} need lower > 0.")
        if any(not lower <= s <= upper for s in starts):
            raise ValueError(f"{where} starts outside its bounds.")

    lower: pq.GenericQuantity = Field(
        description="The lower bound, a unit-bearing quantity."
    )
    upper: pq.GenericQuantity = Field(
        description="The upper bound, a unit-bearing quantity."
    )
    transform: enums.BoundsTransform = Field(
        default=enums.BoundsTransform.LOG,
        description="The space the parameter is optimized in. LOG needs lower > 0.",
    )


class SectionParamMapInputModel(BaseConfig):
    """A mechanism parameter set on the sections of a compartment."""

    param: str = Field(description="The name of the parameter to set.")
    mechanism: str = Field(description="The governing mechanism")
    distribution: DistributionInputModel = Field(
        description="How the parameter is distributed along the section (uniform by default)."
    )
    description: str | None = Field(
        default=None, description="Description of the parameter"
    )
    trainable: bool = Field(
        default=False,
        description="Whether a fit may change this parameter (a linear one: both ends, within the same bounds).",
    )
    bounds: BoundsInputModel | None = Field(
        default=None,
        description="The range a fit keeps it in. Required when trainable.",
    )

    @model_validator(mode="after")
    def check_trainable(self) -> "SectionParamMapInputModel":
        if self.trainable and self.bounds is None:
            raise ValueError(
                f"Trainable parameter {self.mechanism}.{self.param} needs bounds."
            )
        if (
            self.trainable
            and self.distribution.kind == enums.DistributionKind.EXPRESSION
        ):
            raise ValueError(
                f"Trainable parameter {self.mechanism}.{self.param} must be uniform or linear: an expression has no values to fit."
            )
        return self


class MechanismParamInputModel(BaseModel):
    """A mechanism parameter set for every instance of the mechanism in the model."""

    mechanism: str = Field(description="The mechanism that owns the parameter.")
    param: str = Field(description="The name of the parameter.")
    value: pq.GenericQuantity = Field(
        description="The value, as a unit-bearing quantity (e.g. '2 dimensionless', '10 mV')."
    )
    description: str | None = Field(
        default=None, description="Description of the parameter"
    )
    trainable: bool = Field(
        default=False,
        description="Whether a fit may change it (where no compartment sets it itself).",
    )
    bounds: BoundsInputModel | None = Field(
        default=None,
        description="The range a fit keeps it in. Required when trainable.",
    )

    @model_validator(mode="after")
    def check_trainable(self) -> "MechanismParamInputModel":
        if self.trainable and self.bounds is None:
            raise ValueError(
                f"Trainable parameter {self.mechanism}.{self.param} needs bounds."
            )
        return self


class IonTrainableInputModel(BaseConfig):
    """An ion value a fit may change."""

    field: enums.IonField = Field(description="Which value is trainable.")
    bounds: BoundsInputModel = Field(description="The range a fit keeps it in.")


class IonInputModel(BaseConfig):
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
    trainables: list[IonTrainableInputModel] = Field(
        default_factory=list,
        description="The values a fit may change: set ones only; a reversal under FIXED_REVERSAL, an internal concentration not under ACCUMULATED.",
    )

    @model_validator(mode="after")
    def check_trainables(self) -> "IonInputModel":
        from core import units
        from kanne_server import scalars

        fields = [t.field for t in self.trainables]
        if len(set(fields)) != len(fields):
            raise ValueError(f"Ion {self.ion} makes a value trainable twice.")
        for t in self.trainables:
            where = f"{enums.IonField(t.field).value.lower()} of ion {self.ion}"
            if t.field == enums.IonField.REVERSAL_POTENTIAL:
                value, scalar, unit = (
                    self.reversal_potential,
                    scalars.ElectricPotential,
                    "mV",
                )
                if self.style != enums.IonStyle.FIXED_REVERSAL:
                    raise ValueError(f"Trainable {where} needs style FIXED_REVERSAL.")
            elif t.field == enums.IonField.INTERNAL_CONCENTRATION:
                value, scalar, unit = (
                    self.internal_concentration,
                    scalars.Concentration,
                    "mM",
                )
                if self.style == enums.IonStyle.ACCUMULATED:
                    raise ValueError(
                        f"Trainable {where}: under ACCUMULATED it is a state, not a value."
                    )
            else:
                value, scalar, unit = (
                    self.external_concentration,
                    scalars.Concentration,
                    "mM",
                )
            if value is None:
                raise ValueError(f"Trainable {where} needs a value.")
            t.bounds.check(where, unit, [units.canonical_in(value, scalar, unit)])
        return self


class CompartmentInputModel(BaseConfig):
    """A compartment in a biophysics model."""

    id: str = Field(
        description="The unique identifier of the compartment within the model."
    )
    mechanisms: set[str] = Field(
        default_factory=set,
        description="The set of mechanisms active in this compartment.",
    )
    section_params: list[SectionParamMapInputModel] = Field(
        default_factory=list,
        description="The mechanism-specific parameters applied to the sections of this compartment.",
    )
    ions: list[IonInputModel] = Field(
        default_factory=list,
        description="Ion species settings (reversal potentials and concentrations) applied to this compartment.",
    )
    color: list[int] | None = Field(
        default=None,
        description="An optional RGBA color (list of 4 values) used to render this compartment in the UI.",
    )

    def section_param_for_key(self, name: str) -> SectionParamMapInputModel | None:
        """Get the section parameter for a given param name."""
        return next(
            (param for param in self.section_params if param.param == name), None
        )


class BiophysicsInputModel(BaseConfig):
    """A biophysics model for a neuron, consisting of compartments with mechanisms and parameters."""

    compartments: list[CompartmentInputModel] = Field(default_factory=list)

    def add_compartment(self, compartment: CompartmentInputModel) -> None:
        """Add a compartment to the biophysics model."""
        assert self.compartment_for_key(compartment.id) is None, (
            f"Compartment with id {compartment.id} already exists."
        )
        self.compartments.append(compartment)

    def compartment_for_key(self, name: str) -> CompartmentInputModel | None:
        """Get the compartment for a given key."""
        return next((comp for comp in self.compartments if comp.id == name), None)
