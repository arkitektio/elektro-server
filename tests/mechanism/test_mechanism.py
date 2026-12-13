"""Mechanisms as data: created by definition, keyed by hash, refused when not smooth."""

import pytest
from elektro_mechanisms import definition_hash
from elektro_mechanisms.library import HH, PAS
from kante.context import HttpContext

from core.models import Mechanism, NeuronModel
from tests.fixture_types import AExecute

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]


CREATE_MECHANISM = """
mutation ($input: CreateMechanismInput!) {
  createMechanism(input: $input) { id name hash states parameters { name unit default } nmodl }
}
"""

DELETE_MECHANISM = """
mutation ($input: DeleteMechanismInput!) { deleteMechanism(input: $input) }
"""


async def test_create_is_idempotent_by_hash(aexecute: AExecute) -> None:
    definition = HH.model_dump(mode="json")
    first = await aexecute(CREATE_MECHANISM, {"input": {"definition": definition}})
    assert not first.errors, first.errors
    assert first.data is not None
    made = first.data["createMechanism"]
    assert made["hash"] == definition_hash(HH)
    assert made["states"] == ["m", "h", "n"]
    assert {"name": "gnabar", "unit": "S/cm2", "default": 0.12} in made["parameters"]
    assert "SUFFIX hh_" in made["nmodl"]

    renamed = {**definition, "description": "another description, same dynamics"}
    again = await aexecute(CREATE_MECHANISM, {"input": {"definition": renamed}})
    assert not again.errors, again.errors
    assert again.data is not None
    assert again.data["createMechanism"]["id"] == made["id"]


async def test_a_kink_is_refused(aexecute: AExecute) -> None:
    definition = PAS.model_dump(mode="json")
    definition["currents"] = [{"ion": None, "value": "g * abs(v - e)"}]
    res = await aexecute(CREATE_MECHANISM, {"input": {"definition": definition}})
    assert res.errors
    assert not await Mechanism.objects.aexists()


async def test_a_pinned_mechanism_is_not_deleted(
    aexecute: AExecute, authenticated_context: HttpContext
) -> None:
    res = await aexecute(
        CREATE_MECHANISM, {"input": {"definition": PAS.model_dump(mode="json")}}
    )
    assert res.data is not None
    mechanism = await Mechanism.objects.aget(pk=res.data["createMechanism"]["id"])
    model = await NeuronModel.objects.acreate(
        name="m", hash="m", organization=authenticated_context.request.organization
    )
    await model.mechanisms.aadd(mechanism)
    refused = await aexecute(DELETE_MECHANISM, {"input": {"id": str(mechanism.pk)}})
    assert refused.errors
    await model.adelete()
    deleted = await aexecute(DELETE_MECHANISM, {"input": {"id": str(mechanism.pk)}})
    assert not deleted.errors, deleted.errors
