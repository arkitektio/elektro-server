"""Guarded delete mutations.

A single shared ``DeleteInput`` (an id) feeds a family of resolvers, one per
model that didn't already have a bespoke delete. Each resolver loads the row,
enforces the deletion guard (see :mod:`core.guards`) and deletes it, returning
the id. Sub-object permissions defer to a governing anchor — see
:func:`core.guards.resolve_anchor`.

Models that already ship a named delete mutation with its own input type
(Folder, File, ArrayDataset, TableDataset, SparseDataset, Annotation, Mechanism) keep those; they go through the
same guard and the same store straddle (:mod:`core.mutations._generic`).
"""

from collections.abc import Callable

import kante
import strawberry
from django.db.models import Model
from kante.types import Info
from pydantic import BaseModel

from core import models
from core.guards import enforce_delete
from core.scoping import get_for_org


class DeleteInputModel(BaseModel):
    id: str


@kante.pydantic_input(
    DeleteInputModel, description="Input for deleting an object by its id"
)
class DeleteInput:
    id: strawberry.ID = strawberry.field(description="The id of the object to delete")


def delete_flagging_stores(instance: Model) -> None:
    """Delete a row, and flag the stores that delete leaves with nobody pointing at them.

    mikro's ``make_delete`` straddle, as one function every delete resolver here goes through.
    A store is never deleted *with* its data row: the bytes may be large, the delete may be a
    mistake, and S3 has no undo. The rows this delete will take are collected first (they are
    gone afterwards, and with them the answer), then each store they leave unreferenced gets
    ``orphaned_at`` stamped. ``purge_orphaned_stores`` collects those after a grace period, and
    re-checks for referrers before it removes anything.
    """
    from arkitekt_datalayer import storage
    from django.db import transaction

    with transaction.atomic():
        orphaned = storage.stores_orphaned_by(instance)
        instance.delete()
        storage.flag_orphaned(orphaned)


def _delete(info: Info, model_cls: type[Model], id: str) -> strawberry.ID:
    instance = get_for_org(model_cls, info, id=id)
    enforce_delete(info, instance)
    delete_flagging_stores(instance)
    return strawberry.ID(id)


def _make_delete(
    model_cls: type[Model],
) -> Callable[[Info, DeleteInput], strawberry.ID]:
    """Build a guarded delete resolver for ``model_cls``."""

    def resolver(info: Info, input: DeleteInput) -> strawberry.ID:
        return _delete(info, model_cls, input.to_pydantic().id)

    resolver.__name__ = f"delete_{model_cls.__name__.lower()}"
    resolver.__qualname__ = resolver.__name__
    return resolver


delete_model_collection = _make_delete(models.ModelCollection)
delete_model_workspace = _make_delete(models.ModelWorkspace)
delete_workspace_mapping = _make_delete(models.WorkspaceMapping)


def delete_neuron_model(info: Info, input: DeleteInput) -> strawberry.ID:
    """Delete a neuron model, sweeping the space it owns.

    Not `_make_delete`: a model owns its coordinate system and its FK to it is PROTECT, so a
    plain delete cannot cascade into the space and would leave one orphan per deleted model.
    This is `core.mutations._generic.make_owned_space_delete`'s rule, written out here rather
    than imported -- that module imports `delete_flagging_stores` from this one, so importing it
    back at module scope is a cycle.

    **The lineage consequence, which is a behaviour change worth knowing:** the sweep takes every
    edge touching that space, so deleting a parent model leaves its children with an empty
    `derivedFrom`. The recorded parentage goes, not the child -- where the old `parent` column
    was CASCADE and took the whole subtree with it. This is what an array dataset already does
    when its source is deleted.
    """
    from core.logic import spaces as spaces_logic

    parsed = input.to_pydantic()
    item = get_for_org(models.NeuronModel, info, id=parsed.id)
    enforce_delete(info, item)
    # Its fit specs cascade with it; their spaces are swept too.
    systems = {
        item.coordinate_system_id,
        *item.fit_specs.values_list("coordinate_system_id", flat=True),
    }
    delete_flagging_stores(item)
    spaces_logic.sweep_empty_systems(systems)
    return strawberry.ID(parsed.id)


delete_experiment = _make_delete(models.Experiment)
delete_layer = _make_delete(models.ExperimentLayer)
