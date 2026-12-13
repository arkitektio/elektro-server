import copy
import hashlib
import json

import kante
import strawberry
from django.db import transaction
from kante.types import Info
from pydantic import BaseModel

from core import enums, models, types, units
from core.base_models.input.graphql.model import ModelConfigInput
from core.base_models.input.model import ModelConfigInputModel
from core.creation import CreationContext
from core.inputs.coords import AxisInputModel, DerivedFromInput, DerivedFromSpec
from core.logic import coordinate_system as coordinate_system_logic
from core.logic import graph as graph_logic
from core.scoping import for_org


def _without_untrained(config: dict) -> dict:
    """The config without trainable fields newer than 10.0 at their defaults, so earlier hashes hold."""
    config = copy.deepcopy(config)

    def drop(d: dict, *keys: str) -> None:
        for key in keys:
            if d.get(key) in ([], False, None):
                d.pop(key, None)

    drop(config, "trainables")
    for ion in config.get("ions", []):
        drop(ion, "trainables")
    for mp in config.get("mechanism_params", []):
        drop(mp, "trainable", "bounds")
    for cell in config.get("cells", []):
        for section in cell["topology"]["sections"]:
            drop(section, "trainables")
        for comp in cell["biophysics"]["compartments"]:
            for ion in comp.get("ions", []):
                drop(ion, "trainables")
    return config


