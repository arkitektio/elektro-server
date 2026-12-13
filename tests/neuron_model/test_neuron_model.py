"""createNeuronModel executed against the schema: pinned mechanisms, parameter checks, hashing."""

import copy
import hashlib
import json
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


async def test_an_untrained_model_hashes_as_before_trainables(
    aexecute: AExecute, pas: Mechanism
) -> None:
    """Trainable fields at their defaults stay out of the hash: a 10.0 model is found again."""
    config = _config([_cell(param={"distribution": _uniform("1 mS/cm2")})])
    res = await aexecute(
        CREATE_NEURON_MODEL, {"input": {"name": "NM", "config": config}}
    )
    assert not res.errors, res.errors
    model = await NeuronModel.objects.aget()
    stored = copy.deepcopy(model.json_model)
    stored.pop("trainables")
    for section in stored["cells"][0]["topology"]["sections"]:
        section.pop("trainables")
    as_10 = json.dumps(stored, sort_keys=True, separators=(",", ":"))
    assert model.hash == hashlib.sha256(as_10.encode()).hexdigest()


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


CREATE_WITH_TRAINABLES = """
mutation ($input: CreateNeuronModelInput!) {
  createNeuronModel(input: $input) {
    config { cells { topology { sections { trainables { field bounds { lower upper } } } } } }
  }
}
"""


def _trainable_length(lower: str, upper: str) -> dict[str, object]:
    return {"field": "LENGTH", "bounds": {"lower": lower, "upper": upper}}


def _cell_training(*trainables: Mapping[str, object]) -> dict[str, object]:
    cell = _cell()
    cell["topology"] = {
        "sections": [
            {
                "id": "soma",
                "category": "soma",
                "length": "20 um",
                "trainables": list(trainables),
            }
        ]
    }
    return cell


async def test_a_section_length_can_be_trained(
    aexecute: AExecute, pas: Mechanism
) -> None:
    res = await aexecute(
        CREATE_WITH_TRAINABLES,
        {
            "input": {
                "name": "NM",
                "config": _config([_cell_training(_trainable_length("5 um", "30 um"))]),
            }
        },
    )
    assert not res.errors, res.errors
    assert res.data is not None
    (section,) = res.data["createNeuronModel"]["config"]["cells"][0]["topology"][
        "sections"
    ]
    assert [t["field"] for t in section["trainables"]] == ["LENGTH"]


@pytest.mark.parametrize(
    "trainables",
    [
        [_trainable_length("5 mV", "30 mV")],
        [_trainable_length("25 um", "30 um")],
        [_trainable_length("5 um", "30 um"), _trainable_length("1 um", "40 um")],
    ],
    ids=["not-a-length", "outside-bounds", "twice"],
)
async def test_a_bad_trainable_geometry_is_refused(
    aexecute: AExecute, pas: Mechanism, trainables: list[dict[str, object]]
) -> None:
    res = await aexecute(
        CREATE_NEURON_MODEL,
        {"input": {"name": "NM", "config": _config([_cell_training(*trainables)])}},
    )
    assert res.errors
    assert not await NeuronModel.objects.aexists()


def _bounds(lower: str, upper: str, transform: str = "LOG") -> dict[str, str]:
    return {"lower": lower, "upper": upper, "transform": transform}


def _everything_trainable() -> dict[str, object]:
    """A config training one value of every kind."""
    cell = _cell(
        param={
            "distribution": {
                "kind": "LINEAR",
                "proximalValue": "1 mS/cm2",
                "distalValue": "2 mS/cm2",
            },
            "trainable": True,
            "bounds": _bounds("0.1 mS/cm2", "10 mS/cm2"),
        }
    )
    cell["topology"]["sections"][0] |= {  # type: ignore[index]
        "ra": "150 ohm*cm",
        "trainables": [{"field": "RA", "bounds": _bounds("50 ohm*cm", "300 ohm*cm")}],
    }
    return _config([cell]) | {
        "cm": "1 uF/cm**2",
        "trainables": [
            {"field": "CM", "bounds": _bounds("0.5 uF/cm2", "2 uF/cm2")},
            {"field": "TEMPERATURE", "bounds": _bounds("30 degC", "40 degC", "LINEAR")},
            {"field": "V_INIT", "bounds": _bounds("-80 mV", "-60 mV", "LINEAR")},
        ],
        "mechanismParams": [
            {
                "mechanism": "pas",
                "param": "e",
                "value": "-65 mV",
                "trainable": True,
                "bounds": _bounds("-80 mV", "-50 mV", "LINEAR"),
            }
        ],
        "ions": [
            {
                "ion": "na",
                "style": "FIXED_REVERSAL",
                "reversalPotential": "50 mV",
                "trainables": [
                    {
                        "field": "REVERSAL_POTENTIAL",
                        "bounds": _bounds("40 mV", "60 mV", "LINEAR"),
                    }
                ],
            }
        ],
    }


async def test_every_kind_of_value_can_be_trained(
    aexecute: AExecute, pas: Mechanism
) -> None:
    res = await aexecute(
        CREATE_NEURON_MODEL,
        {"input": {"name": "NM", "config": _everything_trainable()}},
    )
    assert not res.errors, res.errors


def _spoil(how: str) -> dict[str, object]:
    config = _everything_trainable()
    ion = config["ions"][0]  # type: ignore[index]
    section = config["cells"][0]["topology"]["sections"][0]  # type: ignore[index]
    if how == "erev-not-fixed":
        ion["style"] = "NERNST"
    elif how == "ci-accumulated":
        ion |= {
            "style": "ACCUMULATED",
            "internalConcentration": "10 mM",
            "trainables": [
                {"field": "INTERNAL_CONCENTRATION", "bounds": _bounds("1 mM", "20 mM")}
            ],
        }
    elif how == "log-temperature":
        config["trainables"][1]["bounds"]["transform"] = "LOG"  # type: ignore[index]
    elif how == "section-ra-unset":
        del section["ra"]
    elif how == "mechanism-param-outside":
        config["mechanismParams"][0]["value"] = "-40 mV"  # type: ignore[index]
    elif how == "linear-end-outside":
        param = config["cells"][0]["biophysics"]["compartments"][0]["sectionParams"][0]  # type: ignore[index]
        param["distribution"]["distalValue"] = "20 mS/cm2"
    return config


@pytest.mark.parametrize(
    "how",
    [
        "erev-not-fixed",
        "ci-accumulated",
        "log-temperature",
        "section-ra-unset",
        "mechanism-param-outside",
        "linear-end-outside",
    ],
)
async def test_a_bad_trainable_is_refused(
    aexecute: AExecute, pas: Mechanism, how: str
) -> None:
    res = await aexecute(
        CREATE_NEURON_MODEL, {"input": {"name": "NM", "config": _spoil(how)}}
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
