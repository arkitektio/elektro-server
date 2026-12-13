import warnings

from pydantic import BaseModel, Field, model_validator

from core import enums
from kanne_server import quantities as pq

from .biophysics import BoundsInputModel, IonInputModel, MechanismParamInputModel
from .cell import CellInputModel
from .topology import SectionInputModel


class MechanismRefInputModel(BaseModel):
    """A mechanism the model pins: the name its compartments use, and the exact definition."""

    name: str = Field(description="The name compartments and params refer to.")
    hash: str = Field(description="The definition hash of the mechanism.")


class InputPortInputModel(BaseModel):
    """A place a waveform is played into: a current injection or a voltage clamp."""

    id: str = Field(description="The unique identifier of the port within the model.")
    kind: enums.InputPortKind = Field(
        default=enums.InputPortKind.CURRENT, description="What the port injects."
    )
    cell: str = Field(description="The ID of the cell the port is on.")
    location: str = Field(description="The section the port is on.")
    position: float = Field(
        default=0.5,
        ge=0.0,
        le=1.0,
        description="The position along the section, 0 to 1.",
    )


class ModelTrainableInputModel(BaseModel):
    """A model-wide value a fit may change."""

    field: enums.ModelField = Field(description="Which value is trainable.")
    bounds: BoundsInputModel = Field(description="The range a fit keeps it in.")


