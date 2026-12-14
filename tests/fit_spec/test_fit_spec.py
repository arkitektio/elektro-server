"""createFitSpec against the schema: every kind of free value, refusals, lineage, deletion."""

import copy

import pytest
from asgiref.sync import async_to_sync
from elektro_mechanisms import definition_hash
from elektro_mechanisms.library import PAS
from kante.context import HttpContext

from core.models import (
    CoordinateSystem,
    FitSpec,
    Mechanism,
    NeuronModel,
    Transformation,
)
from tests.fixture_types import AExecute

pytestmark = pytest.mark.django_db

CREATE_NEURON_MODEL = """
mutation ($input: CreateNeuronModelInput!) {
  createNeuronModel(input: $input) { id }
}
"""
CREATE_FIT_SPEC = """
mutation ($input: CreateFitSpecInput!) {
  createFitSpec(input: $input) {
    id
    free { kind end sectionField modelField ionField bounds { transform } }
  }
}
"""
FIT_RUNS = """
query ($id: ID!) {
  fitSpec(id: $id) { fitRuns { model { id } fit { optimizer loss steps } } }
}
"""

PREFLIGHT_DELETE_FIT_SPEC = """
query ($id: ID!) { preflightDeleteFitSpec(id: $id) { unlinked { id } } }
"""

DELETE_FIT_SPEC = """
mutation ($id: ID!) { deleteFitSpec(input: {id: $id}) }
"""

DELETE_NEURON_MODEL = """
mutation ($input: DeleteInput!) { deleteNeuronModel(input: $input) }
"""


def _bounds(lower: str, upper: str, transform: str = "LINEAR") -> dict[str, str]:
    return {"lower": lower, "upper": upper, "transform": transform}


CONFIG = {
    "vInit": "-65 mV",
    "temperature": "36 degC",
    "cm": "1 uF/cm**2",
    "mechanisms": [{"name": "pas", "hash": definition_hash(PAS)}],
    "mechanismParams": [{"mechanism": "pas", "param": "e", "value": "-65 mV"}],
    "ions": [
        {"ion": "na", "style": "FIXED_REVERSAL", "reversalPotential": "50 mV"},
        {
            "ion": "k",
            "style": "NERNST",
            "internalConcentration": "140 mM",
            "externalConcentration": "5 mM",
        },
    ],
    "cells": [
        {
            "id": "cell0",
            "topology": {
                "sections": [
                    {
                        "id": "soma",
                        "category": "soma",
                        "length": "20 um",
                        "ra": "150 ohm*cm",
                    }
                ]
            },
            "biophysics": {
                "compartments": [
                    {
                        "id": "soma",
                        "mechanisms": ["pas"],
                        "sectionParams": [
                            {
                                "mechanism": "pas",
                                "param": "g",
                                "distribution": {
                                    "kind": "LINEAR",
                                    "proximalValue": "1 mS/cm2",
                                    "distalValue": "2 mS/cm2",
                                },
                            }
                        ],
                    }
                ]
            },
        }
    ],
}

PARAM = {"cell": "cell0", "compartment": "soma", "mechanism": "pas", "param": "g"}
FREE = [
    {
        "kind": "SECTION_PARAM",
        **PARAM,
        "end": "PROXIMAL",
        "bounds": _bounds("0.1 mS/cm2", "10 mS/cm2", "LOG"),
    },
    {
        "kind": "SECTION_PARAM",
        **PARAM,
        "end": "DISTAL",
        "bounds": _bounds("0.1 mS/cm2", "10 mS/cm2", "LOG"),
    },
    {
        "kind": "MECHANISM_PARAM",
        "mechanism": "pas",
        "param": "e",
        "bounds": _bounds("-80 mV", "-50 mV"),
    },
    {
        "kind": "SECTION",
        "cell": "cell0",
        "section": "soma",
        "sectionField": "LENGTH",
        "bounds": _bounds("5 um", "50 um", "LOG"),
    },
    {
        "kind": "SECTION",
        "cell": "cell0",
        "section": "soma",
        "sectionField": "RA",
        "bounds": _bounds("50 ohm*cm", "300 ohm*cm"),
    },
    {
        "kind": "MODEL",
        "modelField": "CM",
        "bounds": _bounds("0.5 uF/cm**2", "2 uF/cm**2", "LOG"),
    },
    {
        "kind": "MODEL",
        "modelField": "TEMPERATURE",
        "bounds": _bounds("30 degC", "40 degC"),
    },
    {"kind": "MODEL", "modelField": "V_INIT", "bounds": _bounds("-80 mV", "-60 mV")},
    {
        "kind": "ION",
        "ion": "na",
        "ionField": "REVERSAL_POTENTIAL",
        "bounds": _bounds("40 mV", "60 mV"),
    },
    {
        "kind": "ION",
        "ion": "k",
        "ionField": "EXTERNAL_CONCENTRATION",
        "bounds": _bounds("1 mM", "20 mM", "LOG"),
    },
]


@pytest.fixture
def model(aexecute: AExecute, authenticated_context: HttpContext) -> str:
    Mechanism.objects.create(
        name="pas",
        hash=definition_hash(PAS),
        definition=PAS.model_dump(mode="json"),
        organization=authenticated_context.request.organization,
    )
    res = async_to_sync(aexecute)(
        CREATE_NEURON_MODEL, {"input": {"name": "NM", "config": CONFIG}}
    )
    assert not res.errors, res.errors
    assert res.data is not None
    return res.data["createNeuronModel"]["id"]


