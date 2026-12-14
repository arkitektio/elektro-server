"""Checking a fit spec's free values against the model they free."""

import hashlib
import json
from typing import TYPE_CHECKING

from core import enums, units
from core.base_models.input.fit import FreeValueInputModel
from core.base_models.type.cell import CellModel
from core.base_models.type.model import ModelConfigModel
from kanne_server import scalars

if TYPE_CHECKING:
    from django.db.models import QuerySet

    from core import models


def spec_hash(model_hash: str, free: list[FreeValueInputModel]) -> str:
    """sha256 of the model's hash and the free values, in order (the order of a fit's vector)."""
    data = {"model": model_hash, "free": [f.model_dump(mode="json") for f in free]}
    serialized = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def check_free(
    config: ModelConfigModel,
    declared: dict[str, dict[str, str]],
    free: list[FreeValueInputModel],
) -> None:
    """Refuse a value the model does not set, or bounds not around it in its unit."""
    if not free:
        raise ValueError("A fit spec frees at least one value.")
    targets = [f.target() for f in free]
    if len(set(targets)) != len(targets):
        raise ValueError("A fit spec frees a value twice.")
    for f in free:
        _check_one(config, declared, f)


def _cell(config: ModelConfigModel, cell_id: str | None) -> CellModel:
    cell = next((c for c in config.cells if c.id == cell_id), None)
    if cell is None:
        raise ValueError(f"The model has no cell {cell_id!r}.")
    return cell