class ModelConfigInputModel(BaseModel):
    """Configuration for a model."""

    cells: list[CellInputModel] = Field(
        default_factory=list, description="The list of cells in the model."
    )
    mechanisms: list[MechanismRefInputModel] = Field(
        default_factory=list,
        description="The mechanism definitions the model pins, by name. Every mechanism a compartment uses is one of them.",
    )
    inputs: list[InputPortInputModel] = Field(
        default_factory=list, description="Where stimuli are played into the model."
    )
    ions: list[IonInputModel] = Field(
        default_factory=list,
        description="Model-wide default ion settings (reversal potentials / concentrations). A compartment's own ions override these by ion name.",
    )
    mechanism_params: list[MechanismParamInputModel] = Field(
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
    trainables: list[ModelTrainableInputModel] = Field(
        default_factory=list,
        description="The model-wide values a fit may change: ra and cm (set ones, where a section has none of its own), temperature, v_init.",
    )

    @model_validator(mode="after")
    def check_cells(self) -> "ModelConfigInputModel":
        """after validation, check that the model is consistent"""
        self._check_unique_ions(self.ions, "the model-wide ion defaults")
        self._check_model_trainables()
        if self.ra is not None and self.ra <= 0:
            raise ValueError("The model-wide default ra must be > 0.")
        if self.cm is not None and self.cm <= 0:
            raise ValueError("The model-wide default cm must be > 0.")

        for cell in self.cells:
            self._check_topology(cell)
            self._check_biophysics(cell)

        pinned = [m.name for m in self.mechanisms]
        if len(set(pinned)) != len(pinned):
            raise ValueError("A mechanism name is pinned more than once.")
        for cell in self.cells:
            for comp in cell.biophysics.compartments if cell.biophysics else []:
                for mech in comp.mechanisms:
                    if mech not in pinned:
                        raise ValueError(
                            f"Compartment {comp.id} uses mechanism {mech!r}, which the model does not pin ({sorted(pinned)})."
                        )
        for param in self.mechanism_params:
            if param.mechanism not in pinned:
                raise ValueError(
                    f"Mechanism param {param.param!r} names mechanism {param.mechanism!r}, which the model does not pin."
                )

        port_ids = [port.id for port in self.inputs]
        if len(set(port_ids)) != len(port_ids):
            raise ValueError("Input port ids must be unique.")
        for port in self.inputs:
            cell = next((c for c in self.cells if c.id == port.cell), None)
            if cell is None:
                raise ValueError(
                    f"Input port {port.id} is on unknown cell {port.cell}."
                )
            if not any(s.id == port.location for s in cell.topology.sections):
                raise ValueError(
                    f"Input port {port.id} is on unknown section {port.location} of cell {cell.id}."
                )

        return self

    @staticmethod
    def _check_trainables(cell_id: str, section: SectionInputModel) -> None:
        """A section's trainables: once per field, stylized geometry, an own ra/cm, bounds around it."""
        from core import units
        from kanne_server import scalars

        where = f"Section {section.id} in cell {cell_id}"
        fields = [t.field for t in section.trainables]
        if len(set(fields)) != len(fields):
            raise ValueError(f"{where} makes a value trainable twice.")
        F = enums.SectionField
        for t in section.trainables:
            name = f"{enums.SectionField(t.field).value.lower()} of {where}"
            if t.field in (F.LENGTH, F.DIAM) and section.coords:
                raise ValueError(
                    f"{where} has coords: its geometry comes from the points and cannot be trained."
                )
            value, scalar, unit = {
                F.LENGTH: (section.length, scalars.Length, "um"),
                F.DIAM: (section.diam, scalars.Length, "um"),
                F.RA: (section.ra, scalars.Resistivity, "ohm*cm"),
                F.CM: (section.cm, scalars.SpecificCapacitance, "uF/cm2"),
            }[t.field]
            if value is None:
                raise ValueError(f"Trainable {name} needs the section's own value.")
            t.bounds.check(name, unit, [units.canonical_in(value, scalar, unit)])

    def _check_model_trainables(self) -> None:
        """Model-wide trainables: once per field, a set ra/cm, temperature on a linear scale."""
        from core import units
        from kanne_server import scalars

        fields = [t.field for t in self.trainables]
        if len(set(fields)) != len(fields):
            raise ValueError("The model makes a value trainable twice.")
        F = enums.ModelField
        for t in self.trainables:
            name = f"the model's {enums.ModelField(t.field).value.lower()}"
            value, scalar, unit = {
                F.RA: (self.ra, scalars.Resistivity, "ohm*cm"),
                F.CM: (self.cm, scalars.SpecificCapacitance, "uF/cm2"),
                F.TEMPERATURE: (self.temperature, scalars.Temperature, "degC"),
                F.V_INIT: (self.v_init, scalars.ElectricPotential, "mV"),
            }[t.field]
            if value is None:
                raise ValueError(f"Trainable {name} needs a value (not the default).")
            t.bounds.check(
                name,
                unit,
                [units.canonical_in(value, scalar, unit)],
                log=t.field != F.TEMPERATURE,  # degC is an offset unit
            )

    @staticmethod
    def _check_topology(cell: CellInputModel) -> None:
        """Validate that a cell's sections form a single, acyclic parent tree."""
        sections = cell.topology.sections
        section_ids = {s.id for s in sections}
        if len(section_ids) != len(sections):
            raise ValueError(f"Cell {cell.id} has duplicate section ids.")

        roots = [s for s in sections if s.parent is None]
        if sections and len(roots) != 1:
            raise ValueError(
                f"Cell {cell.id} must have exactly one root section (found {len(roots)})."
            )

        for section in sections:
            if section.nseg < 1:
                raise ValueError(
                    f"Section {section.id} in cell {cell.id} must have nseg >= 1."
                )
            if section.nseg % 2 == 0:
                warnings.warn(
                    f"Section {section.id} in cell {cell.id} has an even nseg ({section.nseg}); "
                    "NEURON convention prefers an odd nseg so the section has a true midpoint node.",
                    stacklevel=2,
                )
            if section.d_lambda is not None and section.d_lambda <= 0:
                raise ValueError(
                    f"Section {section.id} in cell {cell.id} must have d_lambda > 0."
                )

            # Geometry: a section needs either stylized length or pt3d coords.
            coords = section.coords or []
            if section.length is None and not coords:
                raise ValueError(
                    f"Section {section.id} in cell {cell.id} needs geometry: set length or provide coords."
                )
            if section.length is not None and section.length <= 0:
                raise ValueError(
                    f"Section {section.id} in cell {cell.id} must have length > 0."
                )
            if coords and len(coords) < 2:
                raise ValueError(
                    f"Section {section.id} in cell {cell.id} needs at least two coords to define a cable."
                )
            if section.diam <= 0:
                raise ValueError(
                    f"Section {section.id} in cell {cell.id} must have diam > 0."
                )
            if section.ra is not None and section.ra <= 0:
                raise ValueError(
                    f"Section {section.id} in cell {cell.id} must have ra > 0."
                )
            if section.cm is not None and section.cm <= 0:
                raise ValueError(
                    f"Section {section.id} in cell {cell.id} must have cm > 0."
                )
            ModelConfigInputModel._check_trainables(cell.id, section)

            if section.parent is None:
                continue
            if section.parent.parent not in section_ids:
                raise ValueError(
                    f"Section {section.id} in cell {cell.id} references unknown parent section {section.parent.parent}."
                )
            if not 0.0 <= section.parent.parent_location <= 1.0:
                raise ValueError(
                    f"Section {section.id} in cell {cell.id} has parent_location outside [0, 1]."
                )
            if section.parent.child_end not in (0.0, 1.0):
                raise ValueError(
                    f"Section {section.id} in cell {cell.id} has child_end that is not 0 or 1."
                )

        # Cycle detection: walking parents from any section must reach a root.
        parent_of = {s.id: (s.parent.parent if s.parent else None) for s in sections}
        for start in section_ids:
            seen = set()
            node = start
            while node is not None:
                if node in seen:
                    raise ValueError(
                        f"Cell {cell.id} has a cycle in its section tree at {node}."
                    )
                seen.add(node)
                node = parent_of.get(node)

    @staticmethod
    def _check_biophysics(cell: CellInputModel) -> None:
        """Validate compartment-to-section (by category) and mechanism references."""
        if cell.biophysics is None:
            return
        for comp in cell.biophysics.compartments:
            for param in comp.section_params:
                if param.mechanism not in comp.mechanisms:
                    raise ValueError(
                        f"Section parameter {param.param} in compartment {comp.id} references mechanism {param.mechanism}, which is not among the compartment's mechanisms."
                    )
            ModelConfigInputModel._check_unique_ions(
                comp.ions, f"compartment {comp.id}"
            )

    @staticmethod
    def _check_unique_ions(ions: list[IonInputModel], where: str) -> None:
        """Ensure ion settings are unambiguous — no ion species appears twice."""
        seen: set[str] = set()
        for ion in ions:
            if ion.ion in seen:
                raise ValueError(f"Ion {ion.ion!r} is set more than once in {where}.")
            seen.add(ion.ion)
