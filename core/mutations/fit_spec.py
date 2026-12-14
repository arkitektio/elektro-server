"""Fit specs: which values of a neuron model a fit may change, keyed with the model's hash."""

from typing import cast

import kante
import strawberry
from django.db import transaction
from kante.types import Info
from pydantic import BaseModel

from core import models, types
from core.base_models.input.fit import FreeValueInputModel
from core.base_models.input.graphql.fit import FreeValueInput
from core.creation import CreationContext
from core.logic import fit_spec as fit_spec_logic
from core.logic import graph as graph_logic
from core.logic import sites as sites_logic
from core.mutations._generic import make_owned_space_delete
from core.mutations.delete import DeleteInput
from core.mutations.neuron_model import _MODEL_AXES, declared_units
from core.scoping import get_for_org


class CreateFitSpecInputModel(BaseModel):
    neuron_model: str
    name: str
    description: str | None = None
    free: list[FreeValueInputModel]


@kante.pydantic_input(
    CreateFitSpecInputModel,
    description="A neuron model's values a fit may change, each with its bounds",
)
class CreateFitSpecInput:
    neuron_model: strawberry.ID = strawberry.field(
        description="The model whose values it frees"
    )
    name: str = strawberry.field(description="The fit spec's name")
    description: str | None = strawberry.field(
        default=None, description="What the fit is for"
    )
    free: list[FreeValueInput] = strawberry.field(
        description="The values to free, in the order of the fit's value vector"
    )


def create_fit_spec(info: Info, input: CreateFitSpecInput) -> types.FitSpec:
    """Idempotent: the same values of the same model return the existing spec."""
    parsed = input.to_pydantic()
    ctx = CreationContext.from_info(info)
    model = get_for_org(models.NeuronModel, info, id=parsed.neuron_model)
    pinned = {m.name: m for m in model.mechanisms.all()}
    fit_spec_logic.check_free(
        sites_logic.config_of(model), declared_units(pinned), parsed.free
    )
    key = fit_spec_logic.spec_hash(model.hash, parsed.free)
    spec = models.FitSpec.objects.filter(
        organization=ctx.organization, hash=key
    ).first()
    if spec is None:
        with transaction.atomic():
            spec = models.FitSpec.objects.create(
                organization=ctx.organization,
                hash=key,
                neuron_model=model,
                name=parsed.name,
                description=parsed.description,
                free=[f.model_dump(mode="json") for f in parsed.free],
                creator=ctx.user,
                coordinate_system=_new_space(ctx, parsed.name),
            )
    return cast(types.FitSpec, spec)


def _new_space(ctx: CreationContext, name: str) -> models.CoordinateSystem:
    system = models.CoordinateSystem.objects.create(
        name=f"{name}/fit", creator=ctx.user, organization=ctx.organization
    )
    graph_logic.create_pixel_axes(system, _MODEL_AXES)
    return system


delete_fit_spec = make_owned_space_delete(models.FitSpec, DeleteInput)