def _check_one(
    config: ModelConfigModel,
    declared: dict[str, dict[str, str]],
    f: FreeValueInputModel,
) -> None:
    K = enums.FitTargetKind
    kind = K(f.kind)
    if kind == K.SECTION_PARAM:
        cell = _cell(config, f.cell)
        comp = next(
            (c for c in cell.biophysics.compartments if c.id == f.compartment), None
        )
        where = f"{f.mechanism}.{f.param} in compartment {f.compartment}"
        sp = next(
            (
                p
                for p in (comp.section_params if comp else [])
                if (p.mechanism, p.param) == (f.mechanism, f.param)
            ),
            None,
        )
        if sp is None:
            raise ValueError(f"The model does not set {where}.")
        dist = sp.distribution
        if dist.kind == enums.DistributionKind.EXPRESSION:
            raise ValueError(f"{where} is an expression: it has no value to fit.")
        if dist.kind == enums.DistributionKind.LINEAR:
            if f.end is None:
                raise ValueError(f"{where} is linear: name the end to free.")
            value = (
                dist.proximal_value
                if f.end == enums.LinearEnd.PROXIMAL
                else dist.distal_value
            )
            where = f"the {enums.LinearEnd(f.end).value.lower()} end of {where}"
        else:
            if f.end is not None:
                raise ValueError(f"{where} is uniform: it has no end.")
            value = dist.value
        assert f.mechanism is not None and f.param is not None
        if value is None:
            raise ValueError(f"The model sets no value for {where}.")
        unit = declared[f.mechanism][f.param]
        f.bounds.check(where, unit, [units.magnitude_in(value, unit)])
    elif kind == K.MECHANISM_PARAM:
        where = f"the model-wide {f.mechanism}.{f.param}"
        mp = next(
            (
                p
                for p in config.mechanism_params
                if (p.mechanism, p.param) == (f.mechanism, f.param)
            ),
            None,
        )
        if mp is None:
            raise ValueError(f"The model does not set {where}.")
        assert f.mechanism is not None and f.param is not None
        unit = declared[f.mechanism][f.param]
        f.bounds.check(where, unit, [units.magnitude_in(mp.value, unit)])
    elif kind == K.SECTION:
        cell = _cell(config, f.cell)
        section = next((s for s in cell.topology.sections if s.id == f.section), None)
        if section is None:
            raise ValueError(f"Cell {f.cell} has no section {f.section!r}.")
        F = enums.SectionField
        field = F(f.section_field)
        where = f"{field.value.lower()} of section {f.section}"
        if field in (F.LENGTH, F.DIAM) and section.coords:
            raise ValueError(
                f"Section {f.section} has coords: its geometry comes from the points and cannot be fitted."
            )
        value, scalar, unit = {
            F.LENGTH: (section.length, scalars.Length, "um"),
            F.DIAM: (section.diam, scalars.Length, "um"),
            F.RA: (section.ra, scalars.Resistivity, "ohm*cm"),
            F.CM: (section.cm, scalars.SpecificCapacitance, "uF/cm2"),
        }[field]
        if value is None:
            raise ValueError(f"Freeing the {where} needs the section's own value.")
        f.bounds.check(where, unit, [units.canonical_in(value, scalar, unit)])
    elif kind == K.MODEL:
        F = enums.ModelField
        field = F(f.model_field)
        where = f"the model's {field.value.lower()}"
        value, scalar, unit = {
            F.RA: (config.ra, scalars.Resistivity, "ohm*cm"),
            F.CM: (config.cm, scalars.SpecificCapacitance, "uF/cm2"),
            F.TEMPERATURE: (config.temperature, scalars.Temperature, "degC"),
            F.V_INIT: (config.v_init, scalars.ElectricPotential, "mV"),
        }[field]
        if value is None:
            raise ValueError(f"Freeing {where} needs a value (not the default).")
        f.bounds.check(
            where,
            unit,
            [units.canonical_in(value, scalar, unit)],
            log=field != F.TEMPERATURE,  # degC is an offset unit
        )
    else:
        if f.compartment is None:
            ions, place = config.ions, "the model"
        else:
            cell = _cell(config, f.cell)
            comp = next(
                (c for c in cell.biophysics.compartments if c.id == f.compartment),
                None,
            )
            if comp is None:
                raise ValueError(f"Cell {f.cell} has no compartment {f.compartment!r}.")
            ions, place = comp.ions, f"compartment {f.compartment}"
        ion = next((i for i in ions if i.ion == f.ion), None)
        if ion is None:
            raise ValueError(f"{place} sets no ion {f.ion!r}.")
        I = enums.IonField  # noqa: E741
        field = I(f.ion_field)
        where = f"{field.value.lower()} of ion {f.ion} in {place}"
        style = enums.IonStyle(ion.style)
        if field == I.REVERSAL_POTENTIAL and style != enums.IonStyle.FIXED_REVERSAL:
            raise ValueError(f"Freeing the {where} needs style FIXED_REVERSAL.")
        if field == I.INTERNAL_CONCENTRATION and style == enums.IonStyle.ACCUMULATED:
            raise ValueError(
                f"The {where} is a state under ACCUMULATED, not a value to fit."
            )
        value, scalar, unit = {
            I.REVERSAL_POTENTIAL: (
                ion.reversal_potential,
                scalars.ElectricPotential,
                "mV",
            ),
            I.INTERNAL_CONCENTRATION: (
                ion.internal_concentration,
                scalars.Concentration,
                "mM",
            ),
            I.EXTERNAL_CONCENTRATION: (
                ion.external_concentration,
                scalars.Concentration,
                "mM",
            ),
        }[field]
        if value is None:
            raise ValueError(f"Freeing the {where} needs a value.")
        f.bounds.check(where, unit, [units.canonical_in(value, scalar, unit)])


def fitted_from(spec: "models.FitSpec") -> "QuerySet[models.NeuronModel]":
    """The models fitted with ``spec``: those with a derivation edge into its space."""
    from core import models

    inputs = models.Transformation.objects.filter(
        output=spec.coordinate_system_id, parent__isnull=True
    ).values("input")
    return models.NeuronModel.objects.filter(coordinate_system__in=inputs)


def fit_runs(
    spec: "models.FitSpec",
) -> "list[tuple[models.NeuronModel, dict | None]]":
    """The models fitted with ``spec``, newest first, each with the fit its edge records."""
    from core import models

    fits = dict(
        models.Transformation.objects.filter(
            output=spec.coordinate_system_id, parent__isnull=True
        ).values_list("input", "fit")
    )
    fitted = models.NeuronModel.objects.filter(coordinate_system__in=fits).order_by(
        "-id"
    )
    return [(m, fits[m.coordinate_system_id]) for m in fitted]