async def _spec(aexecute: AExecute, model: str, free: list) -> dict:
    res = await aexecute(
        CREATE_FIT_SPEC,
        {"input": {"neuronModel": model, "name": "fit", "free": free}},
    )
    assert not res.errors, res.errors
    assert res.data is not None
    return res.data["createFitSpec"]


async def test_every_kind_of_value_can_be_freed_once(
    aexecute: AExecute, model: str
) -> None:
    spec = await _spec(aexecute, model, FREE)
    assert [f["kind"] for f in spec["free"]] == [f["kind"] for f in FREE]
    assert spec["free"][1]["end"] == "DISTAL"
    again = await _spec(aexecute, model, FREE)
    assert again["id"] == spec["id"]
    assert await FitSpec.objects.acount() == 1
    assert await CoordinateSystem.objects.filter(name="fit/fit").acount() == 1


def _spoil(how: str) -> list[dict]:
    free = copy.deepcopy(FREE)
    if how == "not-set":
        free[2]["param"] = "g"  # the model sets no model-wide pas.g
    elif how == "linear-without-end":
        del free[0]["end"]
    elif how == "log-temperature":
        free[6]["bounds"]["transform"] = "LOG"
    elif how == "section-without-own-cm":
        free[4]["sectionField"] = "CM"
    elif how == "outside-bounds":
        free[2]["bounds"] = _bounds("-60 mV", "-50 mV")
    elif how == "erev-not-fixed":
        free[9]["ionField"] = "REVERSAL_POTENTIAL"
    elif how == "twice":
        free.append(free[0])
    elif how == "wrong-shape":
        free[5]["section"] = "soma"
    elif how == "wrong-unit":
        free[3]["bounds"] = _bounds("5 mV", "50 mV")
    return free


@pytest.mark.parametrize(
    "how",
    [
        "not-set",
        "linear-without-end",
        "log-temperature",
        "section-without-own-cm",
        "outside-bounds",
        "erev-not-fixed",
        "twice",
        "wrong-shape",
        "wrong-unit",
    ],
)
async def test_a_bad_free_value_is_refused(
    aexecute: AExecute, model: str, how: str
) -> None:
    res = await aexecute(
        CREATE_FIT_SPEC,
        {"input": {"neuronModel": model, "name": "fit", "free": _spoil(how)}},
    )
    assert res.errors
    assert not await FitSpec.objects.aexists()


async def test_a_fitted_model_names_its_spec_and_how_it_was_fitted_until_the_spec_goes(
    aexecute: AExecute, model: str
) -> None:
    spec = await _spec(aexecute, model, FREE[:1])
    fitted = copy.deepcopy(CONFIG)
    fitted["vInit"] = "-66 mV"
    fit = {"optimizer": "adam(lr=0.05)", "loss": 0.25, "steps": 200}

    def create(parent: dict, of_spec: dict) -> dict:
        return {
            "input": {
                "name": "fitted",
                "config": fitted,
                "derivedFrom": [{"kind": "NEURON_MODEL", "neuronModel": model} | parent]
                + [{"kind": "FIT_SPEC", "fitSpec": spec["id"]} | of_spec],
            }
        }

    res = await aexecute(CREATE_NEURON_MODEL, create({"fit": fit}, {}))
    assert res.errors, "only a FIT_SPEC entry carries a fit"
    res = await aexecute(CREATE_NEURON_MODEL, create({}, {"fit": fit}))
    assert not res.errors, res.errors
    child = await NeuronModel.objects.aget(name="fitted")
    stored = await FitSpec.objects.aget(pk=spec["id"])
    edges = [
        (e.output_id, e.fit)
        async for e in Transformation.objects.filter(
            input=child.coordinate_system_id, parent__isnull=True
        ).order_by("pk")
    ]
    assert edges[0][1] is None
    assert edges[1] == (stored.coordinate_system_id, fit)

    res = await aexecute(FIT_RUNS, {"id": spec["id"]})
    assert not res.errors, res.errors
    assert res.data == {
        "fitSpec": {"fitRuns": [{"model": {"id": str(child.pk)}, "fit": fit}]}
    }

    res = await aexecute(PREFLIGHT_DELETE_FIT_SPEC, {"id": spec["id"]})
    assert not res.errors, res.errors
    assert res.data == {"preflightDeleteFitSpec": {"unlinked": [{"id": str(child.pk)}]}}
    res = await aexecute(DELETE_FIT_SPEC, {"id": spec["id"]})
    assert not res.errors, res.errors
    assert await NeuronModel.objects.filter(pk=child.pk).aexists()
    assert [
        e.output_id
        async for e in Transformation.objects.filter(
            input=child.coordinate_system_id, parent__isnull=True
        )
    ] == [edges[0][0]]


async def test_deleting_a_model_takes_its_specs_and_their_spaces(
    aexecute: AExecute, model: str
) -> None:
    spec = await _spec(aexecute, model, FREE[:1])
    system = (await FitSpec.objects.aget(pk=spec["id"])).coordinate_system_id
    res = await aexecute(DELETE_NEURON_MODEL, {"input": {"id": model}})
    assert not res.errors, res.errors
    assert not await FitSpec.objects.aexists()
    assert not await CoordinateSystem.objects.filter(pk=system).aexists()
