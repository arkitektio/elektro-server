"""createNeuronModel executed against the schema: pinned mechanisms, parameter checks, hashing."""

from collections.abc import Mapping, Sequence

import pytest
import pytest_asyncio
from elektro_mechanisms import definition_hash
from elektro_mechanisms.library import PAS
from kante.context import HttpContext

from core.models import Mechanism, NeuronModel, Transformation
from tests.fixture_types import AExecute, NeuronModelFactory

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]


CREATE_NEURON_MODEL = """
mutation ($input: CreateNeuronModelInput!) {
  createNeuronModel(input: $input) { id name mechanisms { name hash } }
}
"""

PAS_HASH = definition_hash(PAS)


def _config(
    cells: Sequence[Mapping[str, object]] | None = None, pins: bool = True
) -> dict[str, object]:
    return {
        "cells": cells or [],
        "mechanisms": [{"name": "pas", "hash": PAS_HASH}] if pins else [],
        "vInit": "-67 mV",
        "temperature": "36 degC",
    }


def _cell(
    mechanism: str = "pas", param: Mapping[str, object] | None = None
) -> dict[str, object]:
    params = [{"param": "g", "mechanism": mechanism, **param}] if param else []
    return {
        "id": "cell0",
        "biophysics": {
            "compartments": [
                {"id": "soma", "mechanisms": [mechanism], "sectionParams": params}
            ]
        },
        "topology": {
            "sections": [{"id": "soma", "category": "soma", "length": "20 um"}]
        },
    }


def _uniform(value: str) -> dict[str, object]:
    return {"kind": "UNIFORM", "value": value}


@pytest_asyncio.fixture
async def pas(authenticated_context: HttpContext) -> Mechanism:
    return await Mechanism.objects.acreate(
        name="pas",
        hash=PAS_HASH,
        definition=PAS.model_dump(mode="json"),
        organization=authenticated_context.request.organization,
    )


async def test_create_pins_its_mechanisms(aexecute: AExecute, pas: Mechanism) -> None:
    res = await aexecute(
        CREATE_NEURON_MODEL,
        {
            "input": {
                "name": "NM",
                "config": _config(
                    [_cell(param={"distribution": _uniform("1 mS/cm2")})]
                ),
            }
        },
    )
    assert not res.errors, res.errors
    assert res.data is not None
    assert res.data["createNeuronModel"]["mechanisms"] == [
        {"name": "pas", "hash": PAS_HASH}
    ]


async def test_a_mechanism_must_exist_to_be_pinned(aexecute: AExecute) -> None:
    res = await aexecute(
        CREATE_NEURON_MODEL, {"input": {"name": "NM", "config": _config()}}
    )
    assert res.errors
    assert not await NeuronModel.objects.aexists()


async def test_a_compartment_uses_only_pinned_mechanisms(
    aexecute: AExecute, pas: Mechanism
) -> None:
    res = await aexecute(
        CREATE_NEURON_MODEL,
        {"input": {"name": "NM", "config": _config([_cell("hh")])}},
    )
    assert res.errors


@pytest.mark.parametrize(
    "param",
    [
        {"param": "gbogus", "distribution": _uniform("1 mS/cm2")},
        {"distribution": _uniform("10 mV")},
        {"distribution": _uniform("1 mS/cm2"), "trainable": True},
        {
            "distribution": _uniform("1 mS/cm2"),
            "trainable": True,
            "bounds": {"lower": "2 mS/cm2", "upper": "5 mS/cm2"},
        },
        {
            "distribution": _uniform("1 mS/cm2"),
            "trainable": True,
            "bounds": {"lower": "0 mS/cm2", "upper": "5 mS/cm2", "transform": "LOG"},
        },
    ],
    ids=[
        "undeclared",
        "wrong-dimension",
        "no-bounds",
        "outside-bounds",
        "log-from-zero",
    ],
)
async def test_a_bad_parameter_is_refused(
    aexecute: AExecute, pas: Mechanism, param: dict[str, object]
) -> None:
    res = await aexecute(
        CREATE_NEURON_MODEL,
        {"input": {"name": "NM", "config": _config([_cell(param=param)])}},
    )
    assert res.errors
    assert not await NeuronModel.objects.aexists()


async def test_a_fitted_value_is_a_new_model(
    aexecute: AExecute, pas: Mechanism
) -> None:
    # A fit changes a conductance by little; it must not land on its parent's row.
    ids = []
    for value in ("0.001000 S/cm2", "0.001001 S/cm2"):
        res = await aexecute(
            CREATE_NEURON_MODEL,
            {
                "input": {
                    "name": value,
                    "config": _config([_cell(param={"distribution": _uniform(value)})]),
                }
            },
        )
        assert not res.errors, res.errors
        assert res.data is not None
        ids.append(res.data["createNeuronModel"]["id"])
    assert ids[0] != ids[1]


async def test_create_neuron_model_with_parent(
    aexecute: AExecute, make_neuron_model: NeuronModelFactory
) -> None:
    # `parent` is sugar now: it lowers to a single NEURON_MODEL entry in `derivedFrom`, placed
    # first, so what it produces is an UNMAPPABLE edge out of the child's space -- not a column.
    parent = await make_neuron_model(name="Parent")
    res = await aexecute(
        CREATE_NEURON_MODEL,
        {
            "input": {
                "name": "Child",
                "parent": str(parent.pk),
                "config": _config(pins=False),
            }
        },
    )
    assert not res.errors, res.errors
    assert res.data is not None
    assert res.data["createNeuronModel"]["name"] == "Child"

    child = await NeuronModel.objects.aget(name="Child")
    assert child.coordinate_system_id is not None

    edges = [
        edge
        async for edge in Transformation.objects.filter(
            input=child.coordinate_system_id, parent__isnull=True
        )
    ]
    assert len(edges) == 1
    assert edges[0].output_id == parent.coordinate_system_id
    # A model's space claims nothing placeable, so the only honest kind is UNMAPPABLE.
    assert edges[0].kind == "UNMAPPABLE"


async def test_create_neuron_model_missing_config(aexecute: AExecute) -> None:
    res = await aexecute(CREATE_NEURON_MODEL, {"input": {"name": "NoConfig"}})
    assert res.errors
