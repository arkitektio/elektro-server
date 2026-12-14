"""``preflightDeleteFitSpec``: what deleting a fit spec would cost, without deleting it."""

from typing import cast

import strawberry
from kante.types import Info

from core import models, types
from core.logic import fit_spec as fit_spec_logic
from core.scoping import get_for_org


def preflight_delete_fit_spec(
    info: Info, id: strawberry.ID
) -> types.FitSpecDeletePreflight:
    """The fitted models a delete of the spec would unlink."""
    spec = get_for_org(models.FitSpec, info, id=id)
    return types.FitSpecDeletePreflight(
        target=strawberry.ID(str(spec.pk)),
        unlinked=cast(list[types.NeuronModel], list(fit_spec_logic.fitted_from(spec))),
    )
