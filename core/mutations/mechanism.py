"""Mechanisms as data: created from an ``elektro_mechanisms`` definition, keyed by its hash."""

from typing import cast

import kante
import strawberry
from elektro_mechanisms import (
    MechanismDefinition,
    MechanismError,
    definition_hash,
    validate,
)
from kante.types import Info
from pydantic import BaseModel, ValidationError
from strawberry.scalars import JSON

from core import enums, models, types
from core.guards import enforce_delete
from core.scoping import get_for_org


class CreateMechanismInputModel(BaseModel):
    definition: dict
    source_mod: str | None = None
    converter: str | None = None


@kante.pydantic_input(
    CreateMechanismInputModel,
    description="A mechanism definition and where it came from",
)
class CreateMechanismInput:
    definition: JSON = strawberry.field(
        description="An elektro_mechanisms MechanismDefinition, as JSON. Validated (smooth, finite, C1 joins) and hashed"
    )
    source_mod: str | None = strawberry.field(
        default=None, description="The .mod text the definition was converted from"
    )
    converter: str | None = strawberry.field(
        default=None, description="How it was converted, e.g. 'hand'"
    )


def parse_definition(data: dict) -> MechanismDefinition:
    """The validated definition, or a refusal saying why."""
    try:
        defn = MechanismDefinition.model_validate(data)
        validate(defn)
    except (ValidationError, MechanismError) as e:
        raise ValueError(f"Not a valid mechanism definition: {e}") from e
    return defn


def create_mechanism(info: Info, input: CreateMechanismInput) -> types.Mechanism:
    """Idempotent by hash: the same dynamics return the existing row."""
    parsed = input.to_pydantic()
    defn = parse_definition(parsed.definition)
    mechanism, created = models.Mechanism.objects.get_or_create(
        organization=info.context.request.organization,
        hash=definition_hash(defn),
        defaults=dict(
            name=defn.name,
            description=defn.description,
            definition=defn.model_dump(mode="json"),
            source_mod=parsed.source_mod,
            converter=parsed.converter,
            creator=info.context.request.user,
        ),
    )
    if not created and parsed.source_mod and not mechanism.source_mod:
        mechanism.source_mod, mechanism.converter = parsed.source_mod, parsed.converter
        mechanism.save(update_fields=["source_mod", "converter"])
    return cast(types.Mechanism, mechanism)


class RecordMechanismCheckInputModel(BaseModel):
    mechanism: str
    kind: enums.MechanismCheckKind
    result: dict


@kante.pydantic_input(
    RecordMechanismCheckInputModel, description="The result of checking a mechanism"
)
class RecordMechanismCheckInput:
    mechanism: strawberry.ID
    kind: enums.MechanismCheckKind = strawberry.field(
        description="Against the source .mod (CONVERSION) or across engines (VALIDATION)"
    )
    result: JSON = strawberry.field(
        description="Engines, versions, protocol and the measured deviations"
    )


def record_mechanism_check(
    info: Info, input: RecordMechanismCheckInput
) -> types.Mechanism:
    """Store the latest check; a new one replaces it."""
    parsed = input.to_pydantic()
    mechanism = get_for_org(models.Mechanism, info, id=parsed.mechanism)
    field = (
        "conversion_check"
        if parsed.kind == enums.MechanismCheckKind.CONVERSION
        else "validation"
    )
    setattr(mechanism, field, parsed.result)
    mechanism.save(update_fields=[field])
    return cast(types.Mechanism, mechanism)


class DeleteMechanismInputModel(BaseModel):
    id: str


@kante.pydantic_input(DeleteMechanismInputModel)
class DeleteMechanismInput:
    id: strawberry.ID


def delete_mechanism(info: Info, input: DeleteMechanismInput) -> strawberry.ID:
    """Refused while a model pins it."""
    parsed = input.to_pydantic()
    item = get_for_org(models.Mechanism, info, id=parsed.id)
    enforce_delete(info, item)
    pinning = models.NeuronModel.objects.filter(mechanisms=item).count()
    if pinning:
        raise ValueError(
            f"Mechanism {item.name} is pinned by {pinning} neuron model(s); delete those first."
        )
    item.delete()
    return strawberry.ID(parsed.id)