def get_model_hash(config: dict) -> str:
    """sha256 of the config's JSON, keys sorted. Pinned mechanism hashes make it cover dynamics."""
    serialized = json.dumps(
        _without_untrained(config), sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


class CreateNeuronModelInputModel(BaseModel):
    name: str
    parent: str | None = None
    description: str | None = None
    config: ModelConfigInputModel
    derived_from: list[DerivedFromSpec] | None = None


@kante.pydantic_input(CreateNeuronModelInputModel)
class CreateNeuronModelInput:
    name: str
    parent: strawberry.ID | None = strawberry.field(
        default=None,
        description=(
            "The model this one was edited out of. Sugar for a single NEURON_MODEL entry in `derivedFrom`, placed first -- so it becomes the primary parent and produces exactly "
            "the same UNMAPPABLE edge. Use `derivedFrom` instead when the model has several sources; giving both is refused"
        ),
    )
    description: str | None = None
    config: ModelConfigInput
    derived_from: list[DerivedFromInput] | None = strawberry.field(
        default=None,
        description=(
            "Where this model came from, as edges of the coordinate graph rather than a parent column: one entry per source, the first being the primary parent. A model's space "
            "carries no placeable axes, so an edge out of it is UNMAPPABLE -- it records the lineage and claims no geometry, which is the whole truth for a retuned conductance. "
            "State `valueRelation` to say what the edit did to the model"
        ),
    )


#: The degenerate space of a neuron model: one axis enumerating the things the model declares.
#: No unit (nothing to measure between one cell and the next), no second axis (cells are named
#: in `json_model`, not indexed by position), and deliberately not called "cell" -- an INDEX axis
#: claims integer-addressable positions, while a model's cells are addressed by string id through
#: `sites.compound_id`. Its only honest edge to a source is UNMAPPABLE.
_MODEL_AXES = [AxisInputModel(name="object", type=enums.AxisType.INDEX)]


def _lower_parent_sugar(
    parsed: CreateNeuronModelInputModel,
) -> list[DerivedFromSpec]:
    """The derivation entries this create states, with `parent` lowered into one of them.

    ``parent`` predates the graph: it was a column, and it is kept as sugar for the one shape it
    expressed -- a model edited out of exactly one other. It lowers to a single NEURON_MODEL
    entry placed *first*, which is what makes it the primary parent, so the sugar and the
    explicit form produce the same edge and there is only one thing to read.

    Naming a parent twice -- once as sugar and once in `derivedFrom` -- is refused rather than
    merged: the two could disagree about order, and order is priority here.
    """
    derived_from = list(parsed.derived_from or [])
    if parsed.parent is None:
        return derived_from

    if any(
        entry.kind == enums.DerivationSourceKind.NEURON_MODEL for entry in derived_from
    ):
        raise ValueError(
            "A model's parent was given both as `parent` and as a NEURON_MODEL entry in `derivedFrom`. "
            "`parent` is sugar for exactly that entry, so state it once -- use `derivedFrom` alone when the model has several sources."
        )

    from core.inputs.coords import NeuronModelDerivedFromInputModel

    return [
        NeuronModelDerivedFromInputModel(
            kind=enums.DerivationSourceKind.NEURON_MODEL, neuron_model=parsed.parent
        ),
        *derived_from,
    ]


def _pinned_mechanisms(
    info: Info, config: ModelConfigInputModel
) -> dict[str, models.Mechanism]:
    """The config's pinned mechanisms by the name it uses, each found by hash in the org."""
    found = {
        m.hash: m
        for m in for_org(models.Mechanism, info).filter(
            hash__in=[ref.hash for ref in config.mechanisms]
        )
    }
    missing = [ref.name for ref in config.mechanisms if ref.hash not in found]
    if missing:
        raise ValueError(
            f"The model pins mechanisms that do not exist in this organization: {missing}. Create them first (createMechanism)."
        )
    return {ref.name: found[ref.hash] for ref in config.mechanisms}


def _check_params(
    config: ModelConfigInputModel, pinned: dict[str, models.Mechanism]
) -> None:
    """Every set parameter is one its mechanism declares, in a unit of its dimension."""
    from elektro_mechanisms import UNITS, Dimension

    declared = {
        name: {
            p["name"]: UNITS[Dimension(p["dimension"])]
            for p in m.definition.get("parameters", [])
        }
        for name, m in pinned.items()
    }

    def check(mech: str, param: str, values: list[str | None], where: str) -> str:
        if param not in declared[mech]:
            raise ValueError(
                f"Parameter {param!r} of mechanism {mech!r} in {where} is not declared ({sorted(declared[mech])})."
            )
        unit = declared[mech][param]
        want = units.dimensionality_of(unit)
        for value in values:
            if value is not None and units.quantity_dimension(value) != want:
                raise ValueError(
                    f"Parameter {mech}.{param} in {where} was set to {value!r}, but it is in {unit}."
                )
        return unit

    for cell in config.cells:
        for comp in cell.biophysics.compartments if cell.biophysics else []:
            where = f"compartment {comp.id}"
            for sp in comp.section_params:
                dist = sp.distribution
                unit = check(
                    sp.mechanism,
                    sp.param,
                    [dist.value, dist.proximal_value, dist.distal_value],
                    where,
                )
                if sp.bounds is not None:
                    starts = [dist.value, dist.proximal_value, dist.distal_value]
                    sp.bounds.check(
                        f"{sp.mechanism}.{sp.param} in {where}",
                        unit,
                        [units.magnitude_in(s, unit) for s in starts if s is not None],
                    )
    for mp in config.mechanism_params:
        unit = check(mp.mechanism, mp.param, [mp.value], "mechanism_params")
        if mp.bounds is not None:
            mp.bounds.check(
                f"{mp.mechanism}.{mp.param} in mechanism_params",
                unit,
                [units.magnitude_in(mp.value, unit)],
            )


def create_neuron_model(
    info: Info,
    input: CreateNeuronModelInput,
) -> types.NeuronModel:
    parsed = input.to_pydantic()
    ctx = CreationContext.from_info(info)

    derived_from = _lower_parent_sugar(parsed)
    pinned = _pinned_mechanisms(info, parsed.config)
    _check_params(parsed.config, pinned)

    config_dict = parsed.config.model_dump(mode="json")

    with transaction.atomic():
        # **Org in the lookup, not the defaults.** `hash` used to be globally unique and this
        # call was unscoped, so one organization's create matched -- and overwrote -- another's
        # row. The lookup now matches the `one_model_per_hash_per_organization` constraint
        # exactly. Not `for_org(...).update_or_create(...)`: Django builds the created instance
        # from lookup kwargs plus defaults and does not inject a queryset's filter, so a
        # filtered queryset would create a row with no organization.
        model, created = models.NeuronModel.objects.update_or_create(
            organization=ctx.organization,
            hash=get_model_hash(config_dict),
            defaults=dict(
                creator=info.context.request.user,
                description=parsed.description,
                name=parsed.name,
                json_model=config_dict,
            ),
        )

        # **Both of these are gated on `created`, and that gate is the whole point.** This
        # mutation dedups on the config hash, so an unchanged re-create lands here with a row
        # that already has a space and already has its edges. Minting again would abandon the
        # old space -- which PROTECT then makes undeletable -- and `write_derivation_edges`
        # does not dedup, so it would add a second UNMAPPABLE edge between the same pair every
        # time. Order is priority here, so duplicates do not merely accumulate: they change
        # which edge is primary. The old `parent=parent` in `defaults` was idempotent by
        # accident; an edge is not.
        if created:
            model.mechanisms.set(pinned.values())
            system = models.CoordinateSystem.objects.create(
                name=f"{model.name}/model",
                creator=ctx.user,
                organization=ctx.organization,
            )
            graph_logic.create_pixel_axes(system, _MODEL_AXES)
            model.coordinate_system = system
            model.save(update_fields=["coordinate_system"])
            coordinate_system_logic.write_derivation_edges(
                info,
                name=model.name,
                own_system=system,
                derived_from=derived_from,
                ctx=ctx,
            )
        elif derived_from:
            # A lineage was stated for a config that already exists. Re-stating the *same* one is
            # the ordinary idempotent re-create and writes nothing; stating a *different* one is
            # refused rather than appended, because an edge is an authored fact and two
            # authorships of one space's lineage are two answers to one question. A row that has
            # no edges yet -- one written before this column existed -- takes the first statement.
            existing = graph_logic.collection_derivation_edges(model.coordinate_system)
            if existing:
                stated = [
                    coordinate_system_logic.resolve_derivation_source(
                        info, entry.lower()
                    )[0].pk
                    for entry in derived_from
                ]
                if [edge.output_id for edge in existing] != stated:
                    raise ValueError(
                        f"Neuron model '{model.name}' already records where it came from, and this create states a different lineage. "
                        "A derivation is authored once; edit the edges directly if it needs to change."
                    )
            else:
                coordinate_system_logic.write_derivation_edges(
                    info,
                    name=model.name,
                    own_system=model.coordinate_system,
                    derived_from=derived_from,
                    ctx=ctx,
                )

    return model
